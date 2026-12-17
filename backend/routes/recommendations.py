"""Personalized anime recommendations API blueprint."""

from __future__ import annotations

from typing import Any

from flask import Blueprint, current_app, jsonify, make_response, request, session

from ._security import error_response, get_optional_viewer_id
from .auth import init_auth_services

try:
    from backend.database import DatabaseManager
    from backend.services import (
        AniListClient,
        AuthError,
        RecommendationError,
        RecommendationService,
        RecommendationValidationError,
    )
except ImportError:  # Allows running directly via `python backend/app.py`
    from database import DatabaseManager
    from services import (
        AniListClient,
        AuthError,
        RecommendationError,
        RecommendationService,
        RecommendationValidationError,
    )

recommendations_bp = Blueprint(
    "recommendations",
    __name__,
    url_prefix="/api/recommendations",
)


def init_recommendation_services(app: Any) -> RecommendationService:
    """Attach recommendation service dependencies to the Flask app."""
    init_auth_services(app)
    db_manager = app.extensions.get("db_manager") or DatabaseManager(app.config["DATABASE_PATH"])
    app.extensions["db_manager"] = db_manager

    anilist_client = app.extensions.get("anilist_client")
    if not isinstance(anilist_client, AniListClient):
        timeout = app.config.get("REQUEST_TIMEOUT_SECONDS", 10)
        anilist_client = AniListClient(timeout_seconds=timeout)
        app.extensions["anilist_client"] = anilist_client

    service = app.extensions.get("recommendation_service")
    if not isinstance(service, RecommendationService):
        service = RecommendationService(db_manager, anilist_client)
        app.extensions["recommendation_service"] = service
    return service


def _get_recommendation_service() -> RecommendationService:
    service = current_app.extensions.get("recommendation_service")
    if isinstance(service, RecommendationService):
        return service
    return init_recommendation_services(current_app)


def _get_auth_service():
    service = current_app.extensions.get("auth_service")
    if service is None:
        service = init_auth_services(current_app)
    return service


def _parse_int_param(name: str, raw: str | None, default: int) -> int:
    if raw is None or raw == "":
        return default
    stripped = raw.strip()
    if not stripped or not stripped.isascii() or not stripped.isdigit():
        raise RecommendationValidationError(f"Query parameter '{name}' must be a valid integer.")
    try:
        return int(stripped)
    except ValueError as exc:
        raise RecommendationValidationError(
            f"Query parameter '{name}' must be a valid integer."
        ) from exc


def _parse_pagination(default_per_page: int = 12) -> tuple[int, int]:
    page = _parse_int_param("page", request.args.get("page"), default=1)
    raw_per_page = request.args.get("perPage")
    param_name = "perPage"
    if raw_per_page is None:
        raw_per_page = request.args.get("per_page")
        param_name = "per_page"
    per_page = _parse_int_param(param_name, raw_per_page, default=default_per_page)

    if page < 1:
        raise RecommendationValidationError("Query parameter 'page' must be at least 1.")
    if per_page < 1 or per_page > 24:
        raise RecommendationValidationError(
            f"Query parameter '{param_name}' must be between 1 and 24."
        )
    return (page, per_page)


@recommendations_bp.errorhandler(RecommendationError)
def handle_recommendation_error(error: RecommendationError):
    """Map recommendation service exceptions to structured JSON HTTP responses."""
    payload: dict[str, Any] = {
        "ok": False,
        "error": {
            "code": error.code,
            "message": error.message,
        },
    }
    if error.retry_after is not None:
        payload["error"]["retryAfter"] = error.retry_after

    response = make_response(jsonify(payload), error.status_code)
    if error.retry_after is not None:
        response.headers["Retry-After"] = str(error.retry_after)
    return response


@recommendations_bp.errorhandler(Exception)
def handle_unexpected_recommendation_error(error: Exception):
    """Return a safe JSON error response for unexpected recommendation failures."""
    current_app.logger.exception("Unhandled error in recommendations API route: %s", error)
    return error_response("INTERNAL_ERROR", "An unexpected server error occurred.", 500)


@recommendations_bp.get("")
def get_recommendations_route():
    """Return personalized or cold-start anime recommendations for the active viewer."""
    page, per_page = _parse_pagination(default_per_page=12)

    viewer_id = get_optional_viewer_id()
    is_authenticated = False
    if viewer_id is not None:
        try:
            user = _get_auth_service().get_user_profile(viewer_id)
        except AuthError:
            user = None
        if user is None:
            session.clear()
            viewer_id = None
        else:
            is_authenticated = True

    result = _get_recommendation_service().get_recommendations(
        user_id=viewer_id,
        page=page,
        per_page=per_page,
    )

    response = make_response(
        jsonify(
            {
                "ok": True,
                "data": {
                    "items": result["items"],
                    "profileSummary": result["profileSummary"],
                },
                "meta": {
                    "mode": result["mode"],
                    "isPersonalized": result["isPersonalized"],
                    "excludedCount": result["excludedCount"],
                    "pagination": result["pagination"],
                    "cached": result["cached"],
                    "source": "hybrid",
                },
            }
        ),
        200,
    )
    response.headers["Cache-Control"] = "private, no-store" if is_authenticated else "no-store"
    return response
