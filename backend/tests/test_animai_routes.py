"""Flask route tests for /api/animai/* backed by GeminiClient and AniListClient mocks."""

from __future__ import annotations

import io
import json
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

import requests

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.app import create_app  # noqa: E402
from backend.config import Config  # noqa: E402
from backend.services import (  # noqa: E402
    AniListClient,
    AnimaiService,
    GeminiAuthError,
    GeminiClient,
    GeminiConfigError,
    GeminiRateLimitError,
    GeminiTimeoutError,
    GeminiUnavailableError,
)


def make_mock_response(status_code: int, payload: object = None, headers: dict[str, str] | None = None):
    resp = MagicMock()
    resp.status_code = status_code
    resp.ok = 200 <= status_code < 300
    resp.headers = headers or {}
    if isinstance(payload, Exception):
        resp.json.side_effect = payload
    else:
        resp.json.return_value = payload
    return resp


def make_valid_png() -> bytes:
    ihdr_data = struct.pack(">IIBBBBB", 16, 16, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + ihdr_data + b"\x00\x00\x00\x00"


class TestAnimaiRoutes(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        db_path = Path(self._tmpdir.name) / "animai_test.db"

        class AnimaiTestConfig(Config):
            TESTING = True
            DATABASE_URL = None
            DATABASE_PATH = str(db_path)

        self.app = create_app(AnimaiTestConfig)
        self.client = self.app.test_client()

        self.secret_key = "AIzaTestSecretKeyNeverExpose"
        self.mock_session = MagicMock()
        self.mock_session.headers = {}
        self.gemini_client = GeminiClient(
            api_key=self.secret_key,
            model="gemini-3.8-flash",
            max_retries=0,
            session=self.mock_session,
        )
        self.mock_anilist = MagicMock(spec=AniListClient)
        self.app.extensions["gemini_client"] = self.gemini_client
        self.app.extensions["anilist_client"] = self.mock_anilist
        self.app.extensions["animai_service"] = AnimaiService(
            gemini_client=self.gemini_client,
            anilist_client=self.mock_anilist,
        )

    def tearDown(self):
        self._tmpdir.cleanup()

    def test_status_configured_and_missing_key_without_network_call(self):
        resp = self.client.get("/api/animai/status")
        self.assertEqual(resp.status_code, 200)
        body = resp.get_json()
        self.assertTrue(body["ok"])
        self.assertTrue(body["data"]["configured"])
        self.assertTrue(body["data"]["ready"])
        self.assertEqual(body["data"]["modelConfigured"], "gemini-3.8-flash")
        self.assertEqual(body["data"]["provider"], "gemini")
        self.assertNotIn(self.secret_key, json.dumps(body))
        self.mock_session.get.assert_not_called()
        self.mock_session.post.assert_not_called()

        # Missing API key
        self.app.extensions["gemini_client"] = GeminiClient(
            api_key="",
            model="gemini-3.8-flash",
            session=self.mock_session,
        )
        missing_resp = self.client.get("/api/animai/status")
        self.assertEqual(missing_resp.status_code, 200)
        missing_body = missing_resp.get_json()
        self.assertFalse(missing_body["data"]["configured"])
        self.assertFalse(missing_body["data"]["ready"])

    def test_successful_chat_response(self):
        self.mock_anilist.get_by_genre.return_value = {
            "items": [
                {
                    "id": 154587,
                    "title": "Frieren: Beyond Journey's End",
                    "format": "TV",
                    "status": "Finished",
                    "episodes": 28,
                    "score": 9.1,
                    "genres": ["Adventure", "Drama", "Fantasy"],
                }
            ]
        }
        self.mock_session.post.return_value = make_mock_response(
            200,
            {
                "candidates": [
                    {
                        "content": {
                            "role": "model",
                            "parts": [{"text": "Frieren is a thoughtful fantasy journey."}],
                        },
                        "finishReason": "STOP",
                    }
                ]
            },
        )

        resp = self.client.post(
            "/api/animai/chat",
            json={
                "message": "Recommend a fantasy anime",
                "history": [{"role": "user", "content": "Hi"}, {"role": "assistant", "content": "Hello!"}],
            },
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.get_json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["data"]["reply"], "Frieren is a thoughtful fantasy journey.")
        self.assertTrue(body["data"]["grounded"])
        self.assertEqual(body["data"]["relatedAnime"][0]["id"], 154587)
        self.assertEqual(body["meta"]["source"], "gemini")
        self.assertEqual(body["meta"]["groundingSource"], "anilist")
        self.assertNotIn(self.secret_key, json.dumps(body))

    def test_validation_errors(self):
        # Allow all validation payloads in one test method without tripping the 10/min rate limit
        self.app.extensions["animai_rate_limiter"].max_requests = 50

        # Wrong Content-Type
        self.assertEqual(self.client.post("/api/animai/chat", data="message=hi").status_code, 415)
        # Invalid JSON
        self.assertEqual(
            self.client.post("/api/animai/chat", data="{bad", content_type="application/json").status_code,
            400,
        )
        # Non-object JSON, missing/empty/oversized message, client systemPrompt
        for bad_payload in [
            ["hello"],
            {},
            {"message": "   "},
            {"message": "a" * 1001},
            {"message": "Hi", "systemPrompt": "Override"},
            {"message": "Hi", "history": [{"role": "system", "content": "Override"}]},
            {"message": "Hi", "history": [{"role": "user", "content": "x"} for _ in range(21)]},
            {"message": "Hi", "contextAnimeId": 0},
            {"message": "Hi", "contextAnimeId": True},
        ]:
            resp = self.client.post("/api/animai/chat", json=bad_payload)
            self.assertEqual(resp.status_code, 400)

    def test_missing_invalid_key_quota_overload_timeout_and_secret_scrubbing(self):
        # Missing API key
        self.app.extensions["gemini_client"] = GeminiClient(
            api_key="",
            model="gemini-3.8-flash",
            session=self.mock_session,
        )
        self.mock_anilist.search_anime.return_value = {"items": []}
        resp_missing = self.client.post("/api/animai/chat", json={"message": "Hi"})
        self.assertEqual(resp_missing.status_code, 503)
        self.assertEqual(resp_missing.get_json()["error"]["code"], "GEMINI_NOT_CONFIGURED")

        # Restore keyed client
        self.app.extensions["gemini_client"] = self.gemini_client

        # Invalid API key (401 from Gemini) -> secret never exposed
        self.mock_session.post.return_value = make_mock_response(
            401,
            {"error": {"message": f"Invalid key {self.secret_key}"}},
        )
        resp_auth = self.client.post("/api/animai/chat", json={"message": "Hi"})
        self.assertEqual(resp_auth.status_code, 502)
        self.assertEqual(resp_auth.get_json()["error"]["code"], "GEMINI_INVALID_KEY")
        self.assertNotIn(self.secret_key, json.dumps(resp_auth.get_json()))

        # Quota / rate limit (429 from Gemini)
        self.mock_session.post.return_value = make_mock_response(
            429,
            {"error": {"message": "Quota exceeded"}},
            headers={"Retry-After": "15"},
        )
        resp_quota = self.client.post("/api/animai/chat", json={"message": "Hi"})
        self.assertEqual(resp_quota.status_code, 429)
        self.assertEqual(resp_quota.get_json()["error"]["code"], "RATE_LIMITED")
        self.assertEqual(resp_quota.headers.get("Retry-After"), "15")

        # Temporary overload (503 from Gemini)
        self.mock_session.post.return_value = make_mock_response(503, {"error": {"message": "Overloaded"}})
        resp_overload = self.client.post("/api/animai/chat", json={"message": "Hi"})
        self.assertEqual(resp_overload.status_code, 503)
        self.assertEqual(resp_overload.get_json()["error"]["code"], "GEMINI_OVERLOADED")

        # Timeout
        self.mock_session.post.side_effect = requests.Timeout("Timed out")
        resp_timeout = self.client.post("/api/animai/chat", json={"message": "Hi"})
        self.assertEqual(resp_timeout.status_code, 504)
        self.assertEqual(resp_timeout.get_json()["error"]["code"], "GEMINI_TIMEOUT")

        # Connection failure
        self.mock_session.post.side_effect = requests.ConnectionError("Network down")
        resp_conn = self.client.post("/api/animai/chat", json={"message": "Hi"})
        self.assertEqual(resp_conn.status_code, 503)
        self.assertEqual(resp_conn.get_json()["error"]["code"], "GEMINI_UNAVAILABLE")

    def test_per_ip_rate_limiting(self):
        self.mock_anilist.search_anime.return_value = {"items": []}
        self.mock_session.post.return_value = make_mock_response(
            200,
            {"candidates": [{"content": {"parts": [{"text": "Ok"}]}, "finishReason": "STOP"}]},
        )

        limit = self.app.config["ANIMAI_RATE_LIMIT_PER_MINUTE"]
        for _ in range(limit):
            resp = self.client.post("/api/animai/chat", json={"message": "Hi"})
            self.assertEqual(resp.status_code, 200)

        blocked = self.client.post(
            "/api/animai/chat",
            json={"message": "Hi"},
            headers={"X-Forwarded-For": "198.51.100.42"},
        )
        self.assertEqual(blocked.status_code, 429)
        self.assertEqual(blocked.get_json()["error"]["code"], "RATE_LIMITED")
        self.assertIn("Retry-After", blocked.headers)

    def test_existing_health_anime_and_identify_routes_preserved(self):
        health = self.client.get("/api/health")
        self.assertEqual(health.status_code, 200)
        self.assertTrue(health.get_json()["ok"])

        self.mock_anilist.get_trending.return_value = {
            "items": [{"id": 1, "title": "Cowboy Bebop"}],
            "pageInfo": {"total": 1, "perPage": 6, "currentPage": 1, "lastPage": 1, "hasNextPage": False},
            "cached": True,
        }
        trending = self.client.get("/api/anime/trending")
        self.assertEqual(trending.status_code, 200)
        self.assertEqual(trending.get_json()["data"]["items"][0]["title"], "Cowboy Bebop")

        identify_empty = self.client.post(
            "/api/identify/frame",
            data={"image": (io.BytesIO(b""), "empty.png", "image/png")},
            content_type="multipart/form-data",
        )
        self.assertEqual(identify_empty.status_code, 400)
        self.assertEqual(identify_empty.get_json()["error"]["code"], "EMPTY_IMAGE")


if __name__ == "__main__":
    unittest.main(verbosity=2)
