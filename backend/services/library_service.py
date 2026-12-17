"""Personal anime library service for ANIMATRIX."""

from __future__ import annotations

import sqlite3
from typing import Any

from backend.database.connection import DatabaseManager

from .anilist_client import (
    AniListClient,
    AniListError,
    AniListNotFoundError,
    AniListRateLimitError,
    AniListValidationError,
)

VALID_LIBRARY_STATUSES = (
    "watching",
    "completed",
    "plan_to_watch",
    "on_hold",
    "dropped",
)
VALID_LIBRARY_SORTS = ("updated", "score", "progress", "title")
ALLOWED_LIBRARY_WRITE_FIELDS = frozenset({"status", "score", "progress", "notes"})

MAX_LIBRARY_NOTES_LENGTH = 500
MAX_UNKNOWN_EPISODES_PROGRESS = 50000
DEFAULT_LIBRARY_PAGE = 1
DEFAULT_LIBRARY_LIMIT = 20
MAX_LIBRARY_LIMIT = 50

_SORT_ORDER_CLAUSES = {
    "updated": "updated_at DESC, id DESC",
    "score": "CASE WHEN score IS NULL THEN 1 ELSE 0 END ASC, score DESC, updated_at DESC, id DESC",
    "progress": "progress DESC, updated_at DESC, id DESC",
    "title": "LOWER(anime_title_snapshot) ASC, anime_title_snapshot ASC, id ASC",
}


class LibraryError(Exception):
    """Base error raised by the personal anime library service."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "LIBRARY_ERROR",
        status_code: int = 400,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code


class LibraryValidationError(LibraryError):
    """Raised when library query or payload inputs fail validation."""

    def __init__(self, message: str, *, code: str = "VALIDATION_ERROR") -> None:
        super().__init__(message, code=code, status_code=400)


class LibraryNotFoundError(LibraryError):
    """Raised when a target library entry, anime, or user does not exist."""

    def __init__(self, message: str, *, code: str = "NOT_FOUND") -> None:
        super().__init__(message, code=code, status_code=404)


class LibraryUpstreamError(LibraryError):
    """Raised when AniList metadata lookup fails or rate-limits."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "UPSTREAM_ERROR",
        status_code: int = 502,
    ) -> None:
        super().__init__(message, code=code, status_code=status_code)


def _require_positive_int(value: Any, field_name: str) -> int:
    """Validate positive integer identifiers while rejecting booleans and non-ASCII digits."""
    if isinstance(value, bool):
        raise LibraryValidationError(f"{field_name} must be a positive integer.")
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped or not stripped.isascii() or not stripped.isdigit():
            raise LibraryValidationError(f"{field_name} must be a positive integer.")
        try:
            value = int(stripped)
        except ValueError as exc:
            raise LibraryValidationError(f"{field_name} must be a positive integer.") from exc
    if not isinstance(value, int) or value <= 0:
        raise LibraryValidationError(f"{field_name} must be a positive integer.")
    return value


def _validate_status(value: Any) -> str:
    """Validate and normalize a library watch status."""
    if not isinstance(value, str):
        raise LibraryValidationError(
            f"status must be one of: {', '.join(VALID_LIBRARY_STATUSES)}."
        )
    cleaned = value.strip()
    if cleaned not in VALID_LIBRARY_STATUSES:
        raise LibraryValidationError(
            f"status must be one of: {', '.join(VALID_LIBRARY_STATUSES)}."
        )
    return cleaned


def _validate_score(value: Any) -> int | None:
    """Validate an optional 1..10 integer score."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise LibraryValidationError("score must be an integer between 1 and 10, or null.")
    if value < 1 or value > 10:
        raise LibraryValidationError("score must be between 1 and 10.")
    return value


def _validate_progress(value: Any, episodes_total: int | None) -> int:
    """Validate episode progress against known or unknown episode totals."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise LibraryValidationError("progress must be a non-negative integer.")
    if value < 0:
        raise LibraryValidationError("progress must be a non-negative integer.")
    if episodes_total is not None:
        if value > episodes_total:
            raise LibraryValidationError(
                f"progress cannot exceed total episodes ({episodes_total})."
            )
    elif value > MAX_UNKNOWN_EPISODES_PROGRESS:
        raise LibraryValidationError(
            f"progress cannot exceed {MAX_UNKNOWN_EPISODES_PROGRESS} episodes."
        )
    return value


def _validate_notes(value: Any) -> str | None:
    """Normalize optional library notes and store empty values as NULL."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise LibraryValidationError("notes must be a string or null.")
    normalized = value.replace("\r\n", "\n").replace("\r", "\n")
    for ch in normalized:
        code_point = ord(ch)
        if (code_point < 32 and ch != "\n") or code_point == 127:
            raise LibraryValidationError("notes contains invalid control characters.")
    cleaned = normalized.strip()
    if not cleaned:
        return None
    if len(cleaned) > MAX_LIBRARY_NOTES_LENGTH:
        raise LibraryValidationError(
            f"notes cannot exceed {MAX_LIBRARY_NOTES_LENGTH} characters."
        )
    return cleaned


def _validate_pagination(page: Any, limit: Any) -> tuple[int, int]:
    """Validate page and limit arguments."""
    clean_page = DEFAULT_LIBRARY_PAGE if page is None else _require_positive_int(page, "page")
    clean_limit = DEFAULT_LIBRARY_LIMIT if limit is None else _require_positive_int(limit, "limit")
    if clean_limit > MAX_LIBRARY_LIMIT:
        raise LibraryValidationError(f"limit cannot exceed {MAX_LIBRARY_LIMIT}.")
    return (clean_page, clean_limit)


def _build_pagination_meta(page: int, limit: int, total: int) -> dict[str, Any]:
    """Build standard pagination metadata matching community endpoints."""
    total_pages = (total + limit - 1) // limit if total > 0 else 1
    return {
        "page": page,
        "limit": limit,
        "total": total,
        "totalPages": total_pages,
        "hasNextPage": page < total_pages,
        "hasPreviousPage": page > 1,
    }


def _validate_payload_keys(payload: Any) -> dict[str, Any]:
    """Ensure the write payload is a JSON object with no unknown or spoofed fields."""
    if not isinstance(payload, dict):
        raise LibraryValidationError("Request payload must be a JSON object.")
    unknown_keys = sorted(set(payload.keys()) - ALLOWED_LIBRARY_WRITE_FIELDS)
    if unknown_keys:
        raise LibraryValidationError(
            f"Unsupported library field(s): {', '.join(unknown_keys)}.",
            code="UNSUPPORTED_FIELDS",
        )
    return payload


def _serialize_entry(row: sqlite3.Row) -> dict[str, Any]:
    """Serialize a library_entries database row to API JSON format."""
    return {
        "id": row["id"],
        "userId": row["user_id"],
        "anilistId": row["anilist_id"],
        "anime": {
            "id": row["anilist_id"],
            "title": row["anime_title_snapshot"],
            "posterUrl": row["anime_poster_snapshot"],
            "episodes": row["episodes_total_snapshot"],
        },
        "status": row["status"],
        "score": row["score"],
        "progress": row["progress"],
        "notes": row["notes"],
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
    }


class LibraryService:
    """Manages per-user anime library watchlists and summary statistics."""

    def __init__(self, db_manager: DatabaseManager, anilist_client: AniListClient) -> None:
        self.db = db_manager
        self.anilist = anilist_client

    def _resolve_anime_snapshot(self, anilist_id: Any) -> tuple[int, str, str, int | None]:
        """Resolve canonical anime metadata server-side via AniListClient."""
        clean_id = _require_positive_int(anilist_id, "anilistId")
        try:
            result = self.anilist.get_anime_by_id(clean_id)
        except AniListValidationError as exc:
            raise LibraryValidationError(str(exc)) from exc
        except AniListNotFoundError as exc:
            raise LibraryNotFoundError(
                f"AniList anime with ID {clean_id} was not found.",
                code="ANIME_NOT_FOUND",
            ) from exc
        except AniListRateLimitError as exc:
            raise LibraryUpstreamError(
                "AniList rate limit reached while verifying anime metadata. Please retry shortly.",
                code="ANILIST_RATE_LIMITED",
                status_code=503,
            ) from exc
        except AniListError as exc:
            raise LibraryUpstreamError(
                "Unable to verify anime metadata with AniList right now.",
                code="ANILIST_UNAVAILABLE",
                status_code=502,
            ) from exc

        anime = result.get("anime") if isinstance(result, dict) else None
        if not isinstance(anime, dict):
            raise LibraryUpstreamError("AniList returned an unexpected anime payload.")
        title = anime.get("title")
        if not isinstance(title, str) or not title.strip():
            raise LibraryUpstreamError("AniList anime metadata was missing a valid title.")
        poster_url = anime.get("posterUrl")
        clean_poster = poster_url.strip() if isinstance(poster_url, str) else ""

        raw_episodes = anime.get("episodes")
        episodes_total: int | None
        if isinstance(raw_episodes, int) and not isinstance(raw_episodes, bool) and raw_episodes > 0:
            episodes_total = raw_episodes
        else:
            episodes_total = None

        return (clean_id, title.strip(), clean_poster, episodes_total)

    @staticmethod
    def _ensure_user_exists(conn: sqlite3.Connection, user_id: int) -> None:
        row = conn.execute(
            "SELECT id FROM users WHERE id = ? LIMIT 1;",
            (user_id,),
        ).fetchone()
        if row is None:
            raise LibraryNotFoundError("User account not found.", code="USER_NOT_FOUND")

    @staticmethod
    def _compute_stats(conn: sqlite3.Connection, user_id: int) -> dict[str, Any]:
        """Compute full-library summary statistics for a user."""
        by_status = {status: 0 for status in VALID_LIBRARY_STATUSES}
        status_rows = conn.execute(
            """
            SELECT status, COUNT(*) AS entry_count
            FROM library_entries
            WHERE user_id = ?
            GROUP BY status;
            """,
            (user_id,),
        ).fetchall()
        for row in status_rows:
            if row["status"] in by_status:
                by_status[row["status"]] = int(row["entry_count"])

        totals_row = conn.execute(
            """
            SELECT
                COUNT(*) AS total_entries,
                COALESCE(SUM(progress), 0) AS total_episodes_watched,
                COUNT(score) AS rated_count,
                AVG(score) AS mean_score
            FROM library_entries
            WHERE user_id = ?;
            """,
            (user_id,),
        ).fetchone()

        rated_count = int(totals_row["rated_count"]) if totals_row else 0
        raw_mean = totals_row["mean_score"] if totals_row else None
        mean_score = round(float(raw_mean), 2) if rated_count > 0 and raw_mean is not None else None

        return {
            "totalEntries": int(totals_row["total_entries"]) if totals_row else 0,
            "byStatus": by_status,
            "totalEpisodesWatched": int(totals_row["total_episodes_watched"]) if totals_row else 0,
            "ratedCount": rated_count,
            "meanScore": mean_score,
        }

    def list_library(
        self,
        user_id: int,
        *,
        status: str | None = None,
        sort: str = "updated",
        page: int = DEFAULT_LIBRARY_PAGE,
        limit: int = DEFAULT_LIBRARY_LIMIT,
    ) -> dict[str, Any]:
        """List a user's personal anime library with optional status filter, sorting, and stats."""
        clean_user_id = _require_positive_int(user_id, "userId")
        clean_status = None
        if status is not None and status != "":
            clean_status = _validate_status(status)

        if not isinstance(sort, str) or sort.strip() not in VALID_LIBRARY_SORTS:
            raise LibraryValidationError(
                f"sort must be one of: {', '.join(VALID_LIBRARY_SORTS)}."
            )
        clean_sort = sort.strip()
        clean_page, clean_limit = _validate_pagination(page, limit)
        offset = (clean_page - 1) * clean_limit
        order_clause = _SORT_ORDER_CLAUSES[clean_sort]

        where_sql = "WHERE user_id = ?"
        params: list[Any] = [clean_user_id]
        if clean_status is not None:
            where_sql += " AND status = ?"
            params.append(clean_status)

        with self.db.connection() as conn:
            self._ensure_user_exists(conn, clean_user_id)
            count_row = conn.execute(
                f"SELECT COUNT(*) AS total FROM library_entries {where_sql};",
                params,
            ).fetchone()
            total = int(count_row["total"]) if count_row else 0

            rows = conn.execute(
                f"""
                SELECT *
                FROM library_entries
                {where_sql}
                ORDER BY {order_clause}
                LIMIT ? OFFSET ?;
                """,
                [*params, clean_limit, offset],
            ).fetchall()

            stats = self._compute_stats(conn, clean_user_id)

        return {
            "items": [_serialize_entry(row) for row in rows],
            "stats": stats,
            "pagination": _build_pagination_meta(clean_page, clean_limit, total),
        }

    def get_entry(self, user_id: int, anilist_id: Any) -> dict[str, Any]:
        """Retrieve a single library entry owned by the given user."""
        clean_user_id = _require_positive_int(user_id, "userId")
        clean_anilist_id = _require_positive_int(anilist_id, "anilistId")

        with self.db.connection() as conn:
            row = conn.execute(
                """
                SELECT *
                FROM library_entries
                WHERE user_id = ? AND anilist_id = ?
                LIMIT 1;
                """,
                (clean_user_id, clean_anilist_id),
            ).fetchone()

        if row is None:
            raise LibraryNotFoundError(
                f"Anime {clean_anilist_id} is not in your library.",
                code="LIBRARY_ENTRY_NOT_FOUND",
            )
        return _serialize_entry(row)

    def upsert_entry(
        self,
        user_id: int,
        anilist_id: Any,
        payload: dict[str, Any],
    ) -> tuple[dict[str, Any], bool]:
        """Create or replace a user's library entry using server-fetched anime metadata."""
        clean_user_id = _require_positive_int(user_id, "userId")
        target_anilist_id = _require_positive_int(anilist_id, "anilistId")
        data = _validate_payload_keys(payload)
        if "status" not in data:
            raise LibraryValidationError("status is required.")

        clean_status = _validate_status(data["status"])
        clean_score = _validate_score(data["score"]) if "score" in data else None
        raw_progress = data["progress"] if "progress" in data else 0
        clean_progress = _validate_progress(raw_progress, None)
        clean_notes = _validate_notes(data["notes"]) if "notes" in data else None

        clean_id, title_snapshot, poster_snapshot, episodes_total = self._resolve_anime_snapshot(
            target_anilist_id
        )
        clean_progress = _validate_progress(clean_progress, episodes_total)

        with self.db.transaction() as conn:
            self._ensure_user_exists(conn, clean_user_id)
            existing = conn.execute(
                """
                SELECT id
                FROM library_entries
                WHERE user_id = ? AND anilist_id = ?
                LIMIT 1;
                """,
                (clean_user_id, clean_id),
            ).fetchone()
            created = existing is None

            conn.execute(
                """
                INSERT INTO library_entries (
                    user_id,
                    anilist_id,
                    anime_title_snapshot,
                    anime_poster_snapshot,
                    episodes_total_snapshot,
                    status,
                    score,
                    progress,
                    notes
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id, anilist_id) DO UPDATE SET
                    anime_title_snapshot = excluded.anime_title_snapshot,
                    anime_poster_snapshot = excluded.anime_poster_snapshot,
                    episodes_total_snapshot = excluded.episodes_total_snapshot,
                    status = excluded.status,
                    score = excluded.score,
                    progress = excluded.progress,
                    notes = excluded.notes,
                    updated_at = CURRENT_TIMESTAMP;
                """,
                (
                    clean_user_id,
                    clean_id,
                    title_snapshot,
                    poster_snapshot,
                    episodes_total,
                    clean_status,
                    clean_score,
                    clean_progress,
                    clean_notes,
                ),
            )

            row = conn.execute(
                """
                SELECT *
                FROM library_entries
                WHERE user_id = ? AND anilist_id = ?
                LIMIT 1;
                """,
                (clean_user_id, clean_id),
            ).fetchone()

        return (_serialize_entry(row), created)

    def update_entry(
        self,
        user_id: int,
        anilist_id: Any,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        """Partially update an existing library entry while preserving omitted fields."""
        clean_user_id = _require_positive_int(user_id, "userId")
        clean_anilist_id = _require_positive_int(anilist_id, "anilistId")
        data = _validate_payload_keys(payload)
        if not data:
            raise LibraryValidationError(
                "At least one field (status, score, progress, notes) must be provided."
            )

        with self.db.transaction() as conn:
            existing = conn.execute(
                """
                SELECT *
                FROM library_entries
                WHERE user_id = ? AND anilist_id = ?
                LIMIT 1;
                """,
                (clean_user_id, clean_anilist_id),
            ).fetchone()
            if existing is None:
                raise LibraryNotFoundError(
                    f"Anime {clean_anilist_id} is not in your library.",
                    code="LIBRARY_ENTRY_NOT_FOUND",
                )

            episodes_total = existing["episodes_total_snapshot"]
            set_clauses: list[str] = []
            params: list[Any] = []

            if "status" in data:
                set_clauses.append("status = ?")
                params.append(_validate_status(data["status"]))
            if "score" in data:
                set_clauses.append("score = ?")
                params.append(_validate_score(data["score"]))
            if "progress" in data:
                set_clauses.append("progress = ?")
                params.append(_validate_progress(data["progress"], episodes_total))
            if "notes" in data:
                set_clauses.append("notes = ?")
                params.append(_validate_notes(data["notes"]))

            set_clauses.append("updated_at = CURRENT_TIMESTAMP")
            params.extend([clean_user_id, clean_anilist_id])

            conn.execute(
                f"""
                UPDATE library_entries
                SET {", ".join(set_clauses)}
                WHERE user_id = ? AND anilist_id = ?;
                """,
                params,
            )

            row = conn.execute(
                """
                SELECT *
                FROM library_entries
                WHERE user_id = ? AND anilist_id = ?
                LIMIT 1;
                """,
                (clean_user_id, clean_anilist_id),
            ).fetchone()

        return _serialize_entry(row)

    def delete_entry(self, user_id: int, anilist_id: Any) -> dict[str, Any]:
        """Remove a library entry owned by the given user."""
        clean_user_id = _require_positive_int(user_id, "userId")
        clean_anilist_id = _require_positive_int(anilist_id, "anilistId")

        with self.db.transaction() as conn:
            cursor = conn.execute(
                """
                DELETE FROM library_entries
                WHERE user_id = ? AND anilist_id = ?;
                """,
                (clean_user_id, clean_anilist_id),
            )

        if cursor.rowcount == 0:
            raise LibraryNotFoundError(
                f"Anime {clean_anilist_id} is not in your library.",
                code="LIBRARY_ENTRY_NOT_FOUND",
            )

        return {
            "deleted": True,
            "anilistId": clean_anilist_id,
        }
