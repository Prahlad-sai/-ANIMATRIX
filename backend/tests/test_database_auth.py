"""Isolated unit and Flask route tests for Phase 5 Step 2 SQLite & Auth."""

from __future__ import annotations

from contextlib import closing
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.app import create_app  # noqa: E402
from backend.config import Config  # noqa: E402
from backend.database import get_connection, init_db  # noqa: E402


def _build_test_config(
    db_path: Path,
    *,
    secret_key: str | None = "test-only-flask-secret-key-0123456789abcdef",
    session_cookie_secure: bool = False,
    auth_rate_limit: int = 20,
) -> type[Config]:
    class TestAuthConfig(Config):
        TESTING = True
        DATABASE_URL = None
        DATABASE_PATH = str(db_path)
        SECRET_KEY = secret_key
        SESSION_COOKIE_SECURE = session_cookie_secure
        AUTH_RATE_LIMIT_PER_MINUTE = auth_rate_limit

    return TestAuthConfig


class DatabaseSchemaTests(unittest.TestCase):
    """Verify SQLite schema creation, foreign keys, cascades, and idempotence."""

    def test_init_db_is_idempotent_and_enforces_cascade_and_uniques(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "nested" / "test_animatrix.db"
            initialized = init_db(db_path)
            self.assertTrue(initialized.exists())

            with closing(get_connection(db_path)) as conn:
                fk_status = conn.execute("PRAGMA foreign_keys;").fetchone()[0]
                self.assertEqual(fk_status, 1)

                cursor = conn.execute(
                    "INSERT INTO users (email, password_hash) VALUES (?, ?);",
                    ("sakura@example.com", "scrypt:hash"),
                )
                user_id = cursor.lastrowid
                conn.execute(
                    "INSERT INTO profiles (id, username, display_name, bio) VALUES (?, ?, ?, ?);",
                    (user_id, "sakura_fan", "Sakura Fan", None),
                )
                conn.commit()

            # Re-running init_db must preserve existing records without errors.
            init_db(db_path)

            with closing(get_connection(db_path)) as conn:
                user_count = conn.execute("SELECT COUNT(*) FROM users;").fetchone()[0]
                profile_count = conn.execute("SELECT COUNT(*) FROM profiles;").fetchone()[0]
                self.assertEqual(user_count, 1)
                self.assertEqual(profile_count, 1)

                # Orphan profile insert must fail due to foreign key enforcement.
                with self.assertRaises(sqlite3.IntegrityError):
                    conn.execute(
                        "INSERT INTO profiles (id, username, display_name) VALUES (?, ?, ?);",
                        (99999, "orphan_user", "Orphan"),
                    )

                # Duplicate email and username must fail unique constraints.
                with self.assertRaises(sqlite3.IntegrityError):
                    conn.execute(
                        "INSERT INTO users (email, password_hash) VALUES (?, ?);",
                        ("sakura@example.com", "another_hash"),
                    )
                conn.rollback()

                # Deleting user must cascade and remove its profile.
                conn.execute("DELETE FROM users WHERE id = ?;", (user_id,))
                conn.commit()
                remaining_profiles = conn.execute("SELECT COUNT(*) FROM profiles;").fetchone()[0]
                self.assertEqual(remaining_profiles, 0)


class AuthRoutesTests(unittest.TestCase):
    """Verify registration, login, session persistence, logout, CSRF, and config guards."""

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "auth_test.db"
        self.app = create_app(_build_test_config(self.db_path))
        self.client = self.app.test_client()

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def _get_csrf_token(self) -> str:
        resp = self.client.get("/api/auth/csrf")
        self.assertEqual(resp.status_code, 200)
        body = resp.get_json()
        self.assertTrue(body["ok"])
        token = body["data"]["csrfToken"]
        self.assertIsInstance(token, str)
        self.assertGreaterEqual(len(token), 16)
        return token

    def _register_sample_user(
        self,
        *,
        email: str = "  Gojo.Satoru@Example.COM ",
        password: str = "StrongPass123!",
        username: str = " Gojo_Satoru ",
        display_name: str = "  Satoru   Gojo ",
    ):
        csrf = self._get_csrf_token()
        return self.client.post(
            "/api/auth/register",
            headers={"X-CSRF-Token": csrf},
            json={
                "email": email,
                "password": password,
                "username": username,
                "displayName": display_name,
            },
        )

    def test_register_hashes_password_sets_session_cookie_and_persists_normalized_user(self):
        resp = self._register_sample_user()
        self.assertEqual(resp.status_code, 201)
        body = resp.get_json()
        self.assertTrue(body["ok"])
        user = body["data"]["user"]
        self.assertEqual(user["email"], "gojo.satoru@example.com")
        self.assertEqual(user["username"], "gojo_satoru")
        self.assertEqual(user["displayName"], "Satoru Gojo")
        self.assertNotIn("password_hash", user)
        self.assertNotIn("password", user)
        self.assertIn("csrfToken", body["data"])

        # Cookie security flags
        set_cookie_headers = resp.headers.getlist("Set-Cookie")
        self.assertTrue(any("HttpOnly" in header for header in set_cookie_headers))
        self.assertTrue(any("SameSite=Lax" in header for header in set_cookie_headers))

        # Password stored in SQLite must be hashed, never plaintext
        with closing(get_connection(self.db_path)) as conn:
            row = conn.execute(
                "SELECT email, password_hash FROM users WHERE id = ?;",
                (user["id"],),
            ).fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row["email"], "gojo.satoru@example.com")
            self.assertNotEqual(row["password_hash"], "StrongPass123!")
            self.assertNotIn("StrongPass123!", row["password_hash"])

        # Authenticated session works on GET /api/auth/me
        me_resp = self.client.get("/api/auth/me")
        self.assertEqual(me_resp.status_code, 200)
        me_body = me_resp.get_json()
        self.assertEqual(me_body["data"]["user"]["username"], "gojo_satoru")
        self.assertNotIn("password_hash", me_body["data"]["user"])

    def test_register_validation_and_duplicate_rejection(self):
        csrf = self._get_csrf_token()

        invalid_cases = [
            {
                "email": "not-an-email",
                "password": "StrongPass123!",
                "username": "valid_name",
                "displayName": "Valid",
            },
            {
                "email": "a@example.com",
                "password": "short",
                "username": "valid_name",
                "displayName": "Valid",
            },
            {
                "email": "a@example.com",
                "password": "StrongPass123!",
                "username": "ab",
                "displayName": "Valid",
            },
            {
                "email": "a@example.com",
                "password": "StrongPass123!",
                "username": "bad-name!",
                "displayName": "Valid",
            },
            {
                "email": "a@example.com",
                "password": "StrongPass123!",
                "username": "valid_name",
                "displayName": "   ",
            },
        ]
        for payload in invalid_cases:
            resp = self.client.post(
                "/api/auth/register",
                headers={"X-CSRF-Token": csrf},
                json=payload,
            )
            self.assertEqual(resp.status_code, 400)
            self.assertFalse(resp.get_json()["ok"])

        first = self._register_sample_user()
        self.assertEqual(first.status_code, 201)

        csrf_after = first.get_json()["data"]["csrfToken"]
        dup_email = self.client.post(
            "/api/auth/register",
            headers={"X-CSRF-Token": csrf_after},
            json={
                "email": "GOJO.SATORU@example.com",
                "password": "AnotherPassword1!",
                "username": "new_user",
                "displayName": "New User",
            },
        )
        self.assertEqual(dup_email.status_code, 409)
        self.assertEqual(dup_email.get_json()["error"]["code"], "EMAIL_TAKEN")

        dup_username = self.client.post(
            "/api/auth/register",
            headers={"X-CSRF-Token": csrf_after},
            json={
                "email": "other@example.com",
                "password": "AnotherPassword1!",
                "username": "GOJO_SATORU",
                "displayName": "Other User",
            },
        )
        self.assertEqual(dup_username.status_code, 409)
        self.assertEqual(dup_username.get_json()["error"]["code"], "USERNAME_TAKEN")

    def test_login_generic_errors_logout_and_me_unauthenticated(self):
        reg = self._register_sample_user()
        self.assertEqual(reg.status_code, 201)
        csrf_reg = reg.get_json()["data"]["csrfToken"]

        # Logout clears session
        logout_resp = self.client.post("/api/auth/logout", headers={"X-CSRF-Token": csrf_reg})
        self.assertEqual(logout_resp.status_code, 200)
        self.assertEqual(logout_resp.get_json()["data"]["loggedOut"], True)

        me_after_logout = self.client.get("/api/auth/me")
        self.assertEqual(me_after_logout.status_code, 401)
        self.assertEqual(me_after_logout.get_json()["error"]["code"], "UNAUTHENTICATED")

        # Unknown email and wrong password must yield identical generic message
        csrf_anon = self._get_csrf_token()
        wrong_email = self.client.post(
            "/api/auth/login",
            headers={"X-CSRF-Token": csrf_anon},
            json={"email": "missing@example.com", "password": "StrongPass123!"},
        )
        wrong_password = self.client.post(
            "/api/auth/login",
            headers={"X-CSRF-Token": csrf_anon},
            json={"email": "gojo.satoru@example.com", "password": "WrongPassword999"},
        )
        self.assertEqual(wrong_email.status_code, 401)
        self.assertEqual(wrong_password.status_code, 401)
        self.assertEqual(
            wrong_email.get_json()["error"]["message"],
            "Invalid email or password.",
        )
        self.assertEqual(
            wrong_email.get_json()["error"]["message"],
            wrong_password.get_json()["error"]["message"],
        )

        # Valid login rotates CSRF & restores session
        login_resp = self.client.post(
            "/api/auth/login",
            headers={"X-CSRF-Token": csrf_anon},
            json={"email": "  GOJO.SATORU@EXAMPLE.COM ", "password": "StrongPass123!"},
        )
        self.assertEqual(login_resp.status_code, 200)
        login_data = login_resp.get_json()["data"]
        self.assertEqual(login_data["user"]["username"], "gojo_satoru")
        self.assertNotEqual(login_data["csrfToken"], csrf_anon)
        self.assertNotIn("password_hash", login_data["user"])

        me_after_login = self.client.get("/api/auth/me")
        self.assertEqual(me_after_login.status_code, 200)

    def test_csrf_rejection_and_rate_limit(self):
        # Missing CSRF header rejected
        no_csrf = self.client.post(
            "/api/auth/login",
            json={"email": "x@example.com", "password": "StrongPass123!"},
        )
        self.assertEqual(no_csrf.status_code, 403)
        self.assertEqual(no_csrf.get_json()["error"]["code"], "CSRF_INVALID")

        # Invalid CSRF header rejected
        csrf = self._get_csrf_token()
        bad_csrf = self.client.post(
            "/api/auth/register",
            headers={"X-CSRF-Token": "forged-token-value"},
            json={
                "email": "x@example.com",
                "password": "StrongPass123!",
                "username": "user_x",
                "displayName": "User X",
            },
        )
        self.assertEqual(bad_csrf.status_code, 403)
        self.assertEqual(bad_csrf.get_json()["error"]["code"], "CSRF_INVALID")

        # Rate limit enforcement
        limited_app = create_app(_build_test_config(self.db_path, auth_rate_limit=2))
        limited_client = limited_app.test_client()
        limited_csrf = limited_client.get("/api/auth/csrf").get_json()["data"]["csrfToken"]

        for _ in range(2):
            resp = limited_client.post(
                "/api/auth/login",
                headers={"X-CSRF-Token": limited_csrf},
                json={"email": "nobody@example.com", "password": "StrongPass123!"},
            )
            self.assertEqual(resp.status_code, 401)

        blocked = limited_client.post(
            "/api/auth/login",
            headers={"X-CSRF-Token": limited_csrf},
            json={"email": "nobody@example.com", "password": "StrongPass123!"},
        )
        self.assertEqual(blocked.status_code, 429)
        self.assertEqual(blocked.get_json()["error"]["code"], "RATE_LIMITED")
        self.assertIn("Retry-After", blocked.headers)

    def test_missing_secret_key_blocks_auth_safely_without_breaking_health(self):
        unconfigured_app = create_app(
            _build_test_config(self.db_path, secret_key=None, session_cookie_secure=True)
        )
        self.assertTrue(unconfigured_app.config["SESSION_COOKIE_HTTPONLY"])
        self.assertEqual(unconfigured_app.config["SESSION_COOKIE_SAMESITE"], "Lax")
        self.assertTrue(unconfigured_app.config["SESSION_COOKIE_SECURE"])

        client = unconfigured_app.test_client()
        health = client.get("/api/health")
        self.assertEqual(health.status_code, 200)

        auth_me = client.get("/api/auth/me")
        self.assertEqual(auth_me.status_code, 503)
        self.assertEqual(auth_me.get_json()["error"]["code"], "AUTH_NOT_CONFIGURED")


if __name__ == "__main__":
    unittest.main()
