"""Flask route tests for Phase 7 Step 7.2b GET /api/recommendations."""

from __future__ import annotations

from contextlib import closing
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
from backend.database import get_connection, init_db  # noqa: E402
from backend.services import AniListRateLimitError, AniListUpstreamError  # noqa: E402


def _make_summary(
    anime_id: int,
    *,
    title: str,
    genres: list[str],
    average_score: int = 86,
    popularity: int = 120000,
) -> dict:
    return {
        "id": anime_id,
        "title": title,
        "titleRomaji": title,
        "titleEnglish": title,
        "titleNative": "",
        "score": round(average_score / 10.0, 1),
        "averageScore": average_score,
        "status": "Finished",
        "rawStatus": "FINISHED",
        "format": "TV",
        "rawFormat": "TV",
        "episodes": 24,
        "season": "Fall",
        "rawSeason": "FALL",
        "year": 2023,
        "genres": genres,
        "posterUrl": f"https://cdn.example.com/{anime_id}.jpg",
        "coverColor": "#7c5cff",
        "popularity": popularity,
        "trending": 400,
        "siteUrl": f"https://anilist.co/anime/{anime_id}",
    }


def _make_test_config(db_path: Path) -> type[Config]:
    class RecommendationTestConfig(Config):
        TESTING = True
        DATABASE_URL = None
        DATABASE_PATH = str(db_path)
        SECRET_KEY = "rec-route-test-secret-key-0123456789"
        SESSION_COOKIE_SECURE = False
        AUTH_RATE_LIMIT_PER_MINUTE = 50
        COMMUNITY_WRITE_RATE_LIMIT_PER_MINUTE = 50

    return RecommendationTestConfig


class TestRecommendationRoutes(unittest.TestCase):
    """Verify GET /api/recommendations envelope, auth isolation, headers, and error mapping."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "rec_routes.sqlite3"
        init_db(self.db_path)

        self.app = create_app(_make_test_config(self.db_path))
        self.mock_anilist = MagicMock()
        self.mock_anilist.get_popular.return_value = {
            "items": [
                _make_summary(1001, title="Fantasy Pick", genres=["Fantasy", "Adventure"], average_score=88, popularity=210000),
                _make_summary(1002, title="Sci-Fi Pick", genres=["Sci-Fi", "Thriller"], average_score=91, popularity=190000),
            ],
            "pageInfo": {},
            "cached": False,
        }
        self.mock_anilist.get_trending.return_value = {
            "items": [
                _make_summary(1003, title="Trending Drama", genres=["Drama"], average_score=84, popularity=130000),
            ],
            "pageInfo": {},
            "cached": False,
        }
        self.mock_anilist.search_anime.return_value = {
            "items": [
                _make_summary(2001, title="Genre Match Anime", genres=["Fantasy"], average_score=87, popularity=160000),
            ],
            "pageInfo": {},
            "cached": False,
        }
        self.mock_anilist.get_anime_summaries_by_ids.return_value = {
            501: _make_summary(501, title="Seed Fantasy", genres=["Fantasy", "Adventure"], average_score=90),
            502: _make_summary(502, title="Seed Sci-Fi", genres=["Sci-Fi"], average_score=89),
        }
        self.mock_anilist.get_anime_by_id.return_value = {
            "anime": _make_summary(501, title="Seed Fantasy", genres=["Fantasy"]),
            "cached": False,
        }

        self.app.extensions["anilist_client"] = self.mock_anilist
        self.app.extensions["recommendation_service"].anilist = self.mock_anilist
        self.app.extensions["library_service"].anilist = self.mock_anilist

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _register_client(self, email: str, username: str) -> tuple:
        client = self.app.test_client()
        csrf_resp = client.get("/api/auth/csrf")
        csrf = csrf_resp.get_json()["data"]["csrfToken"]
        reg_resp = client.post(
            "/api/auth/register",
            headers={"X-CSRF-Token": csrf},
            json={
                "email": email,
                "password": "Password123!",
                "username": username,
                "displayName": username.title(),
            },
        )
        self.assertEqual(reg_resp.status_code, 201)
        body = reg_resp.get_json()["data"]
        return (client, body["user"], body["csrfToken"])

    def test_guest_access_returns_fallback_envelope(self) -> None:
        client = self.app.test_client()
        resp = client.get("/api/recommendations")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get("Cache-Control"), "no-store")
        payload = resp.get_json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["meta"]["mode"], "guest_fallback")
        self.assertFalse(payload["meta"]["isPersonalized"])
        self.assertEqual(payload["meta"]["source"], "hybrid")
        self.assertEqual(payload["meta"]["excludedCount"], 0)
        self.assertIn("pagination", payload["meta"])
        self.assertEqual(len(payload["data"]["items"]), 3)

    def test_authenticated_access_personalized_isolated_and_no_private_exposure(self) -> None:
        client_a, _user_a, csrf_a = self._register_client("alice@example.com", "alice_user")
        client_b, _user_b, csrf_b = self._register_client("bob@example.com", "bob_user")

        put_a = client_a.put(
            "/api/library/501",
            headers={"X-CSRF-Token": csrf_a},
            json={"status": "completed", "score": 10, "notes": "secret-alice-note"},
        )
        self.assertEqual(put_a.status_code, 201)

        put_b = client_b.put(
            "/api/library/502",
            headers={"X-CSRF-Token": csrf_b},
            json={"status": "watching", "score": 9, "notes": "secret-bob-note"},
        )
        self.assertEqual(put_b.status_code, 201)

        resp_a = client_a.get("/api/recommendations?per_page=10")
        resp_b = client_b.get("/api/recommendations?perPage=10")
        self.assertEqual(resp_a.status_code, 200)
        self.assertEqual(resp_b.status_code, 200)
        self.assertEqual(resp_a.headers.get("Cache-Control"), "private, no-store")
        self.assertEqual(resp_b.headers.get("Cache-Control"), "private, no-store")

        body_a = resp_a.get_json()
        body_b = resp_b.get_json()
        self.assertEqual(body_a["meta"]["mode"], "personalized")
        self.assertTrue(body_a["meta"]["isPersonalized"])
        self.assertEqual(body_a["data"]["profileSummary"]["topGenres"], ["Adventure", "Fantasy"])
        self.assertEqual(body_b["data"]["profileSummary"]["topGenres"], ["Sci-Fi"])

        # Ensure private/library fields are absent from response items.
        for item in body_a["data"]["items"]:
            self.assertNotIn("status", item)
            self.assertNotIn("notes", item)
            self.assertNotIn("score", item)
            self.assertNotIn("secret-alice-note", str(body_a))
            self.assertEqual(
                set(item.keys()),
                {
                    "id",
                    "title",
                    "format",
                    "episodes",
                    "seasonYear",
                    "genres",
                    "averageScore",
                    "popularity",
                    "posterUrl",
                    "siteUrl",
                    "coverColor",
                    "reasons",
                },
            )

    def test_stale_session_user_deleted_clears_session_and_falls_back_safely(self) -> None:
        client, user, _csrf = self._register_client("gone@example.com", "gone_user")
        with closing(get_connection(self.db_path)) as conn:
            with conn:
                conn.execute("DELETE FROM users WHERE id = ?;", (user["id"],))

        resp = client.get("/api/recommendations")
        self.assertEqual(resp.status_code, 200)
        payload = resp.get_json()
        self.assertEqual(payload["meta"]["mode"], "guest_fallback")
        self.assertFalse(payload["meta"]["isPersonalized"])
        with client.session_transaction() as sess:
            self.assertNotIn("user_id", sess)
            self.assertNotIn("_csrf_token", sess)

    def test_invalid_pagination_values_return_400(self) -> None:
        client = self.app.test_client()
        for bad_url in (
            "/api/recommendations?page=0",
            "/api/recommendations?page=-1",
            "/api/recommendations?page=abc",
            "/api/recommendations?page=%C2%B2",
            "/api/recommendations?perPage=0",
            "/api/recommendations?perPage=25",
            "/api/recommendations?per_page=99",
            "/api/recommendations?per_page=bad",
        ):
            resp = client.get(bad_url)
            self.assertEqual(resp.status_code, 400, msg=bad_url)
            body = resp.get_json()
            self.assertFalse(body["ok"])
            self.assertEqual(body["error"]["code"], "VALIDATION_ERROR")

    def test_upstream_rate_limit_and_unavailable_errors_mapped_cleanly(self) -> None:
        client = self.app.test_client()
        self.mock_anilist.get_popular.side_effect = AniListRateLimitError("Rate limited", retry_after=45)
        self.mock_anilist.get_trending.side_effect = AniListRateLimitError("Rate limited", retry_after=45)

        resp_429 = client.get("/api/recommendations")
        self.assertEqual(resp_429.status_code, 429)
        self.assertEqual(resp_429.headers.get("Retry-After"), "45")
        self.assertEqual(resp_429.get_json()["error"]["code"], "RATE_LIMITED")

        self.mock_anilist.get_popular.side_effect = AniListUpstreamError("AniList unreachable", status_code=503)
        self.mock_anilist.get_trending.side_effect = AniListUpstreamError("AniList unreachable", status_code=503)
        resp_503 = client.get("/api/recommendations")
        self.assertEqual(resp_503.status_code, 503)
        self.assertEqual(resp_503.get_json()["error"]["code"], "UPSTREAM_ERROR")


if __name__ == "__main__":
    unittest.main()
