"""Character database discovery API blueprint backed by AniListClient."""

from __future__ import annotations

from typing import Any

from flask import Blueprint, current_app, jsonify, make_response, request

try:
    from backend.services import (
        AniListClient,
        AniListError,
        AniListValidationError,
    )
except ImportError:  # Allows running directly via `python backend/app.py`
    from services import (
        AniListClient,
        AniListError,
        AniListValidationError,
    )

characters_bp = Blueprint("characters", __name__, url_prefix="/api/characters")


def _get_client() -> AniListClient:
    """Return an app-scoped AniListClient instance configured from Flask app settings."""
    client = current_app.extensions.get("anilist_client")
    if isinstance(client, AniListClient):
        return client

    timeout = current_app.config.get("REQUEST_TIMEOUT_SECONDS", 10)
    client = AniListClient(timeout_seconds=timeout)
    current_app.extensions["anilist_client"] = client
    return client


def _parse_int_param(name: str, raw: str | None, default: int) -> int:
    if raw is None or not raw.strip():
        return default
    stripped = raw.strip()
    if not stripped.lstrip("+-").isascii():
        raise AniListValidationError(f"Query parameter '{name}' must be a valid integer.")
    try:
        return int(stripped)
    except ValueError as exc:
        raise AniListValidationError(f"Query parameter '{name}' must be a valid integer.") from exc


def _parse_pagination(default_per_page: int = 12) -> tuple[int, int]:
    page = _parse_int_param("page", request.args.get("page"), default=1)
    raw_per_page = request.args.get("perPage")
    param_name = "perPage"
    if raw_per_page is None:
        raw_per_page = request.args.get("per_page")
        param_name = "per_page"
    per_page = _parse_int_param(param_name, raw_per_page, default=default_per_page)

    if page < 1:
        raise AniListValidationError("Query parameter 'page' must be at least 1.")
    if per_page < 1 or per_page > 25:
        raise AniListValidationError(f"Query parameter '{param_name}' must be between 1 and 25.")
    return (page, per_page)


def _success_list_response(
    result: dict[str, Any],
    extra_data: dict[str, Any] | None = None,
):
    data: dict[str, Any] = {"items": result["items"]}
    if extra_data:
        data.update(extra_data)

    return (
        jsonify(
            {
                "ok": True,
                "data": data,
                "meta": {
                    "pageInfo": result["pageInfo"],
                    "cached": result["cached"],
                    "source": "anilist",
                },
            }
        ),
        200,
    )


@characters_bp.errorhandler(AniListError)
def handle_anilist_error(error: AniListError):
    """Map AniList client exceptions to structured JSON HTTP responses."""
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


@characters_bp.errorhandler(Exception)
def handle_unexpected_character_error(error: Exception):
    """Return a safe JSON error response for unexpected character route failures."""
    current_app.logger.exception("Unhandled error in characters API route: %s", error)
    return (
        jsonify(
            {
                "ok": False,
                "error": {
                    "code": "INTERNAL_ERROR",
                    "message": "An unexpected server error occurred.",
                },
            }
        ),
        500,
    )


@characters_bp.get("/popular")
def get_popular_characters():
    """Return most-favorited anime characters from AniList."""
    page, per_page = _parse_pagination(default_per_page=12)
    result = _get_client().get_popular_characters(page=page, per_page=per_page)
    return _success_list_response(result)


@characters_bp.get("/search")
def search_characters():
    """Search characters by name query or browse sorted characters when query is empty."""
    page, per_page = _parse_pagination(default_per_page=12)
    raw_query = request.args.get("q")
    if raw_query is None:
        raw_query = request.args.get("search", "")
    query = raw_query.strip()
    if len(query) > 80:
        raise AniListValidationError("Query parameter 'q' must be 80 characters or fewer.")

    raw_sort = request.args.get("sort")
    requested_sort = raw_sort.strip() if isinstance(raw_sort, str) and raw_sort.strip() else None
    effective_sort = requested_sort or ("relevance" if query else "popular-desc")
    if not query and effective_sort.lower() in {"relevance", "search-match", "search_match"}:
        effective_sort = "popular-desc"

    result = _get_client().search_characters(
        query=query,
        sort=requested_sort,
        page=page,
        per_page=per_page,
    )
    return _success_list_response(
        result,
        extra_data={
            "query": query,
            "sort": effective_sort,
        },
    )


@characters_bp.get("/<int:character_id>")
def get_character_details(character_id: int):
    """Return detailed metadata, anime appearances, and voice actors for a character ID."""
    result = _get_client().get_character_by_id(character_id)
    return (
        jsonify(
            {
                "ok": True,
                "data": {
                    "character": result["character"],
                },
                "meta": {
                    "cached": result["cached"],
                    "source": "anilist",
                },
            }
        ),
        200,
    )
