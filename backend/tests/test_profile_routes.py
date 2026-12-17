"""Unit and Flask route tests for Phase 5 Step 5.5a profile update endpoint."""

from __future__ import annotations

from contextlib import closing
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.app import create_app  # noqa: E402
from backend.config import Config  # noqa: E402
from backend.database import get_connection  # noqa: E402
from backend.services import AuthNotFoundError, AuthValidationError  # noqa: E402


def _make_profile_test_config(
    db_path: Path,
    *,
    secret_key: str | None = "profile-test-secret-key-0123456789abcdef",
    write_rate_limit: int = 50,
) -> type[Config]:
    class ProfileTestConfig(Config):
        TESTING = True
        DATABASE_URL = None
        DATABASE_PATH = str(db_path)
        SECRET_KEY = secret_key
        SESSION_COOKIE_SECURE = False
        AUTH_RATE_LIMIT_PER_MINUTE = 50
        COMMUNITY_WRITE_RATE_LIMIT_PER_MINUTE = write_rate_limit

    return ProfileTestConfig


class ProfileUpdateTests(unittest.TestCase):
    """Verify PATCH /api/profiles/me security, validation, partial updates, and sync."""

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "profile_test.db"
        self.app = create_app(_make_profile_test_config(self.db_path))

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def _register_user(
        self,
        *,
        email: str = "frieren@example.com",
        username: str = "frieren_mage",
        display_name: str = "Frieren",
    ):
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

    def test_unauthenticated_and_csrf_guards(self):
        anon = self.app.test_client()
        unauth = anon.patch("/api/profiles/me", json={"displayName": "Hacker"})
        self.assertEqual(unauth.status_code, 401)
        self.assertEqual(unauth.get_json()["error"]["code"], "UNAUTHENTICATED")

        client, _, csrf = self._register_user()

        missing_csrf = client.patch("/api/profiles/me", json={"displayName": "No CSRF"})
        self.assertEqual(missing_csrf.status_code, 403)
        self.assertEqual(missing_csrf.get_json()["error"]["code"], "CSRF_INVALID")

        invalid_csrf = client.patch(
            "/api/profiles/me",
            headers={"X-CSRF-Token": "wrong-csrf-token"},
            json={"displayName": "Bad CSRF"},
        )
        self.assertEqual(invalid_csrf.status_code, 403)
        self.assertEqual(invalid_csrf.get_json()["error"]["code"], "CSRF_INVALID")

        # Non-JSON request body rejected
        non_json = client.patch(
            "/api/profiles/me",
            headers={"X-CSRF-Token": csrf},
            data="displayName=Plain",
            content_type="text/plain",
        )
        self.assertEqual(non_json.status_code, 415)
        self.assertEqual(non_json.get_json()["error"]["code"], "INVALID_CONTENT_TYPE")

    def test_valid_updates_partial_updates_null_bio_and_reflection(self):
        client, user, csrf = self._register_user()
        self.assertIsNone(user["bio"])

        # 1. Update displayName only -> preserves None bio and normalizes spaces
        resp_name = client.patch(
            "/api/profiles/me",
            headers={"X-CSRF-Token": csrf},
            json={"displayName": "  Frieren   the  Slayer  "},
        )
        self.assertEqual(resp_name.status_code, 200)
        p1 = resp_name.get_json()["data"]["profile"]
        self.assertEqual(p1["displayName"], "Frieren the Slayer")
        self.assertIsNone(p1["bio"])
        self.assertEqual(p1["username"], "frieren_mage")
        self.assertEqual(p1["email"], "frieren@example.com")
        self.assertNotIn("password_hash", p1)

        # 2. Update bio only -> preserves existing displayName and normalizes newlines
        resp_bio = client.patch(
            "/api/profiles/me",
            headers={"X-CSRF-Token": csrf},
            json={"bio": "  Collecting grimoires.\r\nTraveling north.  "},
        )
        self.assertEqual(resp_bio.status_code, 200)
        p2 = resp_bio.get_json()["data"]["profile"]
        self.assertEqual(p2["displayName"], "Frieren the Slayer")
        self.assertEqual(p2["bio"], "Collecting grimoires.\nTraveling north.")

        # 3. Verify GET /api/auth/me reflects latest profile
        me_resp = client.get("/api/auth/me")
        self.assertEqual(me_resp.status_code, 200)
        me_user = me_resp.get_json()["data"]["user"]
        self.assertEqual(me_user["displayName"], "Frieren the Slayer")
        self.assertEqual(me_user["bio"], "Collecting grimoires.\nTraveling north.")

        # 4. Verify public GET /api/profiles/<username>/activity reflects changes safely
        pub_resp = self.app.test_client().get("/api/profiles/frieren_mage/activity")
        self.assertEqual(pub_resp.status_code, 200)
        pub_profile = pub_resp.get_json()["data"]["profile"]
        self.assertEqual(pub_profile["displayName"], "Frieren the Slayer")
        self.assertEqual(pub_profile["bio"], "Collecting grimoires.\nTraveling north.")
        self.assertNotIn("email", pub_profile)

        # 5. Empty or whitespace-only bio is stored as NULL (None)
        resp_clear = client.patch(
            "/api/profiles/me",
            headers={"X-CSRF-Token": csrf},
            json={"bio": "   \n   "},
        )
        self.assertEqual(resp_clear.status_code, 200)
        p3 = resp_clear.get_json()["data"]["profile"]
        self.assertIsNone(p3["bio"])
        self.assertEqual(p3["displayName"], "Frieren the Slayer")

        with closing(get_connection(self.db_path)) as conn:
            row = conn.execute(
                "SELECT display_name, bio, updated_at FROM profiles WHERE id = ?;",
                (user["id"],),
            ).fetchone()
            self.assertEqual(row["display_name"], "Frieren the Slayer")
            self.assertIsNone(row["bio"])
            self.assertTrue(bool(row["updated_at"]))

        pub_after_clear = self.app.test_client().get("/api/profiles/frieren_mage/activity")
        self.assertIsNone(pub_after_clear.get_json()["data"]["profile"]["bio"])

    def test_validation_rejects_bad_lengths_control_chars_unknown_fields_and_empty_body(self):
        client, _, csrf = self._register_user()

        invalid_payloads = [
            {},  # empty object
            {"displayName": ""},  # shorter than 1
            {"displayName": "   "},  # whitespace only
            {"displayName": "A" * 51},  # longer than 50
            {"displayName": 123},  # wrong type
            {"bio": "B" * 301},  # longer than 300
            {"bio": 42},  # wrong type
            {"displayName": "Bad\x00Name"},  # control char in displayName
            {"displayName": "Bad\nName"},  # newline control char in displayName
            {"bio": "Bad\x07Bio"},  # bell control char in bio
            {"bio": "Bad\tBio"},  # tab control char in bio
            {"bio": "Bad\x7fBio"},  # DEL control char in bio
            {"extra": "nope"},  # unknown field only
            {"displayName": "Valid", "username": "other_name"},  # immutable username rejected
            {"displayName": "Valid", "email": "new@example.com"},  # immutable email rejected
        ]
        for payload in invalid_payloads:
            resp = client.patch(
                "/api/profiles/me",
                headers={"X-CSRF-Token": csrf},
                json=payload,
            )
            self.assertEqual(resp.status_code, 400, msg=f"Payload should fail 400: {payload!r}")
            self.assertEqual(resp.get_json()["error"]["code"], "VALIDATION_ERROR")

        # Boundary lengths: 1-char and 50-char displayName, 300-char bio succeed
        boundary_resp = client.patch(
            "/api/profiles/me",
            headers={"X-CSRF-Token": csrf},
            json={"displayName": "X", "bio": "B" * 300},
        )
        self.assertEqual(boundary_resp.status_code, 200)
        self.assertEqual(boundary_resp.get_json()["data"]["profile"]["displayName"], "X")
        self.assertEqual(len(boundary_resp.get_json()["data"]["profile"]["bio"]), 300)

        max_name_resp = client.patch(
            "/api/profiles/me",
            headers={"X-CSRF-Token": csrf},
            json={"displayName": "N" * 50},
        )
        self.assertEqual(max_name_resp.status_code, 200)
        self.assertEqual(max_name_resp.get_json()["data"]["profile"]["displayName"], "N" * 50)

    def test_cannot_target_another_users_profile(self):
        client_a, user_a, csrf_a = self._register_user(
            email="user_a@example.com",
            username="user_a",
            display_name="User A",
        )
        _, user_b, _ = self._register_user(
            email="user_b@example.com",
            username="user_b",
            display_name="User B",
        )

        # Attempting to inject id / userId / username is rejected with 400 and never touches User B
        for target_override in (
            {"id": user_b["id"], "displayName": "Hijacked"},
            {"userId": user_b["id"], "displayName": "Hijacked"},
            {"username": user_b["username"], "bio": "Hijacked"},
        ):
            resp = client_a.patch(
                "/api/profiles/me",
                headers={"X-CSRF-Token": csrf_a},
                json=target_override,
            )
            self.assertEqual(resp.status_code, 400)

        pub_b = self.app.test_client().get("/api/profiles/user_b/activity")
        self.assertEqual(pub_b.status_code, 200)
        self.assertEqual(pub_b.get_json()["data"]["profile"]["displayName"], "User B")
        self.assertIsNone(pub_b.get_json()["data"]["profile"]["bio"])

        pub_a = self.app.test_client().get("/api/profiles/user_a/activity")
        self.assertEqual(pub_a.get_json()["data"]["profile"]["displayName"], user_a["displayName"])

    def test_service_nonexistent_user_and_write_rate_limiting(self):
        auth_service = self.app.extensions["auth_service"]
        with self.assertRaises(AuthNotFoundError) as ctx:
            auth_service.update_user_profile(999999, updates={"displayName": "Ghost"})
        self.assertEqual(ctx.exception.status_code, 404)
        self.assertEqual(ctx.exception.code, "PROFILE_NOT_FOUND")

        with self.assertRaises(AuthValidationError):
            auth_service.update_user_profile(1, updates=[])

        with tempfile.TemporaryDirectory() as tmpdir:
            limited_app = create_app(
                _make_profile_test_config(Path(tmpdir) / "rate.db", write_rate_limit=2)
            )
            client = limited_app.test_client()
            csrf = client.get("/api/auth/csrf").get_json()["data"]["csrfToken"]
            reg = client.post(
                "/api/auth/register",
                headers={"X-CSRF-Token": csrf},
                json={
                    "email": "rate_profile@example.com",
                    "password": "StrongPassword123!",
                    "username": "rate_profile",
                    "displayName": "Rate Profile",
                },
            )
            auth_csrf = reg.get_json()["data"]["csrfToken"]

            for idx in range(2):
                ok = client.patch(
                    "/api/profiles/me",
                    headers={"X-CSRF-Token": auth_csrf},
                    json={"displayName": f"Rate {idx}"},
                )
                self.assertEqual(ok.status_code, 200)

            blocked = client.patch(
                "/api/profiles/me",
                headers={"X-CSRF-Token": auth_csrf},
                json={"displayName": "Rate Blocked"},
            )
            self.assertEqual(blocked.status_code, 429)
            self.assertEqual(blocked.get_json()["error"]["code"], "RATE_LIMITED")
            self.assertIn("Retry-After", blocked.headers)


if __name__ == "__main__":
    unittest.main()
