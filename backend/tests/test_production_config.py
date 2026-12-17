"""Tests for Stage 2.2 production configuration, WSGI app, and conditional ProxyFix."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from flask import jsonify, request
from werkzeug.middleware.proxy_fix import ProxyFix

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.app import create_app  # noqa: E402
from backend.config import Config, is_production_env  # noqa: E402


class TestProductionConfigAndProxyFix(unittest.TestCase):
    """Verify local vs production config validation and Render ProxyFix behavior."""

    def test_local_development_defaults_from_env(self):
        with patch.dict(
            os.environ,
            {
                "FLASK_ENV": "development",
                "FLASK_DEBUG": "true",
                "TRUST_PROXY_HEADERS": "false",
                "SESSION_COOKIE_SECURE": "false",
            },
            clear=True,
        ):
            cfg = Config.from_env()

        self.assertFalse(is_production_env(cfg.ENV_NAME))
        self.assertTrue(cfg.DEBUG)
        self.assertFalse(cfg.SESSION_COOKIE_SECURE)
        self.assertTrue(cfg.SESSION_COOKIE_HTTPONLY)
        self.assertEqual(cfg.SESSION_COOKIE_SAMESITE, "Lax")
        self.assertFalse(cfg.TRUST_PROXY_HEADERS)
        self.assertIsNone(cfg.SECRET_KEY)

        app = create_app(cfg)
        self.assertNotIsInstance(app.wsgi_app, ProxyFix)
        health = app.test_client().get("/api/health")
        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.get_json()["environment"], "development")

    def test_production_defaults_and_health_check(self):
        with patch.dict(
            os.environ,
            {
                "FLASK_ENV": "production",
                "FLASK_SECRET_KEY": "prod-unit-test-secret-key-placeholder-value",
                "TRUST_PROXY_HEADERS": "true",
            },
            clear=True,
        ):
            cfg = Config.from_env()

        self.assertTrue(is_production_env(cfg.ENV_NAME))
        self.assertFalse(cfg.DEBUG)
        self.assertTrue(cfg.SESSION_COOKIE_SECURE)
        self.assertTrue(cfg.SESSION_COOKIE_HTTPONLY)
        self.assertEqual(cfg.SESSION_COOKIE_SAMESITE, "Lax")
        self.assertTrue(cfg.TRUST_PROXY_HEADERS)

        app = create_app(cfg)
        self.assertIsInstance(app.wsgi_app, ProxyFix)
        self.assertEqual(app.wsgi_app.x_for, 1)
        self.assertEqual(app.wsgi_app.x_proto, 1)
        self.assertEqual(app.wsgi_app.x_host, 0)
        self.assertEqual(app.wsgi_app.x_port, 0)
        self.assertEqual(app.wsgi_app.x_prefix, 0)

        health = app.test_client().get("/api/health")
        self.assertEqual(health.status_code, 200)
        payload = health.get_json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["environment"], "production")

    def test_production_requires_secret_key_and_safe_flags(self):
        with patch.dict(os.environ, {"FLASK_ENV": "production"}, clear=True):
            with self.assertRaisesRegex(RuntimeError, "FLASK_SECRET_KEY"):
                create_app(Config.from_env())

        with patch.dict(
            os.environ,
            {
                "FLASK_ENV": "production",
                "FLASK_SECRET_KEY": "prod-unit-test-secret-key-placeholder-value",
                "FLASK_DEBUG": "true",
            },
            clear=True,
        ):
            with self.assertRaisesRegex(RuntimeError, "FLASK_DEBUG"):
                create_app(Config.from_env())

        with patch.dict(
            os.environ,
            {
                "FLASK_ENV": "production",
                "FLASK_SECRET_KEY": "prod-unit-test-secret-key-placeholder-value",
                "SESSION_COOKIE_SECURE": "false",
            },
            clear=True,
        ):
            with self.assertRaisesRegex(RuntimeError, "SESSION_COOKIE_SECURE"):
                create_app(Config.from_env())

        class BadHttpOnlyConfig(Config):
            ENV_NAME = "production"
            DEBUG = False
            DATABASE_URL = None
            SECRET_KEY = "prod-unit-test-secret-key-placeholder-value"
            SESSION_COOKIE_SECURE = True
            SESSION_COOKIE_HTTPONLY = False

        with self.assertRaisesRegex(RuntimeError, "SESSION_COOKIE_HTTPONLY"):
            create_app(BadHttpOnlyConfig)

        class BadSameSiteConfig(Config):
            ENV_NAME = "production"
            DEBUG = False
            DATABASE_URL = None
            SECRET_KEY = "prod-unit-test-secret-key-placeholder-value"
            SESSION_COOKIE_SECURE = True
            SESSION_COOKIE_SAMESITE = "None"

        with self.assertRaisesRegex(RuntimeError, "SESSION_COOKIE_SAMESITE"):
            create_app(BadSameSiteConfig)

    def test_proxy_fix_disabled_unless_production_and_explicitly_enabled(self):
        with patch.dict(
            os.environ,
            {
                "FLASK_ENV": "development",
                "TRUST_PROXY_HEADERS": "true",
            },
            clear=True,
        ):
            dev_app = create_app(Config.from_env())

        self.assertNotIsInstance(dev_app.wsgi_app, ProxyFix)

        with patch.dict(
            os.environ,
            {
                "FLASK_ENV": "production",
                "FLASK_SECRET_KEY": "prod-unit-test-secret-key-placeholder-value",
                "TRUST_PROXY_HEADERS": "false",
            },
            clear=True,
        ):
            prod_no_proxy_app = create_app(Config.from_env())

        self.assertNotIsInstance(prod_no_proxy_app.wsgi_app, ProxyFix)

    def test_proxy_fix_extracts_rightmost_client_ip_and_ignores_host_port_prefix(self):
        with patch.dict(
            os.environ,
            {
                "FLASK_ENV": "production",
                "FLASK_SECRET_KEY": "prod-unit-test-secret-key-placeholder-value",
                "TRUST_PROXY_HEADERS": "true",
            },
            clear=True,
        ):
            app = create_app(Config.from_env())

        @app.get("/_test/proxy-echo")
        def _proxy_echo():
            return jsonify(
                {
                    "remoteAddr": request.remote_addr,
                    "scheme": request.scheme,
                    "host": request.host,
                    "scriptRoot": request.script_root,
                }
            )

        client = app.test_client()
        resp = client.get(
            "/_test/proxy-echo",
            environ_base={"REMOTE_ADDR": "10.0.0.5"},
            headers={
                "Host": "animatrix.onrender.com",
                "X-Forwarded-For": "198.51.100.1, 203.0.113.42",
                "X-Forwarded-Proto": "https",
                "X-Forwarded-Host": "evil.example",
                "X-Forwarded-Port": "9999",
                "X-Forwarded-Prefix": "/hijack",
            },
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertEqual(data["remoteAddr"], "203.0.113.42")
        self.assertEqual(data["scheme"], "https")
        self.assertEqual(data["host"], "animatrix.onrender.com")
        self.assertEqual(data["scriptRoot"], "")

    def test_rate_limiter_uses_proxied_client_ip_in_production(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "rate_limit_test.db"
            with patch.dict(
                os.environ,
                {
                    "FLASK_ENV": "production",
                    "FLASK_SECRET_KEY": "prod-unit-test-secret-key-placeholder-value",
                    "TRUST_PROXY_HEADERS": "true",
                    "DATABASE_PATH": str(db_path),
                    "AUTH_RATE_LIMIT_PER_MINUTE": "1",
                },
                clear=True,
            ):
                app = create_app(Config.from_env())

            client = app.test_client()
            csrf_resp = client.get(
                "/api/auth/csrf",
                base_url="https://animatrix.onrender.com",
                environ_base={"REMOTE_ADDR": "10.0.0.1"},
                headers={
                    "X-Forwarded-For": "203.0.113.10",
                    "X-Forwarded-Proto": "https",
                },
            )
            self.assertEqual(csrf_resp.status_code, 200)
            csrf_token = csrf_resp.get_json()["data"]["csrfToken"]

            # First login attempt from client A (through Render proxy 10.0.0.1) passes limiter (401 invalid creds)
            first = client.post(
                "/api/auth/login",
                base_url="https://animatrix.onrender.com",
                environ_base={"REMOTE_ADDR": "10.0.0.1"},
                headers={
                    "X-CSRF-Token": csrf_token,
                    "X-Forwarded-For": "203.0.113.10",
                    "X-Forwarded-Proto": "https",
                },
                json={"email": "nobody@example.com", "password": "wrong-password"},
            )
            self.assertEqual(first.status_code, 401)

            # Second login attempt from same client A hits per-IP rate limit (429)
            second = client.post(
                "/api/auth/login",
                base_url="https://animatrix.onrender.com",
                environ_base={"REMOTE_ADDR": "10.0.0.2"},
                headers={
                    "X-CSRF-Token": csrf_token,
                    "X-Forwarded-For": "203.0.113.10",
                    "X-Forwarded-Proto": "https",
                },
                json={"email": "nobody@example.com", "password": "wrong-password"},
            )
            self.assertEqual(second.status_code, 429)

            # Different client B behind same Render proxy is not blocked by client A's bucket
            other_client = client.post(
                "/api/auth/login",
                base_url="https://animatrix.onrender.com",
                environ_base={"REMOTE_ADDR": "10.0.0.1"},
                headers={
                    "X-CSRF-Token": csrf_token,
                    "X-Forwarded-For": "203.0.113.99",
                    "X-Forwarded-Proto": "https",
                },
                json={"email": "nobody@example.com", "password": "wrong-password"},
            )
            self.assertEqual(other_client.status_code, 401)


if __name__ == "__main__":
    unittest.main()
