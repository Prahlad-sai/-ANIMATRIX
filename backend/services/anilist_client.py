"""Public AniList GraphQL v2 client with caching, rate-limit tracking, and error handling."""

from __future__ import annotations

from collections.abc import Sequence
import os
import threading
import time
from typing import Any

import requests

from .cache import TTLCache, build_cache_key
from .formatter import (
    format_anime_detail,
    format_anime_list,
    format_anime_summary,
    format_character_detail,
    format_character_list,
    format_page_info,
)

DEFAULT_ANILIST_API_URL = "https://graphql.anilist.co"
VALID_SEASONS = {"WINTER", "SPRING", "SUMMER", "FALL"}
MAX_BATCH_ANIME_IDS = 25

SORT_MAPPING: dict[str, list[str]] = {
    "rating-desc": ["SCORE_DESC", "POPULARITY_DESC"],
    "score_desc": ["SCORE_DESC", "POPULARITY_DESC"],
    "popular-desc": ["POPULARITY_DESC"],
    "popularity_desc": ["POPULARITY_DESC"],
    "trending-desc": ["TRENDING_DESC", "POPULARITY_DESC"],
    "trending_desc": ["TRENDING_DESC", "POPULARITY_DESC"],
    "alpha-asc": ["TITLE_ROMAJI"],
    "title_romaji": ["TITLE_ROMAJI"],
    "alpha-desc": ["TITLE_ROMAJI_DESC"],
    "title_romaji_desc": ["TITLE_ROMAJI_DESC"],
}

CHARACTER_SORT_MAPPING: dict[str, list[str]] = {
    "popular-desc": ["FAVOURITES_DESC"],
    "favourites-desc": ["FAVOURITES_DESC"],
    "favourites_desc": ["FAVOURITES_DESC"],
    "relevance": ["SEARCH_MATCH", "FAVOURITES_DESC"],
    "search-match": ["SEARCH_MATCH", "FAVOURITES_DESC"],
    "search_match": ["SEARCH_MATCH", "FAVOURITES_DESC"],
    "id-asc": ["ID"],
    "id": ["ID"],
    "id-desc": ["ID_DESC"],
    "id_desc": ["ID_DESC"],
}

_MEDIA_SUMMARY_FIELDS = """
id
title {
  romaji
  english
  native
}
format
status
episodes
season
seasonYear
averageScore
popularity
trending
genres
coverImage {
  extraLarge
  large
  medium
  color
}
siteUrl
"""

_PAGE_ANIME_QUERY = f"""
query (
  $page: Int,
  $perPage: Int,
  $search: String,
  $genreIn: [String],
  $season: MediaSeason,
  $seasonYear: Int,
  $sort: [MediaSort]
) {{
  Page(page: $page, perPage: $perPage) {{
    pageInfo {{
      total
      perPage
      currentPage
      lastPage
      hasNextPage
    }}
    media(
      type: ANIME,
      isAdult: false,
      search: $search,
      genre_in: $genreIn,
      season: $season,
      seasonYear: $seasonYear,
      sort: $sort
    ) {{
      {_MEDIA_SUMMARY_FIELDS}
    }}
  }}
}}
"""

_ANIME_BY_ID_QUERY = f"""
query ($id: Int!) {{
  Media(id: $id, type: ANIME, isAdult: false) {{
    {_MEDIA_SUMMARY_FIELDS}
    description(asHtml: false)
    bannerImage
    duration
    source
    studios(isMain: true) {{
      nodes {{
        id
        name
        isAnimationStudio
      }}
    }}
    tags {{
      name
      isMediaSpoiler
    }}
    trailer {{
      id
      site
      thumbnail
    }}
    nextAiringEpisode {{
      episode
      airingAt
      timeUntilAiring
    }}
  }}
}}
"""

_BATCH_ANIME_SUMMARIES_QUERY = f"""
query (
  $perPage: Int,
  $idIn: [Int]
) {{
  Page(page: 1, perPage: $perPage) {{
    media(
      id_in: $idIn,
      type: ANIME,
      isAdult: false
    ) {{
      isAdult
      type
      {_MEDIA_SUMMARY_FIELDS}
    }}
  }}
}}
"""

_PAGE_CHARACTER_QUERY = """
query (
  $page: Int,
  $perPage: Int,
  $search: String,
  $sort: [CharacterSort]
) {
  Page(page: $page, perPage: $perPage) {
    pageInfo {
      total
      perPage
      currentPage
      lastPage
      hasNextPage
    }
    characters(search: $search, sort: $sort) {
      id
      name {
        full
        native
        alternative
      }
      image {
        large
        medium
      }
      favourites
      siteUrl
      media(type: ANIME, sort: [POPULARITY_DESC], page: 1, perPage: 3) {
        edges {
          characterRole
          node {
            id
            type
            isAdult
            title {
              romaji
              english
              native
            }
            coverImage {
              extraLarge
              large
              medium
              color
            }
          }
        }
      }
    }
  }
}
"""

_CHARACTER_BY_ID_QUERY = f"""
query ($id: Int!) {{
  Character(id: $id) {{
    id
    name {{
      full
      native
      alternative
    }}
    image {{
      large
      medium
    }}
    description(asHtml: false)
    gender
    age
    dateOfBirth {{
      year
      month
      day
    }}
    favourites
    siteUrl
    media(type: ANIME, sort: [POPULARITY_DESC], page: 1, perPage: 12) {{
      edges {{
        characterRole
        voiceActorRoles(sort: [RELEVANCE, ID]) {{
          roleNotes
          voiceActor {{
            id
            name {{
              full
              native
            }}
            languageV2
            image {{
              large
              medium
            }}
            siteUrl
          }}
        }}
        node {{
          isAdult
          type
          {_MEDIA_SUMMARY_FIELDS}
        }}
      }}
    }}
  }}
}}
"""


class AniListError(Exception):
    """Base exception for AniList API client failures."""

    def __init__(
        self,
        message: str,
        code: str = "ANILIST_ERROR",
        status_code: int = 502,
        retry_after: int | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code
        self.retry_after = retry_after


class AniListValidationError(AniListError):
    """Raised when caller inputs fail local validation before querying AniList."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="VALIDATION_ERROR", status_code=400)


class AniListNotFoundError(AniListError):
    """Raised when the requested anime resource does not exist on AniList."""

    def __init__(self, message: str = "Anime not found.") -> None:
        super().__init__(message, code="NOT_FOUND", status_code=404)


class AniListRateLimitError(AniListError):
    """Raised when AniList rate limits are exceeded or an active cooldown is running."""

    def __init__(self, message: str, retry_after: int = 60) -> None:
        super().__init__(
            message,
            code="RATE_LIMITED",
            status_code=429,
            retry_after=retry_after,
        )


class AniListUpstreamError(AniListError):
    """Raised when AniList is unreachable, times out, or returns an invalid payload."""

    def __init__(self, message: str, code: str = "UPSTREAM_ERROR", status_code: int = 502) -> None:
        super().__init__(message, code=code, status_code=status_code)


def _parse_optional_int(raw: str | None) -> int | None:
    if raw is None:
        return None
    try:
        return int(raw.strip())
    except ValueError:
        return None


def _env_int(name: str, default: int, minimum: int = 1) -> int:
    parsed = _parse_optional_int(os.getenv(name))
    if parsed is None or parsed < minimum:
        return default
    return parsed


class AniListClient:
    """Reusable HTTP client for public AniList GraphQL v2 queries."""

    def __init__(
        self,
        api_url: str | None = None,
        timeout_seconds: int | None = None,
        cache: TTLCache | None = None,
        session: requests.Session | None = None,
    ) -> None:
        self.api_url = (api_url or os.getenv("ANILIST_API_URL") or DEFAULT_ANILIST_API_URL).strip()
        self.timeout_seconds = (
            timeout_seconds
            if timeout_seconds is not None and timeout_seconds >= 1
            else _env_int("REQUEST_TIMEOUT_SECONDS", default=10, minimum=1)
        )
        self.cache = cache or TTLCache(
            default_ttl_seconds=_env_int("ANILIST_CACHE_TTL_SECONDS", default=300, minimum=1),
            max_entries=_env_int("ANILIST_CACHE_MAX_ENTRIES", default=256, minimum=1),
        )
        self._session = session or requests.Session()
        self._session.headers.update(
            {
                "Accept": "application/json",
                "Content-Type": "application/json",
                "User-Agent": "ANIMATRIX-Backend/0.2",
            }
        )
        self._rate_lock = threading.Lock()
        self._cooldown_until: float = 0.0
        self._rate_limit: dict[str, int | None] = {
            "limit": None,
            "remaining": None,
            "reset": None,
        }

    def get_rate_limit_status(self) -> dict[str, Any]:
        """Return the latest observed AniList rate-limit headers and cooldown state."""
        now = time.monotonic()
        with self._rate_lock:
            cooldown_remaining = max(0, int(self._cooldown_until - now))
            return {
                "limit": self._rate_limit["limit"],
                "remaining": self._rate_limit["remaining"],
                "reset": self._rate_limit["reset"],
                "cooldownSeconds": cooldown_remaining,
            }

    def _update_rate_headers(self, headers: Any) -> None:
        if not headers:
            return
        limit = _parse_optional_int(headers.get("X-RateLimit-Limit"))
        remaining = _parse_optional_int(headers.get("X-RateLimit-Remaining"))
        reset = _parse_optional_int(headers.get("X-RateLimit-Reset"))
        with self._rate_lock:
            if limit is not None:
                self._rate_limit["limit"] = limit
            if remaining is not None:
                self._rate_limit["remaining"] = remaining
            if reset is not None:
                self._rate_limit["reset"] = reset

    def _check_cooldown(self) -> None:
        now = time.monotonic()
        with self._rate_lock:
            if self._cooldown_until > now:
                wait_seconds = max(1, int(self._cooldown_until - now) + 1)
                raise AniListRateLimitError(
                    f"AniList rate limit cooldown active. Retry in {wait_seconds}s.",
                    retry_after=wait_seconds,
                )

    def _set_cooldown(self, retry_after: int) -> None:
        seconds = max(1, min(retry_after, 300))
        with self._rate_lock:
            self._cooldown_until = time.monotonic() + seconds

    def execute_query(self, query: str, variables: dict[str, Any] | None = None) -> dict[str, Any]:
        """Send a GraphQL POST request to AniList and return the parsed `data` object."""
        self._check_cooldown()

        cleaned_variables = {
            key: value for key, value in (variables or {}).items() if value is not None
        }
        payload = {"query": query, "variables": cleaned_variables}

        try:
            response = self._session.post(
                self.api_url,
                json=payload,
                timeout=self.timeout_seconds,
            )
        except requests.Timeout as exc:
            raise AniListUpstreamError(
                "AniList API request timed out.",
                code="UPSTREAM_TIMEOUT",
                status_code=504,
            ) from exc
        except requests.RequestException as exc:
            raise AniListUpstreamError(
                "Unable to connect to the AniList API.",
                code="UPSTREAM_UNAVAILABLE",
                status_code=503,
            ) from exc

        self._update_rate_headers(response.headers)

        if response.status_code == 429:
            retry_after = _parse_optional_int(response.headers.get("Retry-After")) or 60
            self._set_cooldown(retry_after)
            raise AniListRateLimitError(
                f"AniList rate limit exceeded. Retry in {retry_after}s.",
                retry_after=retry_after,
            )

        try:
            body = response.json()
        except ValueError as exc:
            raise AniListUpstreamError(
                f"AniList returned non-JSON response (HTTP {response.status_code}).",
                code="UPSTREAM_INVALID_RESPONSE",
                status_code=502,
            ) from exc

        if not isinstance(body, dict):
            raise AniListUpstreamError(
                "AniList returned an unexpected response structure.",
                code="UPSTREAM_INVALID_RESPONSE",
                status_code=502,
            )

        errors = body.get("errors")
        if isinstance(errors, list) and errors:
            first_error = errors[0] if isinstance(errors[0], dict) else {}
            err_message = str(first_error.get("message") or "AniList GraphQL query error.")
            err_status = _parse_optional_int(str(first_error.get("status"))) or response.status_code
            if err_status == 404 or "not found" in err_message.lower():
                raise AniListNotFoundError("Requested anime was not found on AniList.")
            raise AniListUpstreamError(err_message, code="GRAPHQL_ERROR", status_code=502)

        if response.status_code == 404:
            raise AniListNotFoundError("Requested anime was not found on AniList.")

        if not response.ok:
            raise AniListUpstreamError(
                f"AniList API returned HTTP {response.status_code}.",
                code="UPSTREAM_HTTP_ERROR",
                status_code=502,
            )

        data = body.get("data")
        if not isinstance(data, dict):
            raise AniListUpstreamError(
                "AniList response did not include a data payload.",
                code="UPSTREAM_INVALID_RESPONSE",
                status_code=502,
            )
        return data

    @staticmethod
    def _validate_pagination(page: int, per_page: int) -> tuple[int, int]:
        if page < 1:
            raise AniListValidationError("Parameter 'page' must be at least 1.")
        if per_page < 1 or per_page > 25:
            raise AniListValidationError("Parameter 'per_page' must be between 1 and 25.")
        return (page, per_page)

    @staticmethod
    def _resolve_sort(sort_key: str | None, default: str = "popular-desc") -> list[str]:
        normalized = (sort_key or default).strip().lower()
        mapped = SORT_MAPPING.get(normalized)
        if mapped is None:
            valid = ", ".join(sorted(SORT_MAPPING.keys()))
            raise AniListValidationError(f"Unsupported sort option '{sort_key}'. Valid values: {valid}.")
        return mapped

    def _fetch_page(
        self,
        cache_prefix: str,
        variables: dict[str, Any],
        ttl_seconds: int = 300,
    ) -> dict[str, Any]:
        cache_key = build_cache_key(cache_prefix, **variables)
        cached = self.cache.get(cache_key)
        if cached is not None:
            return {
                "items": cached["items"],
                "pageInfo": cached["pageInfo"],
                "cached": True,
            }

        data = self.execute_query(_PAGE_ANIME_QUERY, variables)
        page_block = data.get("Page")
        if not isinstance(page_block, dict):
            raise AniListUpstreamError(
                "AniList response did not include a Page object.",
                code="UPSTREAM_INVALID_RESPONSE",
                status_code=502,
            )

        formatted = {
            "items": format_anime_list(page_block.get("media")),
            "pageInfo": format_page_info(page_block.get("pageInfo")),
        }
        self.cache.set(cache_key, formatted, ttl_seconds=ttl_seconds)

        return {
            "items": formatted["items"],
            "pageInfo": formatted["pageInfo"],
            "cached": False,
        }

    def get_trending(self, page: int = 1, per_page: int = 6) -> dict[str, Any]:
        """Fetch currently trending anime from AniList."""
        page, per_page = self._validate_pagination(page, per_page)
        return self._fetch_page(
            "trending",
            {
                "page": page,
                "perPage": per_page,
                "sort": ["TRENDING_DESC", "POPULARITY_DESC"],
            },
            ttl_seconds=600,
        )

    def get_popular(self, page: int = 1, per_page: int = 6) -> dict[str, Any]:
        """Fetch all-time popular anime from AniList."""
        page, per_page = self._validate_pagination(page, per_page)
        return self._fetch_page(
            "popular",
            {
                "page": page,
                "perPage": per_page,
                "sort": ["POPULARITY_DESC"],
            },
            ttl_seconds=600,
        )

    def search_anime(
        self,
        query: str = "",
        genre: str = "",
        sort: str = "popular-desc",
        page: int = 1,
        per_page: int = 12,
    ) -> dict[str, Any]:
        """Search and filter anime by title query, optional genre, and sort order."""
        page, per_page = self._validate_pagination(page, per_page)
        clean_query = query.strip() if isinstance(query, str) else ""
        clean_genre = genre.strip() if isinstance(genre, str) else ""

        if len(clean_query) > 80:
            raise AniListValidationError("Search query must be 80 characters or fewer.")

        sort_enums = self._resolve_sort(sort, default="popular-desc")
        variables: dict[str, Any] = {
            "page": page,
            "perPage": per_page,
            "sort": sort_enums,
        }
        if clean_query:
            variables["search"] = clean_query
        if clean_genre and clean_genre.lower() != "all":
            variables["genreIn"] = [clean_genre]

        return self._fetch_page("search", variables, ttl_seconds=180)

    def get_by_genre(
        self,
        genre: str,
        sort: str = "popular-desc",
        page: int = 1,
        per_page: int = 12,
    ) -> dict[str, Any]:
        """Fetch anime filtered by a specific genre name."""
        clean_genre = genre.strip() if isinstance(genre, str) else ""
        if not clean_genre:
            raise AniListValidationError("Parameter 'genre' is required.")
        return self.search_anime(
            query="",
            genre=clean_genre,
            sort=sort,
            page=page,
            per_page=per_page,
        )

    def get_seasonal(
        self,
        season: str,
        year: int,
        sort: str = "popular-desc",
        page: int = 1,
        per_page: int = 12,
    ) -> dict[str, Any]:
        """Fetch seasonal anime for a valid MediaSeason and release year."""
        page, per_page = self._validate_pagination(page, per_page)
        clean_season = season.strip().upper() if isinstance(season, str) else ""
        if clean_season not in VALID_SEASONS:
            raise AniListValidationError(
                "Parameter 'season' must be one of: WINTER, SPRING, SUMMER, FALL."
            )
        if isinstance(year, bool) or not isinstance(year, int) or year < 1940 or year > 2100:
            raise AniListValidationError("Parameter 'year' must be an integer between 1940 and 2100.")

        sort_enums = self._resolve_sort(sort, default="popular-desc")
        result = self._fetch_page(
            "seasonal",
            {
                "page": page,
                "perPage": per_page,
                "season": clean_season,
                "seasonYear": year,
                "sort": sort_enums,
            },
            ttl_seconds=600,
        )
        result["season"] = clean_season
        result["year"] = year
        return result

    def get_anime_by_id(self, anime_id: int) -> dict[str, Any]:
        """Fetch detailed metadata for a single AniList anime ID."""
        if isinstance(anime_id, bool) or not isinstance(anime_id, int) or anime_id < 1:
            raise AniListValidationError("Parameter 'anime_id' must be a positive integer.")

        cache_key = build_cache_key("detail", id=anime_id)
        cached = self.cache.get(cache_key)
        if cached is not None:
            return {"anime": cached, "cached": True}

        data = self.execute_query(_ANIME_BY_ID_QUERY, {"id": anime_id})
        media = data.get("Media")
        if not isinstance(media, dict):
            raise AniListNotFoundError(f"Anime with id {anime_id} was not found.")

        formatted = format_anime_detail(media)
        self.cache.set(cache_key, formatted, ttl_seconds=900)
        return {"anime": formatted, "cached": False}

    def get_anime_summaries_by_ids(
        self,
        anime_ids: Sequence[int],
    ) -> dict[int, dict[str, Any]]:
        """Fetch and cache normalized anime summaries for up to 25 unique positive IDs."""
        if anime_ids is None:
            return {}
        if isinstance(anime_ids, (str, bytes)) or not isinstance(anime_ids, Sequence):
            raise AniListValidationError("Parameter 'anime_ids' must be a sequence of anime IDs.")

        bounded_ids: list[int] = []
        seen_ids: set[int] = set()
        for raw_id in anime_ids:
            if isinstance(raw_id, bool) or not isinstance(raw_id, int) or raw_id < 1:
                continue
            if raw_id not in seen_ids:
                seen_ids.add(raw_id)
                bounded_ids.append(raw_id)
                if len(bounded_ids) >= MAX_BATCH_ANIME_IDS:
                    break

        if not bounded_ids:
            return {}

        summaries: dict[int, dict[str, Any]] = {}
        uncached_ids: list[int] = []
        for anime_id in bounded_ids:
            cache_key = build_cache_key("anime_summary", id=anime_id)
            cached = self.cache.get(cache_key)
            if cached is not None:
                summaries[anime_id] = cached
            else:
                uncached_ids.append(anime_id)

        if not uncached_ids:
            return summaries

        data = self.execute_query(
            _BATCH_ANIME_SUMMARIES_QUERY,
            {
                "perPage": len(uncached_ids),
                "idIn": uncached_ids,
            },
        )
        page_block = data.get("Page")
        if not isinstance(page_block, dict):
            raise AniListUpstreamError(
                "AniList response did not include a Page object.",
                code="UPSTREAM_INVALID_RESPONSE",
                status_code=502,
            )

        media_items = page_block.get("media")
        if not isinstance(media_items, list):
            return summaries

        uncached_set = set(uncached_ids)
        for node in media_items:
            if not isinstance(node, dict):
                continue

            raw_id = node.get("id")
            if isinstance(raw_id, bool) or not isinstance(raw_id, int) or raw_id < 1:
                continue
            if raw_id not in uncached_set:
                continue

            if node.get("isAdult") is not False:
                continue

            raw_type = node.get("type")
            if not isinstance(raw_type, str) or raw_type.strip().upper() != "ANIME":
                continue

            formatted = format_anime_summary(node)
            formatted_id = formatted.get("id")
            if (
                isinstance(formatted_id, bool)
                or not isinstance(formatted_id, int)
                or formatted_id != raw_id
            ):
                continue

            cache_key = build_cache_key("anime_summary", id=formatted_id)
            self.cache.set(cache_key, formatted, ttl_seconds=900)
            summaries[formatted_id] = formatted

        return summaries

    @staticmethod
    def _resolve_character_sort(
        sort_key: str | None,
        *,
        has_search: bool,
    ) -> list[str]:
        default_key = "relevance" if has_search else "popular-desc"
        normalized = (sort_key or default_key).strip().lower()
        mapped = CHARACTER_SORT_MAPPING.get(normalized)
        if mapped is None:
            valid = ", ".join(sorted(CHARACTER_SORT_MAPPING.keys()))
            raise AniListValidationError(
                f"Unsupported character sort option '{sort_key}'. Valid values: {valid}."
            )
        if not has_search and "SEARCH_MATCH" in mapped:
            return ["FAVOURITES_DESC"]
        return mapped

    def _fetch_character_page(
        self,
        cache_prefix: str,
        variables: dict[str, Any],
        ttl_seconds: int = 300,
    ) -> dict[str, Any]:
        cache_key = build_cache_key(cache_prefix, **variables)
        cached = self.cache.get(cache_key)
        if cached is not None:
            return {
                "items": cached["items"],
                "pageInfo": cached["pageInfo"],
                "cached": True,
            }

        data = self.execute_query(_PAGE_CHARACTER_QUERY, variables)
        page_block = data.get("Page")
        if not isinstance(page_block, dict):
            raise AniListUpstreamError(
                "AniList response did not include a Page object.",
                code="UPSTREAM_INVALID_RESPONSE",
                status_code=502,
            )

        formatted = {
            "items": format_character_list(page_block.get("characters")),
            "pageInfo": format_page_info(page_block.get("pageInfo")),
        }
        self.cache.set(cache_key, formatted, ttl_seconds=ttl_seconds)

        return {
            "items": formatted["items"],
            "pageInfo": formatted["pageInfo"],
            "cached": False,
        }

    def get_popular_characters(self, page: int = 1, per_page: int = 12) -> dict[str, Any]:
        """Fetch most-favorited anime characters from AniList."""
        page, per_page = self._validate_pagination(page, per_page)
        return self._fetch_character_page(
            "char_popular",
            {
                "page": page,
                "perPage": per_page,
                "sort": ["FAVOURITES_DESC"],
            },
            ttl_seconds=600,
        )

    def search_characters(
        self,
        query: str = "",
        sort: str | None = None,
        page: int = 1,
        per_page: int = 12,
    ) -> dict[str, Any]:
        """Search characters by name or browse sorted characters when query is empty."""
        page, per_page = self._validate_pagination(page, per_page)
        clean_query = query.strip() if isinstance(query, str) else ""
        if len(clean_query) > 80:
            raise AniListValidationError("Search query must be 80 characters or fewer.")

        has_search = bool(clean_query)
        sort_enums = self._resolve_character_sort(sort, has_search=has_search)
        variables: dict[str, Any] = {
            "page": page,
            "perPage": per_page,
            "sort": sort_enums,
        }
        if has_search:
            variables["search"] = clean_query

        ttl = 180 if has_search else 600
        return self._fetch_character_page("char_search", variables, ttl_seconds=ttl)

    def get_character_by_id(self, character_id: int) -> dict[str, Any]:
        """Fetch detailed metadata, appearances, and voice actors for a character ID."""
        if isinstance(character_id, bool) or not isinstance(character_id, int) or character_id < 1:
            raise AniListValidationError("Parameter 'character_id' must be a positive integer.")

        cache_key = build_cache_key("char_detail", id=character_id)
        cached = self.cache.get(cache_key)
        if cached is not None:
            return {"character": cached, "cached": True}

        try:
            data = self.execute_query(_CHARACTER_BY_ID_QUERY, {"id": character_id})
        except AniListNotFoundError as exc:
            raise AniListNotFoundError(
                f"Character with id {character_id} was not found."
            ) from exc

        character = data.get("Character")
        if not isinstance(character, dict):
            raise AniListNotFoundError(f"Character with id {character_id} was not found.")

        formatted = format_character_detail(character)
        self.cache.set(cache_key, formatted, ttl_seconds=900)
        return {"character": formatted, "cached": False}
