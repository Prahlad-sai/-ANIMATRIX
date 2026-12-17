"""Shared authentication, CSRF, JSON parsing, and rate-limit helpers for routes."""

from __future__ import annotations

import secrets
from typing import Any

from flask import current_app, jsonify, make_response, request, session
from werkzeug.exceptions import BadRequest

from .identify import SlidingWindowRateLimiter

CSRF_HEADER_NAME = "X-CSRF-Token"


def error_response(code: str, message: str, status_code: int):
    """Build a standard JSON error response without exposing internals."""
    return jsonify({"ok": False, "error": {"code": code, "message": message}}), status_code


def has_secret_key() -> bool:
    """Return True when Flask SECRET_KEY is configured and non-empty."""
    secret = current_app.secret_key
    return isinstance(secret, str) and bool(secret.strip())


def require_secret_key():
    """Return a 503 JSON error response when Flask SECRET_KEY is unset."""
    if not has_secret_key():
        return error_response(
            "AUTH_NOT_CONFIGURED",
            "Authentication sessions are not configured on the server. Set FLASK_SECRET_KEY in .env.",
            503,
        )
    return None


def get_or_create_csrf_token() -> str:
    """Return the active session CSRF token, creating one if needed."""
    token = session.get("_csrf_token")
    if isinstance(token, str) and len(token) >= 16:
        return token
    token = secrets.token_urlsafe(32)
    session["_csrf_token"] = token
    return token


def validate_csrf():
    """Validate X-CSRF-Token header against the session-bound CSRF token."""
    expected = session.get("_csrf_token")
    provided = request.headers.get(CSRF_HEADER_NAME, "")
    if (
        not isinstance(expected, str)
        or not expected
        or not isinstance(provided, str)
        or not provided
        or not secrets.compare_digest(expected, provided)
    ):
        return error_response(
            "CSRF_INVALID",
            "Missing or invalid CSRF token.",
            403,
        )
    return None


def parse_json_body() -> tuple[dict[str, Any] | None, Any]:
    """Validate application/json content type and decode an object body."""
    if not request.is_json:
        return None, error_response(
            "INVALID_CONTENT_TYPE",
            "Request content type must be application/json.",
            415,
        )
    try:
        payload = request.get_json(silent=False)
    except BadRequest:
        return None, error_response(
            "INVALID_JSON",
            "Malformed JSON request body.",
            400,
        )
    if not isinstance(payload, dict):
        return None, error_response(
            "INVALID_REQUEST",
            "Request JSON body must be an object.",
            400,
        )
    return payload, None


def check_rate_limit(limiter: SlidingWindowRateLimiter, *, message: str):
    """Apply per-IP sliding-window rate limiting and return 429 on excess traffic."""
    client_key = request.remote_addr or "unknown"
    allowed, retry_after = limiter.check_and_consume(client_key)
    if not allowed:
        response = make_response(
            jsonify(
                {
                    "ok": False,
                    "error": {
                        "code": "RATE_LIMITED",
                        "message": message,
                    },
                }
            ),
            429,
        )
        response.headers["Retry-After"] = str(retry_after)
        return response
    return None


def get_optional_viewer_id() -> int | None:
    """Safely read authenticated user_id from session on public GET endpoints."""
    if not has_secret_key():
        return None
    user_id = session.get("user_id")
    if isinstance(user_id, int) and not isinstance(user_id, bool) and user_id > 0:
        return user_id
    return None
