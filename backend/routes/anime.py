"""Anime discovery API blueprint backed by AniListClient."""

from __future__ import annotations

from datetime import datetime, timezone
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

anime_bp = Blueprint("anime", __name__, url_prefix="/api/anime")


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
    try:
        return int(raw.strip())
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


def _default_season_and_year() -> tuple[str, int]:
    now = datetime.now(timezone.utc)
    month = now.month
    if month in (12, 1, 2):
        season = "WINTER"
    elif month in (3, 4, 5):
        season = "SPRING"
    elif month in (6, 7, 8):
        season = "SUMMER"
    else:
        season = "FALL"
    return (season, now.year)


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


@anime_bp.errorhandler(AniListError)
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


@anime_bp.errorhandler(Exception)
def handle_unexpected_anime_error(error: Exception):
    """Return a safe JSON error response for unexpected route failures."""
    current_app.logger.exception("Unhandled error in anime API route: %s", error)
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


@anime_bp.get("/trending")
def get_trending_anime():
    """Return currently trending anime from AniList."""
    page, per_page = _parse_pagination(default_per_page=6)
    result = _get_client().get_trending(page=page, per_page=per_page)
    return _success_list_response(result)


@anime_bp.get("/popular")
def get_popular_anime():
    """Return all-time popular anime from AniList."""
    page, per_page = _parse_pagination(default_per_page=6)
    result = _get_client().get_popular(page=page, per_page=per_page)
    return _success_list_response(result)


@anime_bp.get("/search")
def search_anime():
    """Search anime by title query, optional genre, and sort order."""
    page, per_page = _parse_pagination(default_per_page=12)
    raw_query = request.args.get("q")
    if raw_query is None:
        raw_query = request.args.get("search", "")
    query = raw_query.strip()
    genre = request.args.get("genre", "").strip()
    sort = request.args.get("sort", "popular-desc").strip() or "popular-desc"

    if len(query) > 80:
        raise AniListValidationError("Query parameter 'q' must be 80 characters or fewer.")
    if len(genre) > 40:
        raise AniListValidationError("Query parameter 'genre' must be 40 characters or fewer.")

    result = _get_client().search_anime(
        query=query,
        genre=genre,
        sort=sort,
        page=page,
        per_page=per_page,
    )
    return _success_list_response(
        result,
        extra_data={
            "query": query,
            "genre": genre or "All",
            "sort": sort,
        },
    )


@anime_bp.get("/seasonal")
def get_seasonal_anime():
    """Return anime for a specific release season and year."""
    page, per_page = _parse_pagination(default_per_page=12)
    default_season, default_year = _default_season_and_year()

    raw_season = request.args.get("season")
    if raw_season is None:
        season = default_season
    else:
        season = raw_season.strip().upper()
        if not season:
            raise AniListValidationError("Query parameter 'season' cannot be empty.")

    year = _parse_int_param("year", request.args.get("year"), default=default_year)
    max_year = datetime.now(timezone.utc).year + 2
    if year < 1940 or year > max_year:
        raise AniListValidationError(
            f"Query parameter 'year' must be between 1940 and {max_year}."
        )

    sort = request.args.get("sort", "popular-desc").strip() or "popular-desc"

    result = _get_client().get_seasonal(
        season=season,
        year=year,
        sort=sort,
        page=page,
        per_page=per_page,
    )
    return _success_list_response(
        result,
        extra_data={
            "season": result["season"],
            "year": result["year"],
            "sort": sort,
        },
    )


@anime_bp.get("/genre/<string:genre_name>")
def get_anime_by_genre(genre_name: str):
    """Return anime matching a specific genre path parameter."""
    page, per_page = _parse_pagination(default_per_page=12)
    clean_genre = genre_name.strip()
    if not clean_genre:
        raise AniListValidationError("Path parameter 'genre_name' cannot be empty.")
    if len(clean_genre) > 40:
        raise AniListValidationError("Path parameter 'genre_name' must be 40 characters or fewer.")

    sort = request.args.get("sort", "popular-desc").strip() or "popular-desc"

    result = _get_client().get_by_genre(
        genre=clean_genre,
        sort=sort,
        page=page,
        per_page=per_page,
    )
    return _success_list_response(
        result,
        extra_data={
            "genre": clean_genre,
            "sort": sort,
        },
    )


@anime_bp.get("/<int:anime_id>")
def get_anime_details(anime_id: int):
    """Return detailed metadata for a single AniList anime ID."""
    result = _get_client().get_anime_by_id(anime_id)
    return (
        jsonify(
            {
                "ok": True,
                "data": {
                    "anime": result["anime"],
                },
                "meta": {
                    "cached": result["cached"],
                    "source": "anilist",
                },
            }
        ),
        200,
    )
