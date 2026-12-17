"""Authentication API blueprint backed by SQLite, Werkzeug, and Flask sessions."""

from __future__ import annotations

import secrets

from flask import Blueprint, Flask, current_app, jsonify, session

from ._security import (
    CSRF_HEADER_NAME,
    check_rate_limit,
    error_response,
    get_or_create_csrf_token,
    parse_json_body,
    require_secret_key,
    validate_csrf,
)
from .identify import SlidingWindowRateLimiter

try:
    from backend.database import DatabaseManager
    from backend.services import AuthError, AuthService
except ImportError:  # Allows running directly via `python backend/app.py`
    from database import DatabaseManager
    from services import AuthError, AuthService

auth_bp = Blueprint("auth", __name__, url_prefix="/api/auth")


def init_auth_services(app: Flask) -> None:
    """Initialize app-scoped SQLite manager, AuthService, and auth rate limiter."""
    db_manager = app.extensions.get("db_manager")
    if not isinstance(db_manager, DatabaseManager):
        db_manager = DatabaseManager(app.config["DATABASE_PATH"])
        app.extensions["db_manager"] = db_manager

    if not isinstance(app.extensions.get("auth_service"), AuthService):
        app.extensions["auth_service"] = AuthService(db_manager)

    if not isinstance(app.extensions.get("auth_rate_limiter"), SlidingWindowRateLimiter):
        max_per_min = app.config.get("AUTH_RATE_LIMIT_PER_MINUTE", 10)
        app.extensions["auth_rate_limiter"] = SlidingWindowRateLimiter(
            max_requests=max_per_min,
            window_seconds=60,
        )


def _get_auth_service() -> AuthService:
    init_auth_services(current_app._get_current_object())
    return current_app.extensions["auth_service"]


def _get_rate_limiter() -> SlidingWindowRateLimiter:
    init_auth_services(current_app._get_current_object())
    return current_app.extensions["auth_rate_limiter"]


@auth_bp.get("/csrf")
def get_csrf_token():
    """Issue a session-bound CSRF token for state-changing auth requests."""
    config_error = require_secret_key()
    if config_error is not None:
        return config_error

    token = get_or_create_csrf_token()
    return jsonify({"ok": True, "data": {"csrfToken": token}})


@auth_bp.post("/register")
def register():
    """Register a new local user account and start an authenticated session."""
    config_error = require_secret_key()
    if config_error is not None:
        return config_error

    csrf_error = validate_csrf()
    if csrf_error is not None:
        return csrf_error

    rate_limit_error = check_rate_limit(
        _get_rate_limiter(),
        message="Too many authentication attempts. Please wait and try again.",
    )
    if rate_limit_error is not None:
        return rate_limit_error

    payload, parse_error = parse_json_body()
    if parse_error is not None:
        return parse_error

    try:
        user = _get_auth_service().register_user(
            email=payload.get("email"),
            password=payload.get("password"),
            username=payload.get("username"),
            display_name=payload.get("displayName"),
        )
    except AuthError as exc:
        return error_response(exc.code, str(exc), exc.status_code)

    session.clear()
    session["user_id"] = user["id"]
    session.permanent = True
    csrf_token = secrets.token_urlsafe(32)
    session["_csrf_token"] = csrf_token

    return (
        jsonify(
            {
                "ok": True,
                "data": {
                    "user": user,
                    "csrfToken": csrf_token,
                },
            }
        ),
        201,
    )


@auth_bp.post("/login")
def login():
    """Authenticate an existing user and regenerate the Flask cookie session."""
    config_error = require_secret_key()
    if config_error is not None:
        return config_error

    csrf_error = validate_csrf()
    if csrf_error is not None:
        return csrf_error

    rate_limit_error = check_rate_limit(
        _get_rate_limiter(),
        message="Too many authentication attempts. Please wait and try again.",
    )
    if rate_limit_error is not None:
        return rate_limit_error

    payload, parse_error = parse_json_body()
    if parse_error is not None:
        return parse_error

    try:
        user = _get_auth_service().authenticate_user(
            email=payload.get("email"),
            password=payload.get("password"),
        )
    except AuthError as exc:
        return error_response(exc.code, str(exc), exc.status_code)

    session.clear()
    session["user_id"] = user["id"]
    session.permanent = True
    csrf_token = secrets.token_urlsafe(32)
    session["_csrf_token"] = csrf_token

    return jsonify(
        {
            "ok": True,
            "data": {
                "user": user,
                "csrfToken": csrf_token,
            },
        }
    )


@auth_bp.post("/logout")
def logout():
    """Clear the authenticated user session."""
    config_error = require_secret_key()
    if config_error is not None:
        return config_error

    csrf_error = validate_csrf()
    if csrf_error is not None:
        return csrf_error

    session.clear()
    return jsonify({"ok": True, "data": {"loggedOut": True}})


@auth_bp.get("/me")
def get_current_user():
    """Return the currently authenticated user profile or 401 if unauthenticated."""
    config_error = require_secret_key()
    if config_error is not None:
        return config_error

    user_id = session.get("user_id")
    if not isinstance(user_id, int) or isinstance(user_id, bool):
        return error_response("UNAUTHENTICATED", "Authentication required.", 401)

    user = _get_auth_service().get_user_profile(user_id)
    if user is None:
        session.pop("user_id", None)
        return error_response("UNAUTHENTICATED", "Authentication required.", 401)

    csrf_token = get_or_create_csrf_token()
    return jsonify(
        {
            "ok": True,
            "data": {
                "user": user,
                "csrfToken": csrf_token,
            },
        }
    )
