"""Personal anime library REST API routes for ANIMATRIX."""

from __future__ import annotations

from typing import Any

from flask import Blueprint, current_app, jsonify, request, session

from ._security import (
    check_rate_limit,
    error_response,
    parse_json_body,
    require_secret_key,
    validate_csrf,
)
from .auth import init_auth_services
from .identify import SlidingWindowRateLimiter

try:
    from backend.database import DatabaseManager
    from backend.services import (
        AniListClient,
        AuthError,
        LibraryError,
        LibraryService,
        LibraryValidationError,
    )
except ImportError:  # Allows running directly via `python backend/app.py`
    from database import DatabaseManager
    from services import (
        AniListClient,
        AuthError,
        LibraryError,
        LibraryService,
        LibraryValidationError,
    )

library_bp = Blueprint("library", __name__, url_prefix="/api/library")


def init_library_services(app: Any) -> LibraryService:
    """Attach library service dependencies and write rate limiter to the Flask app."""
    init_auth_services(app)
    db_manager = app.extensions.get("db_manager") or DatabaseManager(app.config["DATABASE_PATH"])
    app.extensions["db_manager"] = db_manager

    anilist_client = app.extensions.get("anilist_client")
    if anilist_client is None:
        timeout = app.config.get("REQUEST_TIMEOUT_SECONDS", 10)
        anilist_client = AniListClient(timeout_seconds=timeout)
        app.extensions["anilist_client"] = anilist_client

    library_service = LibraryService(db_manager, anilist_client)
    app.extensions["library_service"] = library_service

    rate_limit = int(
        app.config.get(
            "LIBRARY_WRITE_RATE_LIMIT_PER_MINUTE",
            app.config.get("COMMUNITY_WRITE_RATE_LIMIT_PER_MINUTE", 30),
        )
    )
    app.extensions["library_write_rate_limiter"] = SlidingWindowRateLimiter(
        max_requests=rate_limit,
        window_seconds=60,
    )
    return library_service


def _get_library_service() -> LibraryService:
    service = current_app.extensions.get("library_service")
    if service is None:
        service = init_library_services(current_app)
    return service


def _get_auth_service():
    service = current_app.extensions.get("auth_service")
    if service is None:
        service = init_auth_services(current_app)
    return service


def _require_authenticated_library_user(
    *,
    require_csrf_and_limit: bool = False,
) -> tuple[dict[str, Any] | None, tuple[Any, int] | None]:
    secret_error = require_secret_key()
    if secret_error is not None:
        return (None, secret_error)

    user_id = session.get("user_id")
    if not isinstance(user_id, int) or isinstance(user_id, bool):
        return (None, error_response("UNAUTHENTICATED", "Sign in to access your library.", 401))

    try:
        user = _get_auth_service().get_user_profile(user_id)
    except AuthError:
        session.clear()
        return (
            None,
            error_response("UNAUTHENTICATED", "Your session is no longer valid.", 401),
        )

    if user is None:
        session.clear()
        return (
            None,
            error_response("UNAUTHENTICATED", "Your session is no longer valid.", 401),
        )

    if require_csrf_and_limit:
        csrf_error = validate_csrf()
        if csrf_error is not None:
            return (None, csrf_error)

        limiter = current_app.extensions.get("library_write_rate_limiter")
        limit_error = check_rate_limit(
            limiter,
            message="Too many library updates right now. Please slow down and try again shortly.",
        )
        if limit_error is not None:
            return (None, limit_error)

    return (user, None)


def _parse_int_query_arg(name: str, *, default: int) -> int:
    raw = request.args.get(name)
    if raw is None or raw == "":
        return default
    stripped = raw.strip()
    if not stripped or not stripped.isascii() or not stripped.isdigit():
        raise LibraryValidationError(f"{name} must be a positive integer.")
    try:
        parsed = int(stripped)
    except ValueError as exc:
        raise LibraryValidationError(f"{name} must be a positive integer.") from exc
    if parsed <= 0:
        raise LibraryValidationError(f"{name} must be a positive integer.")
    return parsed


@library_bp.errorhandler(LibraryError)
def handle_library_error(exc: LibraryError):
    """Serialize LibraryError subclasses into standard API error payloads."""
    return error_response(exc.code, exc.message, exc.status_code)


@library_bp.get("")
def list_library_route():
    """List the authenticated user's personal anime library and summary stats."""
    user, auth_error = _require_authenticated_library_user(require_csrf_and_limit=False)
    if auth_error is not None:
        return auth_error

    status = request.args.get("status")
    sort = request.args.get("sort", default="updated")
    page = _parse_int_query_arg("page", default=1)
    limit = _parse_int_query_arg("limit", default=20)

    payload = _get_library_service().list_library(
        user["id"],
        status=status,
        sort=sort,
        page=page,
        limit=limit,
    )
    return jsonify({"ok": True, "data": payload}), 200


@library_bp.get("/entry/<int:anilist_id>")
def get_library_entry_route(anilist_id: int):
    """Retrieve a single personal library entry for the authenticated user."""
    user, auth_error = _require_authenticated_library_user(require_csrf_and_limit=False)
    if auth_error is not None:
        return auth_error

    entry = _get_library_service().get_entry(user["id"], anilist_id)
    return jsonify({"ok": True, "data": {"entry": entry}}), 200


@library_bp.put("/<int:anilist_id>")
def upsert_library_entry_route(anilist_id: int):
    """Add or replace a library entry using canonical AniList metadata."""
    user, auth_error = _require_authenticated_library_user(require_csrf_and_limit=True)
    if auth_error is not None:
        return auth_error

    payload, json_error = parse_json_body()
    if json_error is not None:
        return json_error

    entry, created = _get_library_service().upsert_entry(user["id"], anilist_id, payload)
    return jsonify({"ok": True, "data": {"entry": entry, "created": created}}), (
        201 if created else 200
    )


@library_bp.patch("/<int:anilist_id>")
def update_library_entry_route(anilist_id: int):
    """Partially update an existing personal library entry."""
    user, auth_error = _require_authenticated_library_user(require_csrf_and_limit=True)
    if auth_error is not None:
        return auth_error

    payload, json_error = parse_json_body()
    if json_error is not None:
        return json_error

    entry = _get_library_service().update_entry(user["id"], anilist_id, payload)
    return jsonify({"ok": True, "data": {"entry": entry}}), 200


@library_bp.delete("/<int:anilist_id>")
def delete_library_entry_route(anilist_id: int):
    """Delete an existing personal library entry."""
    user, auth_error = _require_authenticated_library_user(require_csrf_and_limit=True)
    if auth_error is not None:
        return auth_error

    result = _get_library_service().delete_entry(user["id"], anilist_id)
    return jsonify({"ok": True, "data": result}), 200
