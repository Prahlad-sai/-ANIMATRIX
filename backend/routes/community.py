"""Community API blueprint for posts, reviews, comments, reactions, and profile activity."""

from __future__ import annotations

from typing import Any

from flask import Blueprint, Flask, current_app, jsonify, request, session

from ._security import (
    check_rate_limit,
    error_response,
    get_optional_viewer_id,
    parse_json_body,
    require_secret_key,
    validate_csrf,
)
from .auth import init_auth_services
from .identify import SlidingWindowRateLimiter

try:
    from backend.database import DatabaseManager
    from backend.services import (
        AniListClient,
        AuthError,
        AuthService,
        CommunityError,
        CommunityService,
        CommunityValidationError,
    )
except ImportError:  # Allows running directly via `python backend/app.py`
    from database import DatabaseManager
    from services import (
        AniListClient,
        AuthError,
        AuthService,
        CommunityError,
        CommunityService,
        CommunityValidationError,
    )

community_bp = Blueprint("community", __name__)


def init_community_services(app: Flask) -> None:
    """Initialize shared app-scoped CommunityService and community write rate limiter."""
    init_auth_services(app)
    db_manager: DatabaseManager = app.extensions["db_manager"]

    anilist_client = app.extensions.get("anilist_client")
    if not isinstance(anilist_client, AniListClient):
        anilist_client = AniListClient(
            timeout_seconds=app.config.get("REQUEST_TIMEOUT_SECONDS", 10),
        )
        app.extensions["anilist_client"] = anilist_client

    if not isinstance(app.extensions.get("community_service"), CommunityService):
        app.extensions["community_service"] = CommunityService(
            db_manager=db_manager,
            anilist_client=anilist_client,
        )

    if not isinstance(app.extensions.get("community_rate_limiter"), SlidingWindowRateLimiter):
        max_per_min = app.config.get("COMMUNITY_WRITE_RATE_LIMIT_PER_MINUTE", 30)
        app.extensions["community_rate_limiter"] = SlidingWindowRateLimiter(
            max_requests=max_per_min,
            window_seconds=60,
        )


def _get_community_service() -> CommunityService:
    init_community_services(current_app._get_current_object())
    return current_app.extensions["community_service"]


def _get_auth_service() -> AuthService:
    init_auth_services(current_app._get_current_object())
    return current_app.extensions["auth_service"]


def _get_write_rate_limiter() -> SlidingWindowRateLimiter:
    init_community_services(current_app._get_current_object())
    return current_app.extensions["community_rate_limiter"]


def _require_authenticated_write():
    """Enforce session config, authenticated user, CSRF token, and write rate limit."""
    config_error = require_secret_key()
    if config_error is not None:
        return None, config_error

    user_id = session.get("user_id")
    if not isinstance(user_id, int) or isinstance(user_id, bool):
        return None, error_response("UNAUTHENTICATED", "Authentication required.", 401)

    user = _get_auth_service().get_user_profile(user_id)
    if user is None:
        session.pop("user_id", None)
        return None, error_response("UNAUTHENTICATED", "Authentication required.", 401)

    csrf_error = validate_csrf()
    if csrf_error is not None:
        return None, csrf_error

    rate_limit_error = check_rate_limit(
        _get_write_rate_limiter(),
        message="Too many community write requests. Please wait and try again.",
    )
    if rate_limit_error is not None:
        return None, rate_limit_error

    return user_id, None


def _parse_int_query_arg(name: str, raw: str | None, default: int | None = None) -> int | None:
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw.strip())
    except ValueError as exc:
        raise CommunityValidationError(f"Query parameter '{name}' must be a valid integer.") from exc


def _parse_pagination_args(default_per_page: int = 12) -> tuple[int, int]:
    page = _parse_int_query_arg("page", request.args.get("page"), default=1) or 1
    raw_per_page = request.args.get("perPage")
    param_name = "perPage"
    if raw_per_page is None:
        raw_per_page = request.args.get("per_page")
        param_name = "per_page"
    per_page = _parse_int_query_arg(param_name, raw_per_page, default=default_per_page)
    if per_page is None:
        per_page = default_per_page
    return (page, per_page)


@community_bp.errorhandler(CommunityError)
def handle_community_error(error: CommunityError):
    """Map typed CommunityService errors to consistent JSON HTTP responses."""
    return error_response(error.code, str(error), error.status_code)


@community_bp.errorhandler(AuthError)
def handle_profile_auth_error(error: AuthError):
    """Map typed AuthService validation and not-found errors on profile routes."""
    return error_response(error.code, str(error), error.status_code)


# ----------------------------------------------------------------------
# Posts
# ----------------------------------------------------------------------


@community_bp.post("/api/community/posts")
def create_post():
    """Create a new community post (requires auth + CSRF)."""
    user_id, auth_error = _require_authenticated_write()
    if auth_error is not None:
        return auth_error

    payload, parse_error = parse_json_body()
    if parse_error is not None:
        return parse_error

    post = _get_community_service().create_post(
        user_id,
        title=payload.get("title"),
        body=payload.get("body"),
        category=payload["category"] if "category" in payload else "discussion",
        anilist_id=payload.get("anilistId"),
        spoiler=payload["spoiler"] if "spoiler" in payload else False,
    )
    return jsonify({"ok": True, "data": {"post": post}}), 201


@community_bp.get("/api/community/posts")
def list_posts():
    """List community posts with optional anime, category, author, sort, and pagination."""
    page, per_page = _parse_pagination_args(default_per_page=12)
    raw_anilist = request.args.get("anilistId")
    anilist_param = "anilistId"
    if raw_anilist is None:
        raw_anilist = request.args.get("animeId")
        anilist_param = "animeId"
    anilist_id = _parse_int_query_arg(anilist_param, raw_anilist, default=None)

    category = request.args.get("category")
    author = request.args.get("author") or request.args.get("username")
    sort = request.args.get("sort", "newest")

    result = _get_community_service().list_posts(
        anilist_id=anilist_id,
        category=category,
        author_username=author,
        sort=sort,
        page=page,
        per_page=per_page,
        viewer_user_id=get_optional_viewer_id(),
    )
    return jsonify(
        {
            "ok": True,
            "data": {"items": result["items"]},
            "meta": {"pagination": result["pagination"]},
        }
    )


@community_bp.get("/api/community/posts/<int:post_id>")
def get_post(post_id: int):
    """Retrieve a single community post by ID."""
    post = _get_community_service().get_post(
        post_id,
        viewer_user_id=get_optional_viewer_id(),
    )
    return jsonify({"ok": True, "data": {"post": post}})


@community_bp.patch("/api/community/posts/<int:post_id>")
def update_post(post_id: int):
    """Edit an existing community post owned by the authenticated user."""
    user_id, auth_error = _require_authenticated_write()
    if auth_error is not None:
        return auth_error

    payload, parse_error = parse_json_body()
    if parse_error is not None:
        return parse_error

    post = _get_community_service().update_post(post_id, user_id, updates=payload)
    return jsonify({"ok": True, "data": {"post": post}})


@community_bp.delete("/api/community/posts/<int:post_id>")
def delete_post(post_id: int):
    """Delete an existing community post owned by the authenticated user."""
    user_id, auth_error = _require_authenticated_write()
    if auth_error is not None:
        return auth_error

    _get_community_service().delete_post(post_id, user_id)
    return jsonify({"ok": True, "data": {"deleted": True, "postId": post_id}})


# ----------------------------------------------------------------------
# Reviews
# ----------------------------------------------------------------------


@community_bp.post("/api/community/reviews")
def create_review():
    """Create a 1-10 anime review (requires auth + CSRF + AniList ID)."""
    user_id, auth_error = _require_authenticated_write()
    if auth_error is not None:
        return auth_error

    payload, parse_error = parse_json_body()
    if parse_error is not None:
        return parse_error

    review = _get_community_service().create_review(
        user_id,
        anilist_id=payload.get("anilistId"),
        rating=payload.get("rating"),
        title=payload.get("title"),
        body=payload.get("body"),
        spoiler=payload["spoiler"] if "spoiler" in payload else False,
    )
    return jsonify({"ok": True, "data": {"review": review}}), 201


@community_bp.get("/api/community/reviews")
def list_reviews():
    """List anime reviews with optional anime, author, sort, and pagination."""
    page, per_page = _parse_pagination_args(default_per_page=12)
    raw_anilist = request.args.get("anilistId")
    anilist_param = "anilistId"
    if raw_anilist is None:
        raw_anilist = request.args.get("animeId")
        anilist_param = "animeId"
    anilist_id = _parse_int_query_arg(anilist_param, raw_anilist, default=None)

    author = request.args.get("author") or request.args.get("username")
    sort = request.args.get("sort", "newest")

    result = _get_community_service().list_reviews(
        anilist_id=anilist_id,
        author_username=author,
        sort=sort,
        page=page,
        per_page=per_page,
        viewer_user_id=get_optional_viewer_id(),
    )
    return jsonify(
        {
            "ok": True,
            "data": {"items": result["items"]},
            "meta": {"pagination": result["pagination"]},
        }
    )


@community_bp.patch("/api/community/reviews/<int:review_id>")
def update_review(review_id: int):
    """Edit an existing review owned by the authenticated user."""
    user_id, auth_error = _require_authenticated_write()
    if auth_error is not None:
        return auth_error

    payload, parse_error = parse_json_body()
    if parse_error is not None:
        return parse_error

    review = _get_community_service().update_review(review_id, user_id, updates=payload)
    return jsonify({"ok": True, "data": {"review": review}})


@community_bp.delete("/api/community/reviews/<int:review_id>")
def delete_review(review_id: int):
    """Delete an existing review owned by the authenticated user."""
    user_id, auth_error = _require_authenticated_write()
    if auth_error is not None:
        return auth_error

    _get_community_service().delete_review(review_id, user_id)
    return jsonify({"ok": True, "data": {"deleted": True, "reviewId": review_id}})


# ----------------------------------------------------------------------
# Comments & Replies
# ----------------------------------------------------------------------


@community_bp.get("/api/community/<target_type>/<int:target_id>/comments")
def list_comments(target_type: str, target_id: int):
    """List top-level comments and single-level replies for a post or review."""
    page, per_page = _parse_pagination_args(default_per_page=20)
    result = _get_community_service().list_comments(
        target_type,
        target_id,
        page=page,
        per_page=per_page,
        viewer_user_id=get_optional_viewer_id(),
    )
    return jsonify(
        {
            "ok": True,
            "data": {
                "items": result["items"],
                "totalComments": result["totalComments"],
            },
            "meta": {"pagination": result["pagination"]},
        }
    )


@community_bp.post("/api/community/comments")
def create_comment():
    """Create a comment or single-level reply on a post or review."""
    user_id, auth_error = _require_authenticated_write()
    if auth_error is not None:
        return auth_error

    payload, parse_error = parse_json_body()
    if parse_error is not None:
        return parse_error

    comment = _get_community_service().create_comment(
        user_id,
        target_type=payload.get("targetType"),
        target_id=payload.get("targetId"),
        body=payload.get("body"),
        parent_id=payload.get("parentId"),
    )
    return jsonify({"ok": True, "data": {"comment": comment}}), 201


@community_bp.patch("/api/community/comments/<int:comment_id>")
def update_comment(comment_id: int):
    """Edit an existing comment owned by the authenticated user."""
    user_id, auth_error = _require_authenticated_write()
    if auth_error is not None:
        return auth_error

    payload, parse_error = parse_json_body()
    if parse_error is not None:
        return parse_error

    allowed_fields = {"body"}
    unknown_fields = set(payload.keys()) - allowed_fields
    if unknown_fields or "body" not in payload:
        raise CommunityValidationError("Comment updates must provide only the 'body' field.")

    comment = _get_community_service().update_comment(
        comment_id,
        user_id,
        body=payload.get("body"),
    )
    return jsonify({"ok": True, "data": {"comment": comment}})


@community_bp.delete("/api/community/comments/<int:comment_id>")
def delete_comment(comment_id: int):
    """Delete an existing comment owned by the authenticated user."""
    user_id, auth_error = _require_authenticated_write()
    if auth_error is not None:
        return auth_error

    _get_community_service().delete_comment(comment_id, user_id)
    return jsonify({"ok": True, "data": {"deleted": True, "commentId": comment_id}})


# ----------------------------------------------------------------------
# Reactions & Public Profile Activity
# ----------------------------------------------------------------------


@community_bp.post("/api/community/reactions/toggle")
def toggle_reaction():
    """Toggle a user's reaction on a post, review, or comment."""
    user_id, auth_error = _require_authenticated_write()
    if auth_error is not None:
        return auth_error

    payload, parse_error = parse_json_body()
    if parse_error is not None:
        return parse_error

    result = _get_community_service().toggle_reaction(
        user_id,
        target_type=payload.get("targetType"),
        target_id=payload.get("targetId"),
        reaction_type=payload.get("reactionType"),
    )
    return jsonify({"ok": True, "data": result})


@community_bp.get("/api/profiles/<username>/activity")
def get_profile_activity(username: str):
    """Return safe public profile metadata, counts, and recent community activity."""
    limit = _parse_int_query_arg("limit", request.args.get("limit"), default=10) or 10
    result = _get_community_service().get_profile_activity(
        username,
        limit=limit,
        viewer_user_id=get_optional_viewer_id(),
    )
    return jsonify({"ok": True, "data": result})


@community_bp.patch("/api/profiles/me")
def update_my_profile():
    """Update the authenticated user's own displayName and/or bio (requires auth + CSRF)."""
    user_id, auth_error = _require_authenticated_write()
    if auth_error is not None:
        return auth_error

    payload, parse_error = parse_json_body()
    if parse_error is not None:
        return parse_error

    profile = _get_auth_service().update_user_profile(user_id, updates=payload)
    return jsonify({"ok": True, "data": {"profile": profile}})
