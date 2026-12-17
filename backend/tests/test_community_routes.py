"""Flask API route tests for Phase 5 Step 3 community endpoints and authorization."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.app import create_app  # noqa: E402
from backend.config import Config  # noqa: E402
from backend.services import AniListNotFoundError  # noqa: E402


def _make_test_config(db_path: Path, *, write_rate_limit: int = 50) -> type[Config]:
    class CommunityTestConfig(Config):
        TESTING = True
        DATABASE_URL = None
        DATABASE_PATH = str(db_path)
        SECRET_KEY = "community-test-secret-key-0123456789abcdef"
        SESSION_COOKIE_SECURE = False
        AUTH_RATE_LIMIT_PER_MINUTE = 50
        COMMUNITY_WRITE_RATE_LIMIT_PER_MINUTE = write_rate_limit

    return CommunityTestConfig


def _mock_anilist_client() -> MagicMock:
    client = MagicMock()

    def _get_anime(anime_id: int):
        if anime_id == 154587:
            return {
                "anime": {
                    "id": 154587,
                    "title": "Frieren: Beyond Journey's End",
                    "posterUrl": "https://cdn.anilist.co/frieren.jpg",
                },
                "cached": False,
            }
        if anime_id == 21:
            return {
                "anime": {
                    "id": 21,
                    "title": "ONE PIECE",
                    "posterUrl": "https://cdn.anilist.co/onepiece.jpg",
                },
                "cached": False,
            }
        raise AniListNotFoundError(f"Anime {anime_id} not found.")

    client.get_anime_by_id.side_effect = _get_anime
    return client


class CommunityRoutesTests(unittest.TestCase):
    """End-to-end Flask test_client coverage for /api/community/* and /api/profiles/*/activity."""

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "community_routes.db"
        self.app = create_app(_make_test_config(self.db_path))
        self.mock_anilist = _mock_anilist_client()
        # Swap app AniListClient with deterministic mock so zero live calls occur.
        self.app.extensions["anilist_client"] = self.mock_anilist
        self.app.extensions["community_service"].anilist = self.mock_anilist

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def _register_and_login_client(self, *, email: str, username: str, display_name: str):
        client = self.app.test_client()
        csrf_resp = client.get("/api/auth/csrf")
        self.assertEqual(csrf_resp.status_code, 200)
        csrf = csrf_resp.get_json()["data"]["csrfToken"]

        reg = client.post(
            "/api/auth/register",
            headers={"X-CSRF-Token": csrf},
            json={
                "email": email,
                "password": "StrongPassword123!",
                "username": username,
                "displayName": display_name,
            },
        )
        self.assertEqual(reg.status_code, 201)
        data = reg.get_json()["data"]
        return client, data["user"], data["csrfToken"]

    def test_unauthenticated_writes_and_csrf_guards(self):
        anon = self.app.test_client()

        # Unauthenticated writes must be rejected with 401
        for method, path, body in (
            ("POST", "/api/community/posts", {"title": "Hi", "body": "World"}),
            ("PATCH", "/api/community/posts/1", {"title": "Edit"}),
            ("DELETE", "/api/community/posts/1", None),
            ("POST", "/api/community/reviews", {"anilistId": 154587, "rating": 9, "title": "A", "body": "B"}),
            ("POST", "/api/community/comments", {"targetType": "post", "targetId": 1, "body": "Hi"}),
            ("POST", "/api/community/reactions/toggle", {"targetType": "post", "targetId": 1, "reactionType": "like"}),
        ):
            resp = anon.open(path, method=method, json=body)
            self.assertEqual(resp.status_code, 401, msg=f"{method} {path}")
            self.assertEqual(resp.get_json()["error"]["code"], "UNAUTHENTICATED")

        # Authenticated client without CSRF or with bad CSRF must be rejected with 403
        client, _, csrf = self._register_and_login_client(
            email="csrf_tester@example.com",
            username="csrf_tester",
            display_name="CSRF Tester",
        )
        missing_csrf = client.post(
            "/api/community/posts",
            json={"title": "No CSRF", "body": "Blocked"},
        )
        self.assertEqual(missing_csrf.status_code, 403)
        self.assertEqual(missing_csrf.get_json()["error"]["code"], "CSRF_INVALID")

        bad_csrf = client.post(
            "/api/community/posts",
            headers={"X-CSRF-Token": "invalid-csrf-token"},
            json={"title": "Bad CSRF", "body": "Blocked"},
        )
        self.assertEqual(bad_csrf.status_code, 403)
        self.assertEqual(bad_csrf.get_json()["error"]["code"], "CSRF_INVALID")

        # Non-boolean spoiler rejected with 400
        bad_spoiler = client.post(
            "/api/community/posts",
            headers={"X-CSRF-Token": csrf},
            json={"title": "Bad Spoiler", "body": "Body", "spoiler": "true"},
        )
        self.assertEqual(bad_spoiler.status_code, 400)

    def test_posts_filtering_popularity_sorting_and_ownership_routes(self):
        client_a, user_a, csrf_a = self._register_and_login_client(
            email="author_a@example.com",
            username="author_a",
            display_name="Author A",
        )
        client_b, user_b, csrf_b = self._register_and_login_client(
            email="author_b@example.com",
            username="author_b",
            display_name="Author B",
        )

        # Create post even if client injects spoofed authorId — server ignores it & uses session user_a
        p1_resp = client_a.post(
            "/api/community/posts",
            headers={"X-CSRF-Token": csrf_a},
            json={
                "authorId": user_b["id"],
                "anilistId": 154587,
                "category": "recommendation",
                "title": "Why You Should Watch Frieren",
                "body": "Calm pacing with emotional depth.",
                "spoiler": False,
            },
        )
        self.assertEqual(p1_resp.status_code, 201)
        p1 = p1_resp.get_json()["data"]["post"]
        self.assertEqual(p1["author"]["id"], user_a["id"])
        self.assertEqual(p1["anime"]["title"], "Frieren: Beyond Journey's End")

        p2_resp = client_a.post(
            "/api/community/posts",
            headers={"X-CSRF-Token": csrf_a},
            json={
                "anilistId": 21,
                "category": "theory",
                "title": "One Piece Final Saga Theory",
                "body": "Ancient kingdom clues.",
                "spoiler": True,
            },
        )
        self.assertEqual(p2_resp.status_code, 201)
        p2 = p2_resp.get_json()["data"]["post"]

        # React to p1 so it leads "popular" sort ahead of newer p2
        react = client_b.post(
            "/api/community/reactions/toggle",
            headers={"X-CSRF-Token": csrf_b},
            json={"targetType": "post", "targetId": p1["id"], "reactionType": "helpful"},
        )
        self.assertEqual(react.status_code, 200)
        self.assertTrue(react.get_json()["data"]["active"])

        popular = client_b.get("/api/community/posts?sort=popular")
        self.assertEqual(popular.status_code, 200)
        popular_items = popular.get_json()["data"]["items"]
        self.assertEqual(popular_items[0]["id"], p1["id"])
        self.assertEqual(popular_items[0]["viewerReactions"], ["helpful"])

        # Filter by anilistId and category
        filtered = client_a.get("/api/community/posts?anilistId=21&category=theory")
        self.assertEqual(filtered.status_code, 200)
        filtered_items = filtered.get_json()["data"]["items"]
        self.assertEqual(len(filtered_items), 1)
        self.assertEqual(filtered_items[0]["id"], p2["id"])

        # Single post detail
        detail = client_b.get(f"/api/community/posts/{p1['id']}")
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.get_json()["data"]["post"]["reactionCounts"]["helpful"], 1)

        # User B forbidden from editing or deleting User A's post
        forbidden_edit = client_b.patch(
            f"/api/community/posts/{p1['id']}",
            headers={"X-CSRF-Token": csrf_b},
            json={"title": "Tampered"},
        )
        self.assertEqual(forbidden_edit.status_code, 403)

        forbidden_del = client_b.delete(
            f"/api/community/posts/{p1['id']}",
            headers={"X-CSRF-Token": csrf_b},
        )
        self.assertEqual(forbidden_del.status_code, 403)

        # Owner edits & deletes cleanly
        ok_edit = client_a.patch(
            f"/api/community/posts/{p1['id']}",
            headers={"X-CSRF-Token": csrf_a},
            json={"title": "Why You Must Watch Frieren"},
        )
        self.assertEqual(ok_edit.status_code, 200)
        self.assertEqual(ok_edit.get_json()["data"]["post"]["title"], "Why You Must Watch Frieren")

        ok_del = client_a.delete(
            f"/api/community/posts/{p2['id']}",
            headers={"X-CSRF-Token": csrf_a},
        )
        self.assertEqual(ok_del.status_code, 200)
        self.assertEqual(ok_del.get_json()["data"]["deleted"], True)

    def test_reviews_comments_replies_reactions_and_profile_activity_routes(self):
        client_a, _, csrf_a = self._register_and_login_client(
            email="rev_a@example.com",
            username="reviewer_one",
            display_name="Reviewer One",
        )
        client_b, _, csrf_b = self._register_and_login_client(
            email="rev_b@example.com",
            username="commenter_two",
            display_name="Commenter Two",
        )

        # Create review
        rev_resp = client_a.post(
            "/api/community/reviews",
            headers={"X-CSRF-Token": csrf_a},
            json={
                "anilistId": 154587,
                "rating": 10,
                "title": "Timeless Journey",
                "body": "Music and character growth are stellar.",
                "spoiler": False,
            },
        )
        self.assertEqual(rev_resp.status_code, 201)
        review = rev_resp.get_json()["data"]["review"]

        # Duplicate review conflict
        dup_rev = client_a.post(
            "/api/community/reviews",
            headers={"X-CSRF-Token": csrf_a},
            json={
                "anilistId": 154587,
                "rating": 8,
                "title": "Duplicate",
                "body": "Blocked",
            },
        )
        self.assertEqual(dup_rev.status_code, 409)

        # Create top-level comment & 1-level reply on review
        c1 = client_b.post(
            "/api/community/comments",
            headers={"X-CSRF-Token": csrf_b},
            json={
                "targetType": "review",
                "targetId": review["id"],
                "body": "Completely agree with your score!",
            },
        )
        self.assertEqual(c1.status_code, 201)
        comment_1 = c1.get_json()["data"]["comment"]

        r1 = client_a.post(
            "/api/community/comments",
            headers={"X-CSRF-Token": csrf_a},
            json={
                "targetType": "review",
                "targetId": review["id"],
                "parentId": comment_1["id"],
                "body": "Glad you felt the same!",
            },
        )
        self.assertEqual(r1.status_code, 201)
        reply_1 = r1.get_json()["data"]["comment"]

        # Nested reply-to-reply rejected with 400
        r2 = client_b.post(
            "/api/community/comments",
            headers={"X-CSRF-Token": csrf_b},
            json={
                "targetType": "review",
                "targetId": review["id"],
                "parentId": reply_1["id"],
                "body": "Too deep",
            },
        )
        self.assertEqual(r2.status_code, 400)
        self.assertEqual(r2.get_json()["error"]["code"], "MAX_REPLY_DEPTH_EXCEEDED")

        # React to comment & review
        rc = client_a.post(
            "/api/community/reactions/toggle",
            headers={"X-CSRF-Token": csrf_a},
            json={"targetType": "comment", "targetId": comment_1["id"], "reactionType": "sakura"},
        )
        self.assertEqual(rc.status_code, 200)
        self.assertEqual(rc.get_json()["data"]["reactionCounts"]["sakura"], 1)

        # List comments returns tree
        comments_get = client_a.get(f"/api/community/review/{review['id']}/comments")
        self.assertEqual(comments_get.status_code, 200)
        data = comments_get.get_json()["data"]
        self.assertEqual(data["totalComments"], 2)
        self.assertEqual(data["items"][0]["replies"][0]["id"], reply_1["id"])

        # Profile activity returns safe public summary without email/password
        activity_resp = self.app.test_client().get("/api/profiles/reviewer_one/activity")
        self.assertEqual(activity_resp.status_code, 200)
        activity = activity_resp.get_json()["data"]
        self.assertEqual(activity["profile"]["username"], "reviewer_one")
        self.assertNotIn("email", activity["profile"])
        self.assertEqual(activity["stats"]["reviewsCount"], 1)
        self.assertEqual(activity["stats"]["commentsCount"], 1)
        self.assertEqual(activity["stats"]["reactionsGivenCount"], 1)

        # Unknown profile returns 404
        missing_profile = self.app.test_client().get("/api/profiles/no_such_user/activity")
        self.assertEqual(missing_profile.status_code, 404)

        # List reviews filtered by AniList ID
        reviews_list = client_a.get("/api/community/reviews?anilistId=154587")
        self.assertEqual(reviews_list.status_code, 200)
        self.assertEqual(len(reviews_list.get_json()["data"]["items"]), 1)

        # Edit & delete own comment; reject other user's comment edit
        forbidden_comment_edit = client_a.patch(
            f"/api/community/comments/{comment_1['id']}",
            headers={"X-CSRF-Token": csrf_a},
            json={"body": "Not mine"},
        )
        self.assertEqual(forbidden_comment_edit.status_code, 403)

        ok_comment_edit = client_b.patch(
            f"/api/community/comments/{comment_1['id']}",
            headers={"X-CSRF-Token": csrf_b},
            json={"body": "Updated praise!"},
        )
        self.assertEqual(ok_comment_edit.status_code, 200)
        self.assertEqual(ok_comment_edit.get_json()["data"]["comment"]["body"], "Updated praise!")

        ok_comment_del = client_b.delete(
            f"/api/community/comments/{comment_1['id']}",
            headers={"X-CSRF-Token": csrf_b},
        )
        self.assertEqual(ok_comment_del.status_code, 200)

        # Edit & delete own review; reject other user's review edit
        forbidden_review_edit = client_b.patch(
            f"/api/community/reviews/{review['id']}",
            headers={"X-CSRF-Token": csrf_b},
            json={"rating": 2},
        )
        self.assertEqual(forbidden_review_edit.status_code, 403)

        ok_review_edit = client_a.patch(
            f"/api/community/reviews/{review['id']}",
            headers={"X-CSRF-Token": csrf_a},
            json={"rating": 9, "spoiler": True},
        )
        self.assertEqual(ok_review_edit.status_code, 200)
        self.assertEqual(ok_review_edit.get_json()["data"]["review"]["rating"], 9)
        self.assertIs(ok_review_edit.get_json()["data"]["review"]["spoiler"], True)

        ok_review_del = client_a.delete(
            f"/api/community/reviews/{review['id']}",
            headers={"X-CSRF-Token": csrf_a},
        )
        self.assertEqual(ok_review_del.status_code, 200)
        self.assertEqual(ok_review_del.get_json()["data"]["deleted"], True)

    def test_community_write_rate_limiting(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            limited_app = create_app(_make_test_config(Path(tmpdir) / "rate.db", write_rate_limit=2))
            client = limited_app.test_client()
            csrf = client.get("/api/auth/csrf").get_json()["data"]["csrfToken"]
            reg = client.post(
                "/api/auth/register",
                headers={"X-CSRF-Token": csrf},
                json={
                    "email": "limiter@example.com",
                    "password": "StrongPassword123!",
                    "username": "rate_user",
                    "displayName": "Rate User",
                },
            )
            auth_csrf = reg.get_json()["data"]["csrfToken"]

            for idx in range(2):
                ok = client.post(
                    "/api/community/posts",
                    headers={"X-CSRF-Token": auth_csrf},
                    json={"title": f"Post {idx}", "body": "Within limit"},
                )
                self.assertEqual(ok.status_code, 201)

            blocked = client.post(
                "/api/community/posts",
                headers={"X-CSRF-Token": auth_csrf},
                json={"title": "Post 3", "body": "Over limit"},
            )
            self.assertEqual(blocked.status_code, 429)
            self.assertEqual(blocked.get_json()["error"]["code"], "RATE_LIMITED")
            self.assertIn("Retry-After", blocked.headers)


if __name__ == "__main__":
    unittest.main()
