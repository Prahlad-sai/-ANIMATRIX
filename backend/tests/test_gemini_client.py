"""Unit tests for GeminiClient using mocked HTTP responses."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock

import requests

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.services import (  # noqa: E402
    GeminiAuthError,
    GeminiClient,
    GeminiConfigError,
    GeminiModelNotFoundError,
    GeminiRateLimitError,
    GeminiTimeoutError,
    GeminiUnavailableError,
    GeminiUpstreamError,
    GeminiValidationError,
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


class TestGeminiClient(unittest.TestCase):
    def setUp(self):
        self.secret_key = "AIzaTestFakeSecretKeyDoNotLeak"
        self.mock_session = MagicMock()
        self.mock_session.headers = {}
        self.sleep_calls: list[float] = []
        self.client = GeminiClient(
            api_key=self.secret_key,
            model="gemini-3.8-flash",
            timeout_seconds=30,
            max_output_tokens=256,
            max_retries=2,
            sleep_fn=self.sleep_calls.append,
            session=self.mock_session,
        )

    def test_status_never_calls_gemini_and_reports_configuration(self):
        status_ready = self.client.get_status()
        self.assertTrue(status_ready["configured"])
        self.assertTrue(status_ready["ready"])
        self.assertEqual(status_ready["modelConfigured"], "gemini-3.8-flash")
        self.assertEqual(status_ready["provider"], "gemini")
        self.mock_session.get.assert_not_called()
        self.mock_session.post.assert_not_called()
        self.assertNotIn(self.secret_key, json.dumps(status_ready))

        unconfigured = GeminiClient(api_key="", model="gemini-3.8-flash", session=self.mock_session)
        status_missing = unconfigured.get_status()
        self.assertFalse(status_missing["configured"])
        self.assertFalse(status_missing["ready"])
        with self.assertRaises(GeminiConfigError) as ctx:
            unconfigured.generate_content([{"role": "user", "parts": [{"text": "Hi"}]}])
        self.assertEqual(ctx.exception.status_code, 503)
        self.assertEqual(ctx.exception.code, "GEMINI_NOT_CONFIGURED")

    def test_successful_generate_content_format_and_header(self):
        self.mock_session.post.return_value = make_mock_response(
            200,
            {
                "candidates": [
                    {
                        "content": {
                            "role": "model",
                            "parts": [{"text": "Try "}, {"text": "Steins;Gate!"}],
                        },
                        "finishReason": "STOP",
                    }
                ]
            },
        )

        result = self.client.generate_content(
            contents=[{"role": "user", "parts": [{"text": "Recommend a sci-fi anime"}]}],
            system_instruction="You are ANIMAI.",
        )

        self.assertEqual(result["reply"], "Try Steins;Gate!")
        self.assertEqual(result["model"], "gemini-3.8-flash")
        self.assertEqual(result["finishReason"], "STOP")

        call_args = self.mock_session.post.call_args
        self.assertEqual(
            call_args.args[0],
            "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.8-flash:generateContent",
        )
        self.assertEqual(call_args.kwargs["headers"]["x-goog-api-key"], self.secret_key)
        sent_json = call_args.kwargs["json"]
        self.assertEqual(sent_json["systemInstruction"]["parts"][0]["text"], "You are ANIMAI.")
        self.assertEqual(sent_json["generationConfig"]["maxOutputTokens"], 256)

    def test_auth_errors_never_expose_secret_key(self):
        for status, expected_code in [(401, "GEMINI_INVALID_KEY"), (403, "GEMINI_FORBIDDEN")]:
            self.mock_session.post.return_value = make_mock_response(
                status,
                {"error": {"message": f"API key {self.secret_key} is invalid"}},
            )
            with self.assertRaises(GeminiAuthError) as ctx:
                self.client.generate_content([{"role": "user", "parts": [{"text": "Hi"}]}])
            self.assertEqual(ctx.exception.code, expected_code)
            self.assertEqual(ctx.exception.status_code, 502)
            self.assertNotIn(self.secret_key, ctx.exception.message)

    def test_http_400_404_and_500(self):
        self.mock_session.post.return_value = make_mock_response(400, {"error": {"message": "Bad"}})
        with self.assertRaises(GeminiValidationError):
            self.client.generate_content([{"role": "user", "parts": [{"text": "Hi"}]}])

        self.mock_session.post.return_value = make_mock_response(404, {"error": {"message": "Missing"}})
        with self.assertRaises(GeminiModelNotFoundError):
            self.client.generate_content([{"role": "user", "parts": [{"text": "Hi"}]}])

        self.mock_session.post.return_value = make_mock_response(500, {"error": {"message": "Oops"}})
        with self.assertRaises(GeminiUnavailableError) as ctx_500:
            self.client.generate_content([{"role": "user", "parts": [{"text": "Hi"}]}])
        self.assertEqual(ctx_500.exception.status_code, 502)

    def test_transient_429_and_503_retry_with_backoff(self):
        # Transient 503 succeeds on 3rd attempt
        self.mock_session.post.side_effect = [
            make_mock_response(503, {"error": {"message": "Overloaded"}}),
            make_mock_response(429, {"error": {"message": "Rate limit"}}, headers={"Retry-After": "2"}),
            make_mock_response(
                200,
                {"candidates": [{"content": {"parts": [{"text": "Recovered!"}]}, "finishReason": "STOP"}]},
            ),
        ]
        res = self.client.generate_content([{"role": "user", "parts": [{"text": "Hi"}]}])
        self.assertEqual(res["reply"], "Recovered!")
        self.assertEqual(self.sleep_calls, [1.0, 2.0])

        # Exhausted 429 raises GeminiRateLimitError
        self.sleep_calls.clear()
        self.mock_session.post.side_effect = None
        self.mock_session.post.return_value = make_mock_response(
            429,
            {"error": {"message": "Quota exhausted"}},
            headers={"Retry-After": "3"},
        )
        with self.assertRaises(GeminiRateLimitError) as ctx_429:
            self.client.generate_content([{"role": "user", "parts": [{"text": "Hi"}]}])
        self.assertEqual(ctx_429.exception.status_code, 429)
        self.assertEqual(ctx_429.exception.retry_after, 3)
        self.assertEqual(self.sleep_calls, [3.0, 3.0])

        # Large Retry-After (> 5s) fails fast without sleeping worker
        self.sleep_calls.clear()
        self.mock_session.post.return_value = make_mock_response(
            429,
            {"error": {"message": "Quota exhausted"}},
            headers={"Retry-After": "60"},
        )
        with self.assertRaises(GeminiRateLimitError) as ctx_long:
            self.client.generate_content([{"role": "user", "parts": [{"text": "Hi"}]}])
        self.assertEqual(ctx_long.exception.retry_after, 60)
        self.assertEqual(self.sleep_calls, [])

        # Exhausted 503 raises GeminiUnavailableError
        self.sleep_calls.clear()
        self.mock_session.post.return_value = make_mock_response(503, {"error": {"message": "Busy"}})
        with self.assertRaises(GeminiUnavailableError) as ctx_503:
            self.client.generate_content([{"role": "user", "parts": [{"text": "Hi"}]}])
        self.assertEqual(ctx_503.exception.status_code, 503)
        self.assertEqual(self.sleep_calls, [1.0, 2.0])

    def test_timeout_and_connection_failure(self):
        self.mock_session.post.side_effect = requests.Timeout("Timed out")
        with self.assertRaises(GeminiTimeoutError) as ctx_timeout:
            self.client.generate_content([{"role": "user", "parts": [{"text": "Hi"}]}])
        self.assertEqual(ctx_timeout.exception.status_code, 504)

        self.mock_session.post.side_effect = requests.ConnectionError("DNS error")
        with self.assertRaises(GeminiUnavailableError) as ctx_conn:
            self.client.generate_content([{"role": "user", "parts": [{"text": "Hi"}]}])
        self.assertEqual(ctx_conn.exception.status_code, 503)

    def test_empty_malformed_and_safety_blocked_responses(self):
        # Invalid JSON
        self.mock_session.post.return_value = make_mock_response(200, ValueError("Bad JSON"))
        with self.assertRaises(GeminiUpstreamError):
            self.client.generate_content([{"role": "user", "parts": [{"text": "Hi"}]}])

        # Missing candidates
        self.mock_session.post.return_value = make_mock_response(200, {})
        with self.assertRaises(GeminiUpstreamError) as ctx_missing:
            self.client.generate_content([{"role": "user", "parts": [{"text": "Hi"}]}])
        self.assertEqual(ctx_missing.exception.code, "GEMINI_EMPTY_RESPONSE")

        # Empty parts text
        self.mock_session.post.return_value = make_mock_response(
            200,
            {"candidates": [{"content": {"parts": [{"text": "   "}]}, "finishReason": "STOP"}]},
        )
        with self.assertRaises(GeminiUpstreamError):
            self.client.generate_content([{"role": "user", "parts": [{"text": "Hi"}]}])

        # Safety blocked prompt
        self.mock_session.post.return_value = make_mock_response(
            200,
            {"promptFeedback": {"blockReason": "SAFETY"}},
        )
        with self.assertRaises(GeminiUpstreamError) as ctx_safety:
            self.client.generate_content([{"role": "user", "parts": [{"text": "Hi"}]}])
        self.assertEqual(ctx_safety.exception.code, "GEMINI_SAFETY_BLOCKED")
        self.assertEqual(ctx_safety.exception.status_code, 400)


if __name__ == "__main__":
    unittest.main(verbosity=2)
