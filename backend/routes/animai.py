"""ANIMAI conversational assistant API blueprint backed by Gemini and AniList."""

from __future__ import annotations

from typing import Any

from flask import Blueprint, Flask, current_app, jsonify, make_response, request
from werkzeug.exceptions import BadRequest

from .identify import SlidingWindowRateLimiter

try:
    from backend.services import (
        AniListClient,
        AnimaiService,
        GeminiClient,
        GeminiError,
        GeminiValidationError,
    )
    from backend.services.animai_service import MAX_MESSAGE_CHARS
except ImportError:  # Allows running directly via `python backend/app.py`
    from services import (
        AniListClient,
        AnimaiService,
        GeminiClient,
        GeminiError,
        GeminiValidationError,
    )
    from services.animai_service import MAX_MESSAGE_CHARS

animai_bp = Blueprint("animai", __name__, url_prefix="/api/animai")

MAX_CLIENT_HISTORY_ITEMS = 20
MAX_HISTORY_ITEM_CHARS = 2000


def init_animai_services(app: Flask) -> None:
    """Initialize shared app-scoped Gemini, AniList, ANIMAI, and rate-limiter instances."""
    anilist_client = app.extensions.get("anilist_client")
    if not isinstance(anilist_client, AniListClient):
        anilist_client = AniListClient(
            timeout_seconds=app.config.get("REQUEST_TIMEOUT_SECONDS", 10),
        )
        app.extensions["anilist_client"] = anilist_client

    gemini_client = app.extensions.get("gemini_client")
    if not isinstance(gemini_client, GeminiClient):
        gemini_client = GeminiClient(
            api_key=app.config.get("GEMINI_API_KEY", ""),
            model=app.config.get("GEMINI_MODEL", "gemini-3.8-flash"),
            timeout_seconds=app.config.get("GEMINI_TIMEOUT_SECONDS", 60),
            max_output_tokens=app.config.get("GEMINI_MAX_OUTPUT_TOKENS", 512),
        )
        app.extensions["gemini_client"] = gemini_client

    if not isinstance(app.extensions.get("animai_service"), AnimaiService):
        app.extensions["animai_service"] = AnimaiService(
            gemini_client=gemini_client,
            anilist_client=anilist_client,
        )

    if not isinstance(app.extensions.get("animai_rate_limiter"), SlidingWindowRateLimiter):
        max_per_min = app.config.get("ANIMAI_RATE_LIMIT_PER_MINUTE", 10)
        app.extensions["animai_rate_limiter"] = SlidingWindowRateLimiter(
            max_requests=max_per_min,
            window_seconds=60,
        )


def _get_rate_limiter() -> SlidingWindowRateLimiter:
    limiter = current_app.extensions.get("animai_rate_limiter")
    if isinstance(limiter, SlidingWindowRateLimiter):
        return limiter

    max_per_min = current_app.config.get("ANIMAI_RATE_LIMIT_PER_MINUTE", 10)
    limiter = SlidingWindowRateLimiter(max_requests=max_per_min, window_seconds=60)
    current_app.extensions["animai_rate_limiter"] = limiter
    return limiter


def _get_animai_service() -> AnimaiService:
    init_animai_services(current_app._get_current_object())
    service = current_app.extensions["animai_service"]
    gemini_client = current_app.extensions["gemini_client"]
    anilist_client = current_app.extensions["anilist_client"]

    # If a test replaced animai_service with a mock/stub, return it directly.
    if not hasattr(service, "gemini_client") or not hasattr(service, "anilist_client"):
        return service

    # Re-bind if tests replaced gemini_client or anilist_client in app.extensions.
    if service.gemini_client is not gemini_client or service.anilist_client is not anilist_client:
        service = AnimaiService(
            gemini_client=gemini_client,
            anilist_client=anilist_client,
        )
        current_app.extensions["animai_service"] = service
    return service


@animai_bp.errorhandler(GeminiError)
def handle_gemini_error(error: GeminiError):
    """Map Gemini and ANIMAI validation errors to structured JSON HTTP responses."""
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


@animai_bp.errorhandler(Exception)
def handle_unexpected_animai_error(error: Exception):
    """Return a safe JSON error response for unexpected ANIMAI failures."""
    current_app.logger.exception("Unhandled error in ANIMAI route.")
    return (
        jsonify(
            {
                "ok": False,
                "error": {
                    "code": "INTERNAL_ERROR",
                    "message": "An unexpected server error occurred while contacting ANIMAI.",
                },
            }
        ),
        500,
    )


def _validate_chat_payload(body: Any) -> tuple[str, list[dict[str, str]], int | None]:
    if not isinstance(body, dict):
        raise GeminiValidationError("JSON request body must be an object.")

    for forbidden_key in ("system", "systemPrompt", "system_prompt"):
        if forbidden_key in body:
            raise GeminiValidationError("Client-supplied system prompts are not permitted.")

    raw_message = body.get("message")
    if not isinstance(raw_message, str):
        raise GeminiValidationError("Field 'message' is required and must be a string.")
    message = raw_message.strip()
    if not message:
        raise GeminiValidationError("Field 'message' cannot be empty.")
    if len(message) > MAX_MESSAGE_CHARS:
        raise GeminiValidationError(
            f"Field 'message' must be {MAX_MESSAGE_CHARS} characters or fewer."
        )

    raw_history = body.get("history")
    if raw_history is not None:
        if not isinstance(raw_history, list):
            raise GeminiValidationError("Field 'history' must be a list of messages.")
        if len(raw_history) > MAX_CLIENT_HISTORY_ITEMS:
            raise GeminiValidationError(
                f"Field 'history' cannot exceed {MAX_CLIENT_HISTORY_ITEMS} messages."
            )
        for item in raw_history:
            if not isinstance(item, dict):
                raise GeminiValidationError("Each history entry must be an object.")
            role = item.get("role")
            content = item.get("content")
            if not isinstance(role, str) or role.strip().lower() not in ("user", "assistant"):
                raise GeminiValidationError(
                    "History entries may only use 'user' or 'assistant' roles."
                )
            if not isinstance(content, str):
                raise GeminiValidationError("Each history entry must include a string 'content'.")
            if len(content) > MAX_HISTORY_ITEM_CHARS:
                raise GeminiValidationError(
                    f"History message content must be {MAX_HISTORY_ITEM_CHARS} characters or fewer."
                )

    raw_context_id = body.get("contextAnimeId")
    context_anime_id: int | None = None
    if raw_context_id is not None:
        if isinstance(raw_context_id, bool) or not isinstance(raw_context_id, int) or raw_context_id < 1:
            raise GeminiValidationError("Field 'contextAnimeId' must be a positive integer.")
        context_anime_id = raw_context_id

    return (message, raw_history or [], context_anime_id)


@animai_bp.get("/status")
def animai_status():
    """Report whether the server Gemini API key and model are configured without calling Gemini."""
    status = _get_animai_service().get_status()
    return (
        jsonify(
            {
                "ok": True,
                "data": {
                    "configured": bool(status.get("configured", False)),
                    "ready": bool(status.get("ready", False)),
                    "modelConfigured": status.get("modelConfigured", ""),
                    "provider": status.get("provider", "gemini"),
                    "message": status.get("message", ""),
                },
                "meta": {
                    "source": "gemini",
                },
            }
        ),
        200,
    )


@animai_bp.post("/chat")
def animai_chat():
    """Handle an ANIMAI chat turn backed by Gemini and optional AniList grounding."""
    client_ip = request.remote_addr or "unknown"
    allowed, retry_after = _get_rate_limiter().check_and_consume(client_ip)
    if not allowed:
        response = make_response(
            jsonify(
                {
                    "ok": False,
                    "error": {
                        "code": "RATE_LIMITED",
                        "message": f"Too many ANIMAI chat requests. Please retry in {retry_after}s.",
                        "retryAfter": retry_after,
                    },
                }
            ),
            429,
        )
        response.headers["Retry-After"] = str(retry_after)
        return response

    if not request.is_json:
        return (
            jsonify(
                {
                    "ok": False,
                    "error": {
                        "code": "UNSUPPORTED_MEDIA_TYPE",
                        "message": "Request Content-Type must be application/json.",
                    },
                }
            ),
            415,
        )

    try:
        body = request.get_json(silent=False)
    except BadRequest:
        return (
            jsonify(
                {
                    "ok": False,
                    "error": {
                        "code": "INVALID_JSON",
                        "message": "Request body must contain valid JSON.",
                    },
                }
            ),
            400,
        )

    message, history, context_anime_id = _validate_chat_payload(body)

    result = _get_animai_service().chat(
        message=message,
        history=history,
        context_anime_id=context_anime_id,
    )

    return (
        jsonify(
            {
                "ok": True,
                "data": {
                    "reply": result["reply"],
                    "model": result["model"],
                    "doneReason": result["doneReason"],
                    "relatedAnime": result["relatedAnime"],
                    "grounded": result["grounded"],
                    "groundingStatus": result["groundingStatus"],
                    "historyLimit": result["historyLimit"],
                },
                "meta": {
                    "source": "gemini",
                    "groundingSource": "anilist" if result["grounded"] else "none",
                },
            }
        ),
        200,
    )
