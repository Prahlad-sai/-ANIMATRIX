"""Community service for posts, reviews, comments, reactions, and profile activity."""

from __future__ import annotations

import math
import sqlite3
from typing import Any

try:
    from backend.database import (
        DatabaseManager,
        get_integrity_error_types,
        is_unique_violation,
    )
    from backend.services.anilist_client import (
        AniListClient,
        AniListError,
        AniListNotFoundError,
        AniListRateLimitError,
        AniListValidationError,
    )
except ImportError:
    from database import (
        DatabaseManager,
        get_integrity_error_types,
        is_unique_violation,
    )
    from services.anilist_client import (
        AniListClient,
        AniListError,
        AniListNotFoundError,
        AniListRateLimitError,
        AniListValidationError,
    )

VALID_POST_CATEGORIES = (
    "discussion",
    "question",
    "recommendation",
    "theory",
    "news",
    "general",
)
VALID_COMMENT_TARGETS = ("post", "review")
VALID_REACTION_TARGETS = ("post", "review", "comment")
VALID_REACTION_TYPES = ("like", "helpful", "sakura")
VALID_SORT_OPTIONS = ("newest", "popular")

MAX_TITLE_LENGTH = 160
MAX_POST_BODY_LENGTH = 5000
MAX_REVIEW_BODY_LENGTH = 10000
MAX_COMMENT_BODY_LENGTH = 2000
MAX_PER_PAGE = 50
MIN_RATING = 1
MAX_RATING = 10


class CommunityError(Exception):
    """Base exception for community service errors."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "COMMUNITY_ERROR",
        status_code: int = 400,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code


class CommunityValidationError(CommunityError):
    """Raised when input fields or filters fail validation."""

    def __init__(self, message: str, *, code: str = "VALIDATION_ERROR") -> None:
        super().__init__(message, code=code, status_code=400)


class CommunityForbiddenError(CommunityError):
    """Raised when an authenticated user attempts to modify another user's content."""

    def __init__(self, message: str = "You do not have permission to modify this item.") -> None:
        super().__init__(message, code="FORBIDDEN", status_code=403)


class CommunityNotFoundError(CommunityError):
    """Raised when a post, review, comment, profile, or anime does not exist."""

    def __init__(self, message: str = "Requested resource was not found.", *, code: str = "NOT_FOUND") -> None:
        super().__init__(message, code=code, status_code=404)


class CommunityConflictError(CommunityError):
    """Raised on duplicate resources such as multiple reviews for the same anime."""

    def __init__(self, message: str, *, code: str = "CONFLICT") -> None:
        super().__init__(message, code=code, status_code=409)


class CommunityUpstreamError(CommunityError):
    """Raised when AniList metadata verification fails upstream."""

    def __init__(
        self,
        message: str = "Unable to verify anime metadata right now. Please try again.",
        *,
        code: str = "UPSTREAM_ERROR",
        status_code: int = 502,
    ) -> None:
        super().__init__(message, code=code, status_code=status_code)


def _require_positive_int(value: Any, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise CommunityValidationError(f"Field '{field_name}' must be a positive integer.")
    return value


def _clean_text(
    value: Any,
    field_name: str,
    *,
    min_length: int = 1,
    max_length: int,
    allow_newlines: bool = True,
) -> str:
    if not isinstance(value, str):
        raise CommunityValidationError(f"Field '{field_name}' must be a string.")
    normalized = value.replace("\r\n", "\n").replace("\r", "\n").strip()
    for ch in normalized:
        code_point = ord(ch)
        if allow_newlines and ch == "\n":
            continue
        if code_point < 32 or code_point == 127:
            raise CommunityValidationError(
                f"Field '{field_name}' contains invalid control characters."
            )
    if len(normalized) < min_length or len(normalized) > max_length:
        raise CommunityValidationError(
            f"Field '{field_name}' must be between {min_length} and {max_length} characters."
        )
    return normalized


def _validate_boolean(value: Any, field_name: str) -> bool:
    if not isinstance(value, bool):
        raise CommunityValidationError(f"Field '{field_name}' must be a boolean.")
    return value


def _validate_category(value: Any) -> str:
    if not isinstance(value, str):
        raise CommunityValidationError("Field 'category' must be a string.")
    normalized = value.strip().lower()
    if normalized not in VALID_POST_CATEGORIES:
        allowed = ", ".join(VALID_POST_CATEGORIES)
        raise CommunityValidationError(f"Invalid category '{value}'. Allowed values: {allowed}.")
    return normalized


def _validate_target_type(value: Any, allowed_targets: tuple[str, ...]) -> str:
    if not isinstance(value, str):
        raise CommunityValidationError("Field 'targetType' must be a string.")
    normalized = value.strip().lower()
    if normalized not in allowed_targets:
        allowed = ", ".join(allowed_targets)
        raise CommunityValidationError(f"Invalid target type '{value}'. Allowed values: {allowed}.")
    return normalized


def _validate_reaction_type(value: Any) -> str:
    if not isinstance(value, str):
        raise CommunityValidationError("Field 'reactionType' must be a string.")
    normalized = value.strip().lower()
    if normalized not in VALID_REACTION_TYPES:
        allowed = ", ".join(VALID_REACTION_TYPES)
        raise CommunityValidationError(
            f"Invalid reaction type '{value}'. Allowed values: {allowed}."
        )
    return normalized


def _validate_rating(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not (MIN_RATING <= value <= MAX_RATING):
        raise CommunityValidationError(
            f"Field 'rating' must be an integer between {MIN_RATING} and {MAX_RATING}."
        )
    return value


def _validate_pagination(page: Any, per_page: Any) -> tuple[int, int]:
    if isinstance(page, bool) or not isinstance(page, int) or page < 1:
        raise CommunityValidationError("Parameter 'page' must be at least 1.")
    if isinstance(per_page, bool) or not isinstance(per_page, int) or not (1 <= per_page <= MAX_PER_PAGE):
        raise CommunityValidationError(
            f"Parameter 'perPage' must be an integer between 1 and {MAX_PER_PAGE}."
        )
    return (page, per_page)


def _validate_sort(sort: Any) -> str:
    if sort is None:
        return "newest"
    if not isinstance(sort, str):
        raise CommunityValidationError("Parameter 'sort' must be 'newest' or 'popular'.")
    normalized = sort.strip().lower()
    if normalized not in VALID_SORT_OPTIONS:
        raise CommunityValidationError("Parameter 'sort' must be 'newest' or 'popular'.")
    return normalized


def _empty_reaction_counts() -> dict[str, int]:
    return {"like": 0, "helpful": 0, "sakura": 0, "total": 0}


def _format_author(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["author_id"],
        "username": row["author_username"],
        "displayName": row["author_display_name"],
    }


def _format_anime_snapshot(row: sqlite3.Row) -> dict[str, Any] | None:
    anilist_id = row["anilist_id"]
    if anilist_id is None:
        return None
    return {
        "id": anilist_id,
        "title": row["anime_title_snapshot"] or "Untitled Anime",
        "posterUrl": row["anime_poster_snapshot"] or "",
    }


def _build_pagination_meta(total: int, page: int, per_page: int) -> dict[str, Any]:
    total_pages = max(1, math.ceil(total / per_page)) if total > 0 else 1
    return {
        "total": total,
        "page": page,
        "perPage": per_page,
        "totalPages": total_pages,
        "hasNextPage": page < total_pages,
    }


class CommunityService:
    """Service layer managing posts, reviews, comments, reactions, and profile activity."""

    def __init__(
        self,
        db_manager: DatabaseManager,
        anilist_client: AniListClient,
    ) -> None:
        self.db = db_manager
        self.anilist = anilist_client

    def _resolve_anime_snapshot(self, anilist_id: Any) -> tuple[int, str, str]:
        clean_id = _require_positive_int(anilist_id, "anilistId")
        try:
            result = self.anilist.get_anime_by_id(clean_id)
        except AniListValidationError as exc:
            raise CommunityValidationError(str(exc)) from exc
        except AniListNotFoundError as exc:
            raise CommunityNotFoundError(
                f"AniList anime with ID {clean_id} was not found.",
                code="ANIME_NOT_FOUND",
            ) from exc
        except AniListRateLimitError as exc:
            raise CommunityUpstreamError(
                "AniList rate limit reached while verifying anime metadata. Please retry shortly.",
                code="ANILIST_RATE_LIMITED",
                status_code=503,
            ) from exc
        except AniListError as exc:
            raise CommunityUpstreamError(
                "Unable to verify anime metadata with AniList right now.",
                code="ANILIST_UNAVAILABLE",
                status_code=502,
            ) from exc

        anime = result.get("anime") if isinstance(result, dict) else None
        if not isinstance(anime, dict):
            raise CommunityUpstreamError("AniList returned an unexpected anime payload.")
        title = anime.get("title")
        if not isinstance(title, str) or not title.strip():
            raise CommunityUpstreamError("AniList anime metadata was missing a valid title.")
        poster_url = anime.get("posterUrl")
        clean_poster = poster_url.strip() if isinstance(poster_url, str) else ""
        return (clean_id, title.strip(), clean_poster)

    @staticmethod
    def _ensure_user_exists(conn: sqlite3.Connection, user_id: int) -> None:
        row = conn.execute(
            "SELECT id FROM users WHERE id = ? LIMIT 1;",
            (user_id,),
        ).fetchone()
        if row is None:
            raise CommunityNotFoundError("User account not found.", code="USER_NOT_FOUND")

    @staticmethod
    def _ensure_target_exists(conn: sqlite3.Connection, target_type: str, target_id: int) -> None:
        if target_type == "post":
            row = conn.execute("SELECT id FROM posts WHERE id = ? LIMIT 1;", (target_id,)).fetchone()
            code = "POST_NOT_FOUND"
            label = "Post"
        elif target_type == "review":
            row = conn.execute("SELECT id FROM reviews WHERE id = ? LIMIT 1;", (target_id,)).fetchone()
            code = "REVIEW_NOT_FOUND"
            label = "Review"
        elif target_type == "comment":
            row = conn.execute("SELECT id FROM comments WHERE id = ? LIMIT 1;", (target_id,)).fetchone()
            code = "COMMENT_NOT_FOUND"
            label = "Comment"
        else:
            raise CommunityValidationError(f"Unsupported target type '{target_type}'.")

        if row is None:
            raise CommunityNotFoundError(f"{label} was not found.", code=code)

    @staticmethod
    def _fetch_reaction_data(
        conn: sqlite3.Connection,
        target_type: str,
        target_ids: list[int],
        viewer_user_id: int | None,
    ) -> tuple[dict[int, dict[str, int]], dict[int, list[str]]]:
        counts_by_id: dict[int, dict[str, int]] = {
            item_id: _empty_reaction_counts() for item_id in target_ids
        }
        viewer_by_id: dict[int, list[str]] = {item_id: [] for item_id in target_ids}
        if not target_ids:
            return (counts_by_id, viewer_by_id)

        placeholders = ",".join("?" for _ in target_ids)
        count_rows = conn.execute(
            f"""
            SELECT target_id, reaction_type, COUNT(*) AS cnt
            FROM reactions
            WHERE target_type = ? AND target_id IN ({placeholders})
            GROUP BY target_id, reaction_type;
            """,
            [target_type, *target_ids],
        ).fetchall()

        for row in count_rows:
            tid = row["target_id"]
            rtype = row["reaction_type"]
            cnt = int(row["cnt"])
            if tid in counts_by_id and rtype in counts_by_id[tid]:
                counts_by_id[tid][rtype] = cnt
                counts_by_id[tid]["total"] += cnt

        if isinstance(viewer_user_id, int) and not isinstance(viewer_user_id, bool) and viewer_user_id > 0:
            viewer_rows = conn.execute(
                f"""
                SELECT target_id, reaction_type
                FROM reactions
                WHERE user_id = ? AND target_type = ? AND target_id IN ({placeholders});
                """,
                [viewer_user_id, target_type, *target_ids],
            ).fetchall()
            for row in viewer_rows:
                tid = row["target_id"]
                rtype = row["reaction_type"]
                if tid in viewer_by_id and rtype in VALID_REACTION_TYPES:
                    viewer_by_id[tid].append(rtype)

        return (counts_by_id, viewer_by_id)

    @staticmethod
    def _fetch_comment_counts(
        conn: sqlite3.Connection,
        target_type: str,
        target_ids: list[int],
    ) -> dict[int, int]:
        counts: dict[int, int] = {item_id: 0 for item_id in target_ids}
        if not target_ids:
            return counts
        placeholders = ",".join("?" for _ in target_ids)
        rows = conn.execute(
            f"""
            SELECT target_id, COUNT(*) AS cnt
            FROM comments
            WHERE target_type = ? AND target_id IN ({placeholders})
            GROUP BY target_id;
            """,
            [target_type, *target_ids],
        ).fetchall()
        for row in rows:
            counts[row["target_id"]] = int(row["cnt"])
        return counts

    def _hydrate_posts(
        self,
        conn: sqlite3.Connection,
        rows: list[sqlite3.Row],
        viewer_user_id: int | None,
    ) -> list[dict[str, Any]]:
        post_ids = [row["id"] for row in rows]
        reactions_map, viewer_map = self._fetch_reaction_data(conn, "post", post_ids, viewer_user_id)
        comment_counts = self._fetch_comment_counts(conn, "post", post_ids)

        results = []
        for row in rows:
            pid = row["id"]
            results.append(
                {
                    "id": pid,
                    "author": _format_author(row),
                    "anilistId": row["anilist_id"],
                    "anime": _format_anime_snapshot(row),
                    "category": row["category"],
                    "title": row["title"],
                    "body": row["body"],
                    "spoiler": bool(row["spoiler"]),
                    "commentCount": comment_counts.get(pid, 0),
                    "reactionCounts": reactions_map.get(pid, _empty_reaction_counts()),
                    "viewerReactions": viewer_map.get(pid, []),
                    "createdAt": row["created_at"],
                    "updatedAt": row["updated_at"],
                }
            )
        return results

    def _hydrate_reviews(
        self,
        conn: sqlite3.Connection,
        rows: list[sqlite3.Row],
        viewer_user_id: int | None,
    ) -> list[dict[str, Any]]:
        review_ids = [row["id"] for row in rows]
        reactions_map, viewer_map = self._fetch_reaction_data(conn, "review", review_ids, viewer_user_id)
        comment_counts = self._fetch_comment_counts(conn, "review", review_ids)

        results = []
        for row in rows:
            rid = row["id"]
            results.append(
                {
                    "id": rid,
                    "author": _format_author(row),
                    "anilistId": row["anilist_id"],
                    "anime": _format_anime_snapshot(row),
                    "rating": int(row["rating"]),
                    "title": row["title"],
                    "body": row["body"],
                    "spoiler": bool(row["spoiler"]),
                    "commentCount": comment_counts.get(rid, 0),
                    "reactionCounts": reactions_map.get(rid, _empty_reaction_counts()),
                    "viewerReactions": viewer_map.get(rid, []),
                    "createdAt": row["created_at"],
                    "updatedAt": row["updated_at"],
                }
            )
        return results

    def _hydrate_comments(
        self,
        conn: sqlite3.Connection,
        rows: list[sqlite3.Row],
        viewer_user_id: int | None,
    ) -> list[dict[str, Any]]:
        comment_ids = [row["id"] for row in rows]
        reactions_map, viewer_map = self._fetch_reaction_data(conn, "comment", comment_ids, viewer_user_id)

        results = []
        for row in rows:
            cid = row["id"]
            results.append(
                {
                    "id": cid,
                    "author": _format_author(row),
                    "targetType": row["target_type"],
                    "targetId": row["target_id"],
                    "parentId": row["parent_id"],
                    "body": row["body"],
                    "reactionCounts": reactions_map.get(cid, _empty_reaction_counts()),
                    "viewerReactions": viewer_map.get(cid, []),
                    "createdAt": row["created_at"],
                    "updatedAt": row["updated_at"],
                }
            )
        return results

    @staticmethod
    def _load_post_row(conn: sqlite3.Connection, post_id: int) -> sqlite3.Row | None:
        return conn.execute(
            """
            SELECT
                p.id,
                p.author_id,
                pr.username AS author_username,
                pr.display_name AS author_display_name,
                p.anilist_id,
                p.anime_title_snapshot,
                p.anime_poster_snapshot,
                p.category,
                p.title,
                p.body,
                p.spoiler,
                p.created_at,
                p.updated_at
            FROM posts p
            JOIN profiles pr ON pr.id = p.author_id
            WHERE p.id = ?
            LIMIT 1;
            """,
            (post_id,),
        ).fetchone()

    @staticmethod
    def _load_review_row(conn: sqlite3.Connection, review_id: int) -> sqlite3.Row | None:
        return conn.execute(
            """
            SELECT
                r.id,
                r.author_id,
                pr.username AS author_username,
                pr.display_name AS author_display_name,
                r.anilist_id,
                r.anime_title_snapshot,
                r.anime_poster_snapshot,
                r.rating,
                r.title,
                r.body,
                r.spoiler,
                r.created_at,
                r.updated_at
            FROM reviews r
            JOIN profiles pr ON pr.id = r.author_id
            WHERE r.id = ?
            LIMIT 1;
            """,
            (review_id,),
        ).fetchone()

    @staticmethod
    def _load_comment_row(conn: sqlite3.Connection, comment_id: int) -> sqlite3.Row | None:
        return conn.execute(
            """
            SELECT
                c.id,
                c.author_id,
                pr.username AS author_username,
                pr.display_name AS author_display_name,
                c.target_type,
                c.target_id,
                c.parent_id,
                c.body,
                c.created_at,
                c.updated_at
            FROM comments c
            JOIN profiles pr ON pr.id = c.author_id
            WHERE c.id = ?
            LIMIT 1;
            """,
            (comment_id,),
        ).fetchone()

    # ------------------------------------------------------------------
    # Posts
    # ------------------------------------------------------------------

    def create_post(
        self,
        author_id: int,
        *,
        title: Any,
        body: Any,
        category: Any = "discussion",
        anilist_id: Any = None,
        spoiler: Any = False,
    ) -> dict[str, Any]:
        """Create a community post with optional AniList snapshot verification."""
        clean_author_id = _require_positive_int(author_id, "authorId")
        clean_title = _clean_text(title, "title", max_length=MAX_TITLE_LENGTH, allow_newlines=False)
        clean_body = _clean_text(body, "body", max_length=MAX_POST_BODY_LENGTH, allow_newlines=True)
        clean_category = _validate_category(category)
        clean_spoiler = _validate_boolean(spoiler, "spoiler")

        resolved_anilist_id: int | None = None
        title_snapshot: str | None = None
        poster_snapshot: str | None = None
        if anilist_id is not None:
            resolved_anilist_id, title_snapshot, poster_snapshot = self._resolve_anime_snapshot(
                anilist_id
            )

        with self.db.transaction() as conn:
            self._ensure_user_exists(conn, clean_author_id)
            inserted = conn.execute(
                """
                INSERT INTO posts (
                    author_id,
                    anilist_id,
                    anime_title_snapshot,
                    anime_poster_snapshot,
                    category,
                    title,
                    body,
                    spoiler
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                RETURNING id;
                """,
                (
                    clean_author_id,
                    resolved_anilist_id,
                    title_snapshot,
                    poster_snapshot,
                    clean_category,
                    clean_title,
                    clean_body,
                    1 if clean_spoiler else 0,
                ),
            ).fetchone()
            if inserted is None:
                raise CommunityError("Created post could not be retrieved.", status_code=500)
            post_id = inserted["id"]
            row = self._load_post_row(conn, post_id)
            if row is None:
                raise CommunityError("Created post could not be retrieved.", status_code=500)
            return self._hydrate_posts(conn, [row], clean_author_id)[0]

    def get_post(self, post_id: int, *, viewer_user_id: int | None = None) -> dict[str, Any]:
        """Retrieve a single post by ID."""
        clean_id = _require_positive_int(post_id, "postId")
        with self.db.connection() as conn:
            row = self._load_post_row(conn, clean_id)
            if row is None:
                raise CommunityNotFoundError("Post was not found.", code="POST_NOT_FOUND")
            return self._hydrate_posts(conn, [row], viewer_user_id)[0]

    def list_posts(
        self,
        *,
        anilist_id: int | None = None,
        category: str | None = None,
        author_username: str | None = None,
        sort: str = "newest",
        page: int = 1,
        per_page: int = 12,
        viewer_user_id: int | None = None,
    ) -> dict[str, Any]:
        """List posts with filtering, popularity/recency sorting, and pagination."""
        page, per_page = _validate_pagination(page, per_page)
        clean_sort = _validate_sort(sort)

        where_clauses: list[str] = []
        params: list[Any] = []

        if anilist_id is not None:
            where_clauses.append("p.anilist_id = ?")
            params.append(_require_positive_int(anilist_id, "anilistId"))

        if category is not None and category != "":
            where_clauses.append("p.category = ?")
            params.append(_validate_category(category))

        if author_username is not None and author_username != "":
            clean_username = _clean_text(
                author_username,
                "author",
                min_length=1,
                max_length=24,
                allow_newlines=False,
            ).lower()
            where_clauses.append("pr.username = ?")
            params.append(clean_username)

        where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
        order_sql = (
            "(sub.reaction_cnt + sub.comment_cnt) DESC, sub.created_at DESC, sub.id DESC"
            if clean_sort == "popular"
            else "sub.created_at DESC, sub.id DESC"
        )
        offset = (page - 1) * per_page

        with self.db.connection() as conn:
            total = int(
                conn.execute(
                    f"""
                    SELECT COUNT(*)
                    FROM posts p
                    JOIN profiles pr ON pr.id = p.author_id
                    {where_sql};
                    """,
                    params,
                ).fetchone()[0]
            )
            rows = conn.execute(
                f"""
                SELECT sub.*
                FROM (
                    SELECT
                        p.id,
                        p.author_id,
                        pr.username AS author_username,
                        pr.display_name AS author_display_name,
                        p.anilist_id,
                        p.anime_title_snapshot,
                        p.anime_poster_snapshot,
                        p.category,
                        p.title,
                        p.body,
                        p.spoiler,
                        p.created_at,
                        p.updated_at,
                        (
                            SELECT COUNT(*)
                            FROM reactions r
                            WHERE r.target_type = 'post' AND r.target_id = p.id
                        ) AS reaction_cnt,
                        (
                            SELECT COUNT(*)
                            FROM comments c
                            WHERE c.target_type = 'post' AND c.target_id = p.id
                        ) AS comment_cnt
                    FROM posts p
                    JOIN profiles pr ON pr.id = p.author_id
                    {where_sql}
                ) AS sub
                ORDER BY {order_sql}
                LIMIT ? OFFSET ?;
                """,
                [*params, per_page, offset],
            ).fetchall()
            items = self._hydrate_posts(conn, rows, viewer_user_id)

        return {
            "items": items,
            "pagination": _build_pagination_meta(total, page, per_page),
        }

    def update_post(
        self,
        post_id: int,
        author_id: int,
        *,
        updates: dict[str, Any],
    ) -> dict[str, Any]:
        """Edit an existing post after verifying server-side ownership."""
        clean_id = _require_positive_int(post_id, "postId")
        clean_author_id = _require_positive_int(author_id, "authorId")
        if not isinstance(updates, dict) or not updates:
            raise CommunityValidationError("Provide at least one editable post field.")

        allowed_fields = {"title", "body", "category", "spoiler", "anilistId"}
        unknown_fields = set(updates.keys()) - allowed_fields
        if unknown_fields:
            raise CommunityValidationError(
                f"Unsupported update field(s): {', '.join(sorted(unknown_fields))}."
            )

        new_anilist: tuple[int | None, str | None, str | None] | None = None
        if "anilistId" in updates:
            if updates["anilistId"] is None:
                new_anilist = (None, None, None)
            else:
                new_anilist = self._resolve_anime_snapshot(updates["anilistId"])

        set_clauses: list[str] = []
        params: list[Any] = []

        if "title" in updates:
            set_clauses.append("title = ?")
            params.append(
                _clean_text(updates["title"], "title", max_length=MAX_TITLE_LENGTH, allow_newlines=False)
            )
        if "body" in updates:
            set_clauses.append("body = ?")
            params.append(
                _clean_text(updates["body"], "body", max_length=MAX_POST_BODY_LENGTH, allow_newlines=True)
            )
        if "category" in updates:
            set_clauses.append("category = ?")
            params.append(_validate_category(updates["category"]))
        if "spoiler" in updates:
            set_clauses.append("spoiler = ?")
            params.append(1 if _validate_boolean(updates["spoiler"], "spoiler") else 0)
        if new_anilist is not None:
            set_clauses.extend(
                [
                    "anilist_id = ?",
                    "anime_title_snapshot = ?",
                    "anime_poster_snapshot = ?",
                ]
            )
            params.extend(new_anilist)

        set_clauses.append("updated_at = CURRENT_TIMESTAMP")

        with self.db.transaction() as conn:
            existing = conn.execute(
                "SELECT id, author_id FROM posts WHERE id = ? LIMIT 1;",
                (clean_id,),
            ).fetchone()
            if existing is None:
                raise CommunityNotFoundError("Post was not found.", code="POST_NOT_FOUND")
            if existing["author_id"] != clean_author_id:
                raise CommunityForbiddenError("You can only edit your own posts.")

            conn.execute(
                f"UPDATE posts SET {', '.join(set_clauses)} WHERE id = ?;",
                [*params, clean_id],
            )
            row = self._load_post_row(conn, clean_id)
            if row is None:
                raise CommunityNotFoundError("Post was not found.", code="POST_NOT_FOUND")
            return self._hydrate_posts(conn, [row], clean_author_id)[0]

    def delete_post(self, post_id: int, author_id: int) -> None:
        """Delete a post and its polymorphic comments and reactions safely."""
        clean_id = _require_positive_int(post_id, "postId")
        clean_author_id = _require_positive_int(author_id, "authorId")

        with self.db.transaction() as conn:
            existing = conn.execute(
                "SELECT id, author_id FROM posts WHERE id = ? LIMIT 1;",
                (clean_id,),
            ).fetchone()
            if existing is None:
                raise CommunityNotFoundError("Post was not found.", code="POST_NOT_FOUND")
            if existing["author_id"] != clean_author_id:
                raise CommunityForbiddenError("You can only delete your own posts.")

            conn.execute(
                """
                DELETE FROM reactions
                WHERE target_type = 'comment'
                  AND target_id IN (
                      SELECT id FROM comments WHERE target_type = 'post' AND target_id = ?
                  );
                """,
                (clean_id,),
            )
            conn.execute(
                "DELETE FROM comments WHERE target_type = 'post' AND target_id = ?;",
                (clean_id,),
            )
            conn.execute(
                "DELETE FROM reactions WHERE target_type = 'post' AND target_id = ?;",
                (clean_id,),
            )
            conn.execute("DELETE FROM posts WHERE id = ?;", (clean_id,))

    # ------------------------------------------------------------------
    # Reviews
    # ------------------------------------------------------------------

    def create_review(
        self,
        author_id: int,
        *,
        anilist_id: Any,
        rating: Any,
        title: Any,
        body: Any,
        spoiler: Any = False,
    ) -> dict[str, Any]:
        """Create a 1-10 anime review anchored to a verified AniList anime snapshot."""
        clean_author_id = _require_positive_int(author_id, "authorId")
        clean_rating = _validate_rating(rating)
        clean_title = _clean_text(title, "title", max_length=MAX_TITLE_LENGTH, allow_newlines=False)
        clean_body = _clean_text(body, "body", max_length=MAX_REVIEW_BODY_LENGTH, allow_newlines=True)
        clean_spoiler = _validate_boolean(spoiler, "spoiler")
        resolved_anilist_id, title_snapshot, poster_snapshot = self._resolve_anime_snapshot(anilist_id)

        with self.db.transaction() as conn:
            self._ensure_user_exists(conn, clean_author_id)
            duplicate = conn.execute(
                "SELECT id FROM reviews WHERE author_id = ? AND anilist_id = ? LIMIT 1;",
                (clean_author_id, resolved_anilist_id),
            ).fetchone()
            if duplicate is not None:
                raise CommunityConflictError(
                    "You have already reviewed this anime.",
                    code="REVIEW_ALREADY_EXISTS",
                )

            try:
                inserted = conn.execute(
                    """
                    INSERT INTO reviews (
                        author_id,
                        anilist_id,
                        anime_title_snapshot,
                        anime_poster_snapshot,
                        rating,
                        title,
                        body,
                        spoiler
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    RETURNING id;
                    """,
                    (
                        clean_author_id,
                        resolved_anilist_id,
                        title_snapshot,
                        poster_snapshot,
                        clean_rating,
                        clean_title,
                        clean_body,
                        1 if clean_spoiler else 0,
                    ),
                ).fetchone()
            except get_integrity_error_types() as exc:
                if not is_unique_violation(exc):
                    raise
                raise CommunityConflictError(
                    "You have already reviewed this anime.",
                    code="REVIEW_ALREADY_EXISTS",
                ) from exc

            if inserted is None:
                raise CommunityError("Created review could not be retrieved.", status_code=500)
            review_id = inserted["id"]
            row = self._load_review_row(conn, review_id)
            if row is None:
                raise CommunityError("Created review could not be retrieved.", status_code=500)
            return self._hydrate_reviews(conn, [row], clean_author_id)[0]

    def list_reviews(
        self,
        *,
        anilist_id: int | None = None,
        author_username: str | None = None,
        sort: str = "newest",
        page: int = 1,
        per_page: int = 12,
        viewer_user_id: int | None = None,
    ) -> dict[str, Any]:
        """List anime reviews with optional anime/author filtering and pagination."""
        page, per_page = _validate_pagination(page, per_page)
        clean_sort = _validate_sort(sort)

        where_clauses: list[str] = []
        params: list[Any] = []

        if anilist_id is not None:
            where_clauses.append("r.anilist_id = ?")
            params.append(_require_positive_int(anilist_id, "anilistId"))

        if author_username is not None and author_username != "":
            clean_username = _clean_text(
                author_username,
                "author",
                min_length=1,
                max_length=24,
                allow_newlines=False,
            ).lower()
            where_clauses.append("pr.username = ?")
            params.append(clean_username)

        where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
        order_sql = (
            "(sub.reaction_cnt + sub.comment_cnt) DESC, sub.created_at DESC, sub.id DESC"
            if clean_sort == "popular"
            else "sub.created_at DESC, sub.id DESC"
        )
        offset = (page - 1) * per_page

        with self.db.connection() as conn:
            total = int(
                conn.execute(
                    f"""
                    SELECT COUNT(*)
                    FROM reviews r
                    JOIN profiles pr ON pr.id = r.author_id
                    {where_sql};
                    """,
                    params,
                ).fetchone()[0]
            )
            rows = conn.execute(
                f"""
                SELECT sub.*
                FROM (
                    SELECT
                        r.id,
                        r.author_id,
                        pr.username AS author_username,
                        pr.display_name AS author_display_name,
                        r.anilist_id,
                        r.anime_title_snapshot,
                        r.anime_poster_snapshot,
                        r.rating,
                        r.title,
                        r.body,
                        r.spoiler,
                        r.created_at,
                        r.updated_at,
                        (
                            SELECT COUNT(*)
                            FROM reactions rx
                            WHERE rx.target_type = 'review' AND rx.target_id = r.id
                        ) AS reaction_cnt,
                        (
                            SELECT COUNT(*)
                            FROM comments c
                            WHERE c.target_type = 'review' AND c.target_id = r.id
                        ) AS comment_cnt
                    FROM reviews r
                    JOIN profiles pr ON pr.id = r.author_id
                    {where_sql}
                ) AS sub
                ORDER BY {order_sql}
                LIMIT ? OFFSET ?;
                """,
                [*params, per_page, offset],
            ).fetchall()
            items = self._hydrate_reviews(conn, rows, viewer_user_id)

        return {
            "items": items,
            "pagination": _build_pagination_meta(total, page, per_page),
        }

    def update_review(
        self,
        review_id: int,
        author_id: int,
        *,
        updates: dict[str, Any],
    ) -> dict[str, Any]:
        """Edit an existing review after verifying server-side ownership."""
        clean_id = _require_positive_int(review_id, "reviewId")
        clean_author_id = _require_positive_int(author_id, "authorId")
        if not isinstance(updates, dict) or not updates:
            raise CommunityValidationError("Provide at least one editable review field.")

        allowed_fields = {"rating", "title", "body", "spoiler"}
        unknown_fields = set(updates.keys()) - allowed_fields
        if unknown_fields:
            raise CommunityValidationError(
                f"Unsupported review update field(s): {', '.join(sorted(unknown_fields))}."
            )

        set_clauses: list[str] = []
        params: list[Any] = []

        if "rating" in updates:
            set_clauses.append("rating = ?")
            params.append(_validate_rating(updates["rating"]))
        if "title" in updates:
            set_clauses.append("title = ?")
            params.append(
                _clean_text(updates["title"], "title", max_length=MAX_TITLE_LENGTH, allow_newlines=False)
            )
        if "body" in updates:
            set_clauses.append("body = ?")
            params.append(
                _clean_text(updates["body"], "body", max_length=MAX_REVIEW_BODY_LENGTH, allow_newlines=True)
            )
        if "spoiler" in updates:
            set_clauses.append("spoiler = ?")
            params.append(1 if _validate_boolean(updates["spoiler"], "spoiler") else 0)

        set_clauses.append("updated_at = CURRENT_TIMESTAMP")

        with self.db.transaction() as conn:
            existing = conn.execute(
                "SELECT id, author_id FROM reviews WHERE id = ? LIMIT 1;",
                (clean_id,),
            ).fetchone()
            if existing is None:
                raise CommunityNotFoundError("Review was not found.", code="REVIEW_NOT_FOUND")
            if existing["author_id"] != clean_author_id:
                raise CommunityForbiddenError("You can only edit your own reviews.")

            conn.execute(
                f"UPDATE reviews SET {', '.join(set_clauses)} WHERE id = ?;",
                [*params, clean_id],
            )
            row = self._load_review_row(conn, clean_id)
            if row is None:
                raise CommunityNotFoundError("Review was not found.", code="REVIEW_NOT_FOUND")
            return self._hydrate_reviews(conn, [row], clean_author_id)[0]

    def delete_review(self, review_id: int, author_id: int) -> None:
        """Delete a review and its polymorphic comments and reactions safely."""
        clean_id = _require_positive_int(review_id, "reviewId")
        clean_author_id = _require_positive_int(author_id, "authorId")

        with self.db.transaction() as conn:
            existing = conn.execute(
                "SELECT id, author_id FROM reviews WHERE id = ? LIMIT 1;",
                (clean_id,),
            ).fetchone()
            if existing is None:
                raise CommunityNotFoundError("Review was not found.", code="REVIEW_NOT_FOUND")
            if existing["author_id"] != clean_author_id:
                raise CommunityForbiddenError("You can only delete your own reviews.")

            conn.execute(
                """
                DELETE FROM reactions
                WHERE target_type = 'comment'
                  AND target_id IN (
                      SELECT id FROM comments WHERE target_type = 'review' AND target_id = ?
                  );
                """,
                (clean_id,),
            )
            conn.execute(
                "DELETE FROM comments WHERE target_type = 'review' AND target_id = ?;",
                (clean_id,),
            )
            conn.execute(
                "DELETE FROM reactions WHERE target_type = 'review' AND target_id = ?;",
                (clean_id,),
            )
            conn.execute("DELETE FROM reviews WHERE id = ?;", (clean_id,))

    # ------------------------------------------------------------------
    # Comments & Replies (max 1 reply level)
    # ------------------------------------------------------------------

    def list_comments(
        self,
        target_type: str,
        target_id: int,
        *,
        page: int = 1,
        per_page: int = 20,
        viewer_user_id: int | None = None,
    ) -> dict[str, Any]:
        """List top-level comments with nested 1-level replies for a post or review."""
        clean_target_type = _validate_target_type(target_type, VALID_COMMENT_TARGETS)
        clean_target_id = _require_positive_int(target_id, "targetId")
        page, per_page = _validate_pagination(page, per_page)
        offset = (page - 1) * per_page

        with self.db.connection() as conn:
            self._ensure_target_exists(conn, clean_target_type, clean_target_id)

            total_top_level = int(
                conn.execute(
                    """
                    SELECT COUNT(*)
                    FROM comments
                    WHERE target_type = ? AND target_id = ? AND parent_id IS NULL;
                    """,
                    (clean_target_type, clean_target_id),
                ).fetchone()[0]
            )
            total_all = int(
                conn.execute(
                    """
                    SELECT COUNT(*)
                    FROM comments
                    WHERE target_type = ? AND target_id = ?;
                    """,
                    (clean_target_type, clean_target_id),
                ).fetchone()[0]
            )

            top_rows = conn.execute(
                """
                SELECT
                    c.id,
                    c.author_id,
                    pr.username AS author_username,
                    pr.display_name AS author_display_name,
                    c.target_type,
                    c.target_id,
                    c.parent_id,
                    c.body,
                    c.created_at,
                    c.updated_at
                FROM comments c
                JOIN profiles pr ON pr.id = c.author_id
                WHERE c.target_type = ? AND c.target_id = ? AND c.parent_id IS NULL
                ORDER BY c.created_at ASC, c.id ASC
                LIMIT ? OFFSET ?;
                """,
                (clean_target_type, clean_target_id, per_page, offset),
            ).fetchall()

            top_ids = [row["id"] for row in top_rows]
            reply_rows: list[sqlite3.Row] = []
            if top_ids:
                placeholders = ",".join("?" for _ in top_ids)
                reply_rows = conn.execute(
                    f"""
                    SELECT
                        c.id,
                        c.author_id,
                        pr.username AS author_username,
                        pr.display_name AS author_display_name,
                        c.target_type,
                        c.target_id,
                        c.parent_id,
                        c.body,
                        c.created_at,
                        c.updated_at
                    FROM comments c
                    JOIN profiles pr ON pr.id = c.author_id
                    WHERE c.parent_id IN ({placeholders})
                    ORDER BY c.created_at ASC, c.id ASC;
                    """,
                    top_ids,
                ).fetchall()

            hydrated_all = self._hydrate_comments(conn, [*top_rows, *reply_rows], viewer_user_id)
            by_id = {item["id"]: item for item in hydrated_all}
            replies_map: dict[int, list[dict[str, Any]]] = {cid: [] for cid in top_ids}
            for item in hydrated_all:
                pid = item["parentId"]
                if pid is not None and pid in replies_map:
                    replies_map[pid].append(item)

            threaded: list[dict[str, Any]] = []
            for row in top_rows:
                comment_obj = dict(by_id[row["id"]])
                comment_obj["replies"] = replies_map.get(row["id"], [])
                threaded.append(comment_obj)

        return {
            "items": threaded,
            "totalComments": total_all,
            "pagination": _build_pagination_meta(total_top_level, page, per_page),
        }

    def create_comment(
        self,
        author_id: int,
        *,
        target_type: Any,
        target_id: Any,
        body: Any,
        parent_id: Any = None,
    ) -> dict[str, Any]:
        """Create a comment or single-level reply after validating target and parent rules."""
        clean_author_id = _require_positive_int(author_id, "authorId")
        clean_target_type = _validate_target_type(target_type, VALID_COMMENT_TARGETS)
        clean_target_id = _require_positive_int(target_id, "targetId")
        clean_body = _clean_text(body, "body", max_length=MAX_COMMENT_BODY_LENGTH, allow_newlines=True)

        clean_parent_id: int | None = None
        if parent_id is not None:
            clean_parent_id = _require_positive_int(parent_id, "parentId")

        with self.db.transaction() as conn:
            self._ensure_user_exists(conn, clean_author_id)
            self._ensure_target_exists(conn, clean_target_type, clean_target_id)

            if clean_parent_id is not None:
                parent_row = conn.execute(
                    """
                    SELECT id, target_type, target_id, parent_id
                    FROM comments
                    WHERE id = ?
                    LIMIT 1;
                    """,
                    (clean_parent_id,),
                ).fetchone()
                if parent_row is None:
                    raise CommunityNotFoundError(
                        "Parent comment was not found.",
                        code="PARENT_COMMENT_NOT_FOUND",
                    )
                if (
                    parent_row["target_type"] != clean_target_type
                    or parent_row["target_id"] != clean_target_id
                ):
                    raise CommunityValidationError(
                        "Reply target must match the parent comment's post or review.",
                        code="COMMENT_TARGET_MISMATCH",
                    )
                if parent_row["parent_id"] is not None:
                    raise CommunityValidationError(
                        "Replies to replies are not supported.",
                        code="MAX_REPLY_DEPTH_EXCEEDED",
                    )

            inserted = conn.execute(
                """
                INSERT INTO comments (author_id, target_type, target_id, parent_id, body)
                VALUES (?, ?, ?, ?, ?)
                RETURNING id;
                """,
                (clean_author_id, clean_target_type, clean_target_id, clean_parent_id, clean_body),
            ).fetchone()
            if inserted is None:
                raise CommunityError("Created comment could not be retrieved.", status_code=500)
            comment_id = inserted["id"]
            row = self._load_comment_row(conn, comment_id)
            if row is None:
                raise CommunityError("Created comment could not be retrieved.", status_code=500)
            return self._hydrate_comments(conn, [row], clean_author_id)[0]

    def update_comment(
        self,
        comment_id: int,
        author_id: int,
        *,
        body: Any,
    ) -> dict[str, Any]:
        """Edit an existing comment after verifying server-side ownership."""
        clean_id = _require_positive_int(comment_id, "commentId")
        clean_author_id = _require_positive_int(author_id, "authorId")
        clean_body = _clean_text(body, "body", max_length=MAX_COMMENT_BODY_LENGTH, allow_newlines=True)

        with self.db.transaction() as conn:
            existing = conn.execute(
                "SELECT id, author_id FROM comments WHERE id = ? LIMIT 1;",
                (clean_id,),
            ).fetchone()
            if existing is None:
                raise CommunityNotFoundError("Comment was not found.", code="COMMENT_NOT_FOUND")
            if existing["author_id"] != clean_author_id:
                raise CommunityForbiddenError("You can only edit your own comments.")

            conn.execute(
                "UPDATE comments SET body = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?;",
                (clean_body, clean_id),
            )
            row = self._load_comment_row(conn, clean_id)
            if row is None:
                raise CommunityNotFoundError("Comment was not found.", code="COMMENT_NOT_FOUND")
            return self._hydrate_comments(conn, [row], clean_author_id)[0]

    def delete_comment(self, comment_id: int, author_id: int) -> None:
        """Delete a comment (plus any child replies and comment reactions) after ownership check."""
        clean_id = _require_positive_int(comment_id, "commentId")
        clean_author_id = _require_positive_int(author_id, "authorId")

        with self.db.transaction() as conn:
            existing = conn.execute(
                "SELECT id, author_id FROM comments WHERE id = ? LIMIT 1;",
                (clean_id,),
            ).fetchone()
            if existing is None:
                raise CommunityNotFoundError("Comment was not found.", code="COMMENT_NOT_FOUND")
            if existing["author_id"] != clean_author_id:
                raise CommunityForbiddenError("You can only delete your own comments.")

            conn.execute(
                """
                DELETE FROM reactions
                WHERE target_type = 'comment'
                  AND (
                      target_id = ?
                      OR target_id IN (SELECT id FROM comments WHERE parent_id = ?)
                  );
                """,
                (clean_id, clean_id),
            )
            conn.execute("DELETE FROM comments WHERE id = ?;", (clean_id,))

    # ------------------------------------------------------------------
    # Reactions
    # ------------------------------------------------------------------

    def toggle_reaction(
        self,
        user_id: int,
        *,
        target_type: Any,
        target_id: Any,
        reaction_type: Any,
    ) -> dict[str, Any]:
        """Toggle a reaction on a post, review, or comment atomically and return live counts."""
        clean_user_id = _require_positive_int(user_id, "userId")
        clean_target_type = _validate_target_type(target_type, VALID_REACTION_TARGETS)
        clean_target_id = _require_positive_int(target_id, "targetId")
        clean_reaction_type = _validate_reaction_type(reaction_type)

        with self.db.transaction() as conn:
            self._ensure_user_exists(conn, clean_user_id)
            self._ensure_target_exists(conn, clean_target_type, clean_target_id)

            existing = conn.execute(
                """
                SELECT id
                FROM reactions
                WHERE user_id = ? AND target_type = ? AND target_id = ? AND reaction_type = ?
                LIMIT 1;
                """,
                (clean_user_id, clean_target_type, clean_target_id, clean_reaction_type),
            ).fetchone()

            if existing is not None:
                conn.execute("DELETE FROM reactions WHERE id = ?;", (existing["id"],))
                active = False
            else:
                conn.execute(
                    """
                    INSERT INTO reactions (user_id, target_type, target_id, reaction_type)
                    VALUES (?, ?, ?, ?);
                    """,
                    (clean_user_id, clean_target_type, clean_target_id, clean_reaction_type),
                )
                active = True

            counts_map, viewer_map = self._fetch_reaction_data(
                conn,
                clean_target_type,
                [clean_target_id],
                clean_user_id,
            )

        return {
            "targetType": clean_target_type,
            "targetId": clean_target_id,
            "reactionType": clean_reaction_type,
            "active": active,
            "reactionCounts": counts_map.get(clean_target_id, _empty_reaction_counts()),
            "viewerReactions": viewer_map.get(clean_target_id, []),
        }

    # ------------------------------------------------------------------
    # Public Profile Activity
    # ------------------------------------------------------------------

    def get_profile_activity(
        self,
        username: str,
        *,
        limit: int = 10,
        viewer_user_id: int | None = None,
    ) -> dict[str, Any]:
        """Return safe public profile metadata, contribution stats, and recent community activity."""
        clean_username = _clean_text(
            username,
            "username",
            min_length=1,
            max_length=24,
            allow_newlines=False,
        ).lower()
        if isinstance(limit, bool) or not isinstance(limit, int) or not (1 <= limit <= 25):
            raise CommunityValidationError("Parameter 'limit' must be an integer between 1 and 25.")

        with self.db.connection() as conn:
            profile_row = conn.execute(
                """
                SELECT id, username, display_name, bio, created_at
                FROM profiles
                WHERE username = ?
                LIMIT 1;
                """,
                (clean_username,),
            ).fetchone()
            if profile_row is None:
                raise CommunityNotFoundError("Profile was not found.", code="PROFILE_NOT_FOUND")

            user_id = profile_row["id"]

            posts_count = int(
                conn.execute("SELECT COUNT(*) FROM posts WHERE author_id = ?;", (user_id,)).fetchone()[0]
            )
            reviews_count = int(
                conn.execute("SELECT COUNT(*) FROM reviews WHERE author_id = ?;", (user_id,)).fetchone()[0]
            )
            comments_count = int(
                conn.execute("SELECT COUNT(*) FROM comments WHERE author_id = ?;", (user_id,)).fetchone()[0]
            )
            reactions_given_count = int(
                conn.execute("SELECT COUNT(*) FROM reactions WHERE user_id = ?;", (user_id,)).fetchone()[0]
            )

            post_rows = conn.execute(
                """
                SELECT
                    p.id,
                    p.author_id,
                    pr.username AS author_username,
                    pr.display_name AS author_display_name,
                    p.anilist_id,
                    p.anime_title_snapshot,
                    p.anime_poster_snapshot,
                    p.category,
                    p.title,
                    p.body,
                    p.spoiler,
                    p.created_at,
                    p.updated_at
                FROM posts p
                JOIN profiles pr ON pr.id = p.author_id
                WHERE p.author_id = ?
                ORDER BY p.created_at DESC, p.id DESC
                LIMIT ?;
                """,
                (user_id, limit),
            ).fetchall()

            review_rows = conn.execute(
                """
                SELECT
                    r.id,
                    r.author_id,
                    pr.username AS author_username,
                    pr.display_name AS author_display_name,
                    r.anilist_id,
                    r.anime_title_snapshot,
                    r.anime_poster_snapshot,
                    r.rating,
                    r.title,
                    r.body,
                    r.spoiler,
                    r.created_at,
                    r.updated_at
                FROM reviews r
                JOIN profiles pr ON pr.id = r.author_id
                WHERE r.author_id = ?
                ORDER BY r.created_at DESC, r.id DESC
                LIMIT ?;
                """,
                (user_id, limit),
            ).fetchall()

            comment_rows = conn.execute(
                """
                SELECT
                    c.id,
                    c.author_id,
                    pr.username AS author_username,
                    pr.display_name AS author_display_name,
                    c.target_type,
                    c.target_id,
                    c.parent_id,
                    c.body,
                    c.created_at,
                    c.updated_at
                FROM comments c
                JOIN profiles pr ON pr.id = c.author_id
                WHERE c.author_id = ?
                ORDER BY c.created_at DESC, c.id DESC
                LIMIT ?;
                """,
                (user_id, limit),
            ).fetchall()

            posts = self._hydrate_posts(conn, post_rows, viewer_user_id)
            reviews = self._hydrate_reviews(conn, review_rows, viewer_user_id)
            comments = self._hydrate_comments(conn, comment_rows, viewer_user_id)

        return {
            "profile": {
                "id": profile_row["id"],
                "username": profile_row["username"],
                "displayName": profile_row["display_name"],
                "bio": profile_row["bio"],
                "joinedAt": profile_row["created_at"],
            },
            "stats": {
                "postsCount": posts_count,
                "reviewsCount": reviews_count,
                "commentsCount": comments_count,
                "reactionsGivenCount": reactions_given_count,
            },
            "recentPosts": posts,
            "recentReviews": reviews,
            "recentComments": comments,
        }
