"""Deterministic, zero-cost hybrid anime recommendation service for ANIMATRIX."""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
from typing import Any

try:
    from backend.database import DatabaseManager
    from backend.services.anilist_client import (
        MAX_BATCH_ANIME_IDS,
        AniListClient,
        AniListError,
        AniListRateLimitError,
    )
    from backend.services.cache import TTLCache, build_cache_key
except ImportError:  # Allows running directly via `python backend/app.py`
    from database import DatabaseManager
    from services.anilist_client import (
        MAX_BATCH_ANIME_IDS,
        AniListClient,
        AniListError,
        AniListRateLimitError,
    )
    from services.cache import TTLCache, build_cache_key

DEFAULT_PAGE = 1
DEFAULT_PER_PAGE = 12
MAX_PER_PAGE = 24
CANDIDATE_POOL_PER_PAGE = 25
RECOMMENDATION_CACHE_TTL_SECONDS = 120
MAX_TOP_GENRES_TO_FETCH = 2
MAX_TOP_GENRES_IN_SUMMARY = 3
POPULARITY_LOG_CAP = math.log1p(300000)

STATUS_BASE_WEIGHTS: dict[str, float] = {
    "completed": 2.5,
    "watching": 2.0,
    "on_hold": 0.8,
    "plan_to_watch": 0.6,
    "dropped": -1.5,
}
REVIEWED_ONLY_BASE_WEIGHT = 1.0

WEIGHT_GENRE_MATCH = 0.65
WEIGHT_QUALITY = 0.25
WEIGHT_POPULARITY = 0.10


class RecommendationError(Exception):
    """Base exception raised by the personalized recommendation service."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "RECOMMENDATION_ERROR",
        status_code: int = 400,
        retry_after: int | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code
        self.retry_after = retry_after


class RecommendationValidationError(RecommendationError):
    """Raised when recommendation request parameters fail validation."""

    def __init__(self, message: str, *, code: str = "VALIDATION_ERROR") -> None:
        super().__init__(message, code=code, status_code=400)


class RecommendationUpstreamError(RecommendationError):
    """Raised when upstream AniList candidate retrieval fails completely."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "UPSTREAM_UNAVAILABLE",
        status_code: int = 502,
        retry_after: int | None = None,
    ) -> None:
        super().__init__(
            message,
            code=code,
            status_code=status_code,
            retry_after=retry_after,
        )


def _validate_pagination(page: Any, per_page: Any) -> tuple[int, int]:
    if isinstance(page, bool) or not isinstance(page, int) or page < 1:
        raise RecommendationValidationError("Query parameter 'page' must be at least 1.")
    if (
        isinstance(per_page, bool)
        or not isinstance(per_page, int)
        or per_page < 1
        or per_page > MAX_PER_PAGE
    ):
        raise RecommendationValidationError(
            f"Query parameter 'perPage' must be between 1 and {MAX_PER_PAGE}."
        )
    return (page, per_page)


def _compute_seed_weight(
    status: str | None,
    lib_score: int | None,
    review_rating: int | None,
) -> float:
    """Compute a deterministic preference weight from library status and optional ratings."""
    if lib_score is not None and review_rating is not None:
        eff_rating: float | None = (lib_score + review_rating) / 2.0
    elif lib_score is not None:
        eff_rating = float(lib_score)
    elif review_rating is not None:
        eff_rating = float(review_rating)
    else:
        eff_rating = None

    status_base = (
        STATUS_BASE_WEIGHTS[status]
        if isinstance(status, str) and status in STATUS_BASE_WEIGHTS
        else REVIEWED_ONLY_BASE_WEIGHT
    )

    if eff_rating is None:
        return status_base

    # Normalize 1..10 rating into [-1.0, +1.0], centered around 5.5.
    r_val = (eff_rating - 5.5) / 4.5

    if status == "dropped":
        if eff_rating >= 7.0:
            return 0.5 + 1.0 * r_val
        if eff_rating <= 5.0:
            return -1.5 + 1.5 * r_val
        return 0.0

    if eff_rating >= 6.0:
        return status_base + 2.0 * r_val
    return 2.5 * r_val


def _normalize_quality(average_score: Any) -> float:
    """Normalize AniList averageScore (0-100) into [0.0, 1.0] with a neutral 0.55 prior."""
    if isinstance(average_score, int) and not isinstance(average_score, bool) and average_score > 0:
        return max(0.0, min(1.0, float(average_score) / 100.0))
    return 0.55


def _normalize_popularity_prior(popularity: Any) -> float:
    """Normalize AniList popularity using log1p scaling capped at 300k into [0.0, 1.0]."""
    if isinstance(popularity, int) and not isinstance(popularity, bool) and popularity > 0:
        return min(1.0, math.log1p(popularity) / POPULARITY_LOG_CAP)
    return 0.0


def _build_reasons(
    candidate: dict[str, Any],
    *,
    matched_genres: list[str],
    is_personalized: bool,
    source_tags: set[str],
) -> list[str]:
    """Generate short, strictly truthful recommendation reasons from verified metadata."""
    reasons: list[str] = []
    if is_personalized and matched_genres:
        if len(matched_genres) == 1:
            reasons.append(f"Matches {matched_genres[0]}")
        else:
            reasons.append(f"Matches {matched_genres[0]} & {matched_genres[1]}")
    elif "trending" in source_tags:
        reasons.append("Trending on AniList")
    else:
        reasons.append("Popular on AniList")

    avg_score = candidate.get("averageScore")
    if isinstance(avg_score, int) and not isinstance(avg_score, bool) and avg_score >= 75:
        reasons.append(f"Rated {avg_score / 10.0:.1f} on AniList")
    return reasons


def _serialize_recommendation_item(
    candidate: dict[str, Any],
    *,
    reasons: list[str],
) -> dict[str, Any]:
    """Expose only public AniList anime metadata and recommendation reasons."""
    raw_genres = candidate.get("genres")
    genres = [g for g in raw_genres if isinstance(g, str) and g] if isinstance(raw_genres, list) else []

    season_year = candidate.get("seasonYear")
    if season_year is None:
        season_year = candidate.get("year")

    return {
        "id": candidate.get("id"),
        "title": candidate.get("title") or "Untitled Anime",
        "format": candidate.get("format") or "Anime",
        "episodes": candidate.get("episodes"),
        "seasonYear": season_year,
        "genres": genres,
        "averageScore": candidate.get("averageScore"),
        "popularity": candidate.get("popularity") or 0,
        "posterUrl": candidate.get("posterUrl") or "",
        "siteUrl": candidate.get("siteUrl") or "",
        "coverColor": candidate.get("coverColor") or "",
        "reasons": list(reasons),
    }


def _build_pagination_meta(page: int, per_page: int, total: int) -> dict[str, Any]:
    total_pages = max(1, math.ceil(total / per_page)) if total > 0 else 1
    return {
        "page": page,
        "perPage": per_page,
        "total": total,
        "totalPages": total_pages,
        "hasNext": page < total_pages,
        "hasPrev": page > 1 and total > 0,
    }


class RecommendationService:
    """Computes deterministic, user-isolated hybrid anime recommendations."""

    def __init__(
        self,
        db_manager: DatabaseManager,
        anilist_client: AniListClient,
        cache: TTLCache | None = None,
    ) -> None:
        self.db = db_manager
        self.anilist = anilist_client
        self.cache = cache or TTLCache(
            default_ttl_seconds=RECOMMENDATION_CACHE_TTL_SECONDS,
            max_entries=256,
        )

    @staticmethod
    def _load_user_signals(
        conn: sqlite3.Connection,
        user_id: int,
    ) -> tuple[list[tuple[int, str, int | None]], list[tuple[int, int]]]:
        """Fetch sorted library and review preference signals for a single user."""
        lib_rows = conn.execute(
            """
            SELECT anilist_id, status, score
            FROM library_entries
            WHERE user_id = ?
            ORDER BY anilist_id ASC;
            """,
            (user_id,),
        ).fetchall()
        review_rows = conn.execute(
            """
            SELECT anilist_id, rating
            FROM reviews
            WHERE author_id = ?
            ORDER BY anilist_id ASC;
            """,
            (user_id,),
        ).fetchall()

        library_signals = [
            (int(row["anilist_id"]), str(row["status"]), int(row["score"]) if row["score"] is not None else None)
            for row in lib_rows
        ]
        review_signals = [
            (int(row["anilist_id"]), int(row["rating"]))
            for row in review_rows
        ]
        return (library_signals, review_signals)

    @staticmethod
    def _compute_signal_digest(
        library_signals: list[tuple[int, str, int | None]],
        review_signals: list[tuple[int, int]],
    ) -> str:
        payload = {
            "library": [[aid, status, score] for aid, status, score in library_signals],
            "reviews": [[aid, rating] for aid, rating in review_signals],
        }
        serialized = json.dumps(payload, separators=(",", ":"), sort_keys=True)
        return hashlib.sha256(serialized.encode("utf-8")).hexdigest()

    @staticmethod
    def _merge_seed_weights(
        library_signals: list[tuple[int, str, int | None]],
        review_signals: list[tuple[int, int]],
    ) -> tuple[dict[int, float], set[int]]:
        """Merge library and review entries per anime ID and compute exclusion + weight maps."""
        merged: dict[int, dict[str, Any]] = {}
        for anime_id, status, score in library_signals:
            merged[anime_id] = {
                "status": status,
                "score": score,
                "rating": None,
            }

        for anime_id, rating in review_signals:
            existing = merged.get(anime_id)
            if existing is None:
                merged[anime_id] = {
                    "status": None,
                    "score": None,
                    "rating": rating,
                }
            else:
                existing["rating"] = rating

        weights: dict[int, float] = {}
        for anime_id, entry in merged.items():
            weights[anime_id] = _compute_seed_weight(
                entry["status"],
                entry["score"],
                entry["rating"],
            )

        return (weights, set(merged.keys()))

    def _build_genre_profile(
        self,
        seed_weights: dict[int, float],
    ) -> tuple[dict[str, float], list[str], int]:
        """Hydrate up to 25 top seeds via batch AniList helper and compute normalized genre affinities."""
        if not seed_weights:
            return ({}, [], 0)

        ordered_seed_ids = [
            anime_id
            for anime_id, _weight in sorted(
                seed_weights.items(),
                key=lambda item: (-abs(item[1]), -item[1], item[0]),
            )[:MAX_BATCH_ANIME_IDS]
        ]

        try:
            summaries = self.anilist.get_anime_summaries_by_ids(ordered_seed_ids)
        except AniListError:
            # Degrade gracefully to cold-start candidate pools without per-ID fallback calls.
            return ({}, [], 0)

        raw_genre_scores: dict[str, float] = {}
        hydrated_count = 0
        for anime_id in ordered_seed_ids:
            summary = summaries.get(anime_id)
            if not isinstance(summary, dict):
                continue
            genres = summary.get("genres")
            if not isinstance(genres, list):
                continue
            hydrated_count += 1
            weight = seed_weights[anime_id]
            seen_genres: set[str] = set()
            for raw_genre in genres:
                if not isinstance(raw_genre, str):
                    continue
                genre = raw_genre.strip()
                if not genre or genre in seen_genres:
                    continue
                seen_genres.add(genre)
                raw_genre_scores[genre] = raw_genre_scores.get(genre, 0.0) + weight

        max_pos = max((score for score in raw_genre_scores.values() if score > 0.0), default=0.0)
        if max_pos <= 0.0:
            return ({}, [], hydrated_count)

        normalized_genres = {
            genre: max(-0.5, min(1.0, score / max_pos))
            for genre, score in raw_genre_scores.items()
        }
        top_positive_genres = [
            genre
            for genre, score in sorted(
                normalized_genres.items(),
                key=lambda item: (-item[1], item[0]),
            )
            if score > 0.0
        ]
        return (normalized_genres, top_positive_genres, hydrated_count)

    def _gather_candidates(
        self,
        top_positive_genres: list[str],
    ) -> dict[int, tuple[dict[str, Any], set[str]]]:
        """Collect deduplicated candidate summaries from shared AniList pools."""
        pools: list[tuple[str, Any]] = [
            ("popular", lambda: self.anilist.get_popular(page=1, per_page=CANDIDATE_POOL_PER_PAGE)),
            ("trending", lambda: self.anilist.get_trending(page=1, per_page=CANDIDATE_POOL_PER_PAGE)),
        ]
        for genre in top_positive_genres[:MAX_TOP_GENRES_TO_FETCH]:
            pools.append(
                (
                    f"genre:{genre}",
                    lambda g=genre: self.anilist.search_anime(
                        query="",
                        genre=g,
                        sort="rating-desc",
                        page=1,
                        per_page=CANDIDATE_POOL_PER_PAGE,
                    ),
                )
            )

        candidates: dict[int, tuple[dict[str, Any], set[str]]] = {}
        success_count = 0
        last_error: AniListError | None = None

        for source_tag, fetcher in pools:
            try:
                result = fetcher()
            except AniListError as exc:
                last_error = exc
                continue

            success_count += 1
            items = result.get("items") if isinstance(result, dict) else None
            if not isinstance(items, list):
                continue

            for raw_item in items:
                if not isinstance(raw_item, dict):
                    continue
                anime_id = raw_item.get("id")
                if isinstance(anime_id, bool) or not isinstance(anime_id, int) or anime_id < 1:
                    continue

                if anime_id in candidates:
                    candidates[anime_id][1].add(source_tag)
                else:
                    # Copy shallowly so cached AniList dicts are never mutated.
                    candidates[anime_id] = (dict(raw_item), {source_tag})

        if success_count == 0 and last_error is not None:
            if isinstance(last_error, AniListRateLimitError):
                raise RecommendationUpstreamError(
                    last_error.message,
                    code="RATE_LIMITED",
                    status_code=429,
                    retry_after=last_error.retry_after,
                ) from last_error
            raise RecommendationUpstreamError(
                last_error.message,
                code=last_error.code,
                status_code=last_error.status_code,
            ) from last_error

        return candidates

    def _score_and_rank(
        self,
        candidates: dict[int, tuple[dict[str, Any], set[str]]],
        *,
        excluded_ids: set[int],
        normalized_genres: dict[str, float],
        is_personalized: bool,
    ) -> list[dict[str, Any]]:
        scored_rows: list[tuple[tuple[float, int, int, int], dict[str, Any]]] = []

        for anime_id, (candidate, source_tags) in candidates.items():
            if anime_id in excluded_ids:
                continue

            raw_genres = candidate.get("genres")
            genres = (
                [g.strip() for g in raw_genres if isinstance(g, str) and g.strip()]
                if isinstance(raw_genres, list)
                else []
            )

            matched_genres: list[str] = []
            if is_personalized and normalized_genres:
                scored_candidate_genres = [
                    (g, normalized_genres.get(g, 0.0)) for g in genres
                ]
                denom = max(1, len(scored_candidate_genres))
                genre_match = max(
                    -0.5,
                    min(1.0, sum(score for _, score in scored_candidate_genres) / denom),
                )
                matched_genres = [
                    g
                    for g, score in sorted(
                        scored_candidate_genres,
                        key=lambda item: (-item[1], item[0]),
                    )
                    if score > 0.0
                ][:2]
            else:
                genre_match = 0.0

            quality = _normalize_quality(candidate.get("averageScore"))
            popularity_prior = _normalize_popularity_prior(candidate.get("popularity"))

            if is_personalized:
                total_score = (
                    WEIGHT_GENRE_MATCH * genre_match
                    + WEIGHT_QUALITY * quality
                    + WEIGHT_POPULARITY * popularity_prior
                )
            else:
                total_score = (
                    0.70 * quality
                    + 0.30 * popularity_prior
                    + (0.05 if "trending" in source_tags else 0.0)
                )

            avg_score_int = (
                candidate.get("averageScore")
                if isinstance(candidate.get("averageScore"), int)
                and not isinstance(candidate.get("averageScore"), bool)
                else 0
            )
            pop_int = (
                candidate.get("popularity")
                if isinstance(candidate.get("popularity"), int)
                and not isinstance(candidate.get("popularity"), bool)
                else 0
            )

            sort_key = (-round(total_score, 6), -avg_score_int, -pop_int, anime_id)
            reasons = _build_reasons(
                candidate,
                matched_genres=matched_genres,
                is_personalized=is_personalized,
                source_tags=source_tags,
            )
            serialized = _serialize_recommendation_item(candidate, reasons=reasons)
            scored_rows.append((sort_key, serialized))

        scored_rows.sort(key=lambda pair: pair[0])
        return [item for _, item in scored_rows]

    def get_recommendations(
        self,
        *,
        user_id: int | None = None,
        page: int = DEFAULT_PAGE,
        per_page: int = DEFAULT_PER_PAGE,
    ) -> dict[str, Any]:
        """Return personalized or cold-start recommendations with deterministic pagination."""
        clean_page, clean_per_page = _validate_pagination(page, per_page)

        clean_user_id: int | None = None
        if user_id is not None:
            if isinstance(user_id, bool) or not isinstance(user_id, int) or user_id < 1:
                raise RecommendationValidationError("userId must be a positive integer.")
            clean_user_id = user_id

        library_signals: list[tuple[int, str, int | None]] = []
        review_signals: list[tuple[int, int]] = []
        signal_digest: str | None = None

        if clean_user_id is not None:
            with self.db.connection() as conn:
                user_row = conn.execute(
                    "SELECT id FROM users WHERE id = ? LIMIT 1;",
                    (clean_user_id,),
                ).fetchone()
                if user_row is None:
                    clean_user_id = None
                else:
                    library_signals, review_signals = self._load_user_signals(conn, clean_user_id)
                    signal_digest = self._compute_signal_digest(library_signals, review_signals)

        if clean_user_id is not None and signal_digest is not None:
            cache_key = build_cache_key("rec_ranked", user_id=clean_user_id, digest=signal_digest)
        else:
            cache_key = build_cache_key("rec_ranked", scope="guest")

        cached_entry = self.cache.get(cache_key)
        if isinstance(cached_entry, dict):
            all_items = cached_entry["items"]
            total = len(all_items)
            offset = (clean_page - 1) * clean_per_page
            page_items = [dict(item) for item in all_items[offset : offset + clean_per_page]]
            return {
                "items": page_items,
                "profileSummary": dict(cached_entry["profileSummary"]),
                "mode": cached_entry["mode"],
                "isPersonalized": cached_entry["isPersonalized"],
                "excludedCount": cached_entry["excludedCount"],
                "pagination": _build_pagination_meta(clean_page, clean_per_page, total),
                "cached": True,
            }

        if clean_user_id is None:
            mode = "guest_fallback"
            is_personalized = False
            excluded_ids: set[int] = set()
            normalized_genres: dict[str, float] = {}
            top_positive_genres: list[str] = []
            seed_count = 0
        else:
            seed_weights, excluded_ids = self._merge_seed_weights(library_signals, review_signals)
            seed_count = len(seed_weights)
            normalized_genres, top_positive_genres, _hydrated = self._build_genre_profile(seed_weights)
            if top_positive_genres:
                mode = "personalized"
                is_personalized = True
            else:
                mode = "cold_start"
                is_personalized = False

        candidates = self._gather_candidates(top_positive_genres if is_personalized else [])
        ranked_items = self._score_and_rank(
            candidates,
            excluded_ids=excluded_ids,
            normalized_genres=normalized_genres,
            is_personalized=is_personalized,
        )

        profile_summary = {
            "hasSignals": seed_count > 0,
            "seedCount": seed_count,
            "topGenres": top_positive_genres[:MAX_TOP_GENRES_IN_SUMMARY],
        }

        cache_payload = {
            "items": ranked_items,
            "profileSummary": profile_summary,
            "mode": mode,
            "isPersonalized": is_personalized,
            "excludedCount": len(excluded_ids),
        }
        self.cache.set(cache_key, cache_payload, ttl_seconds=RECOMMENDATION_CACHE_TTL_SECONDS)

        total = len(ranked_items)
        offset = (clean_page - 1) * clean_per_page
        page_items = [dict(item) for item in ranked_items[offset : offset + clean_per_page]]
        return {
            "items": page_items,
            "profileSummary": dict(profile_summary),
            "mode": mode,
            "isPersonalized": is_personalized,
            "excludedCount": len(excluded_ids),
            "pagination": _build_pagination_meta(clean_page, clean_per_page, total),
            "cached": False,
        }
