"""Unit tests for Stage 2.3 dual-backend database foundation (SQLite + mocked Neon PostgreSQL)."""

from __future__ import annotations

from datetime import datetime, timezone
import os
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.app import create_app  # noqa: E402
from backend.config import Config  # noqa: E402
from backend.database.connection import (  # noqa: E402
    POSTGRES_SCHEMA_PATH,
    SCHEMA_PATH,
    CompatRow,
    DatabaseConfigError,
    DatabaseConnectionError,
    DatabaseManager,
    _split_sql_statements,
    _translate_qmark_to_percent,
    parse_database_url,
    redact_database_url,
)


class _FakeTransactionCtx:
    def __init__(self, conn: "_FakeRawPgConnection") -> None:
        self.conn = conn

    def __enter__(self):
        self.conn.begin_count += 1
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            self.conn.commit_count += 1
        else:
            self.conn.rollback_count += 1
        return False


class _FakeCursor:
    def __init__(self, rows: list[dict] | None = None, rowcount: int = 1) -> None:
        self._rows = list(rows or [])
        self.rowcount = rowcount

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)

    def fetchmany(self, size: int = 1):
        return self._rows[:size]


class _FakeRawPgConnection:
    def __init__(self, *, rows_by_sql: list[dict] | None = None) -> None:
        self.autocommit = False
        self.executed: list[tuple[str, tuple]] = []
        self.begin_count = 0
        self.commit_count = 0
        self.rollback_count = 0
        self._rows = rows_by_sql or []

    def transaction(self):
        return _FakeTransactionCtx(self)

    def execute(self, sql: str, params: tuple = ()):
        self.executed.append((sql, params))
        return _FakeCursor(self._rows)

    def commit(self) -> None:
        self.commit_count += 1

    def rollback(self) -> None:
        self.rollback_count += 1


class _FakePoolConnCtx:
    def __init__(self, pool: "_FakeConnectionPool") -> None:
        self.pool = pool
        self.entered = False
        self.exited = False

    def __enter__(self):
        self.entered = True
        self.pool.active_checkouts += 1
        return self.pool.raw_conn

    def __exit__(self, exc_type, exc, tb):
        self.exited = True
        self.pool.active_checkouts -= 1
        self.pool.released_count += 1
        return False


class _FakeConnectionPool:
    check_connection = staticmethod(lambda conn: None)

    def __init__(self, **kwargs) -> None:
        self.init_kwargs = kwargs
        self.raw_conn = _FakeRawPgConnection(
            rows_by_sql=[
                {
                    "id": 7,
                    "cnt": 3,
                    "created_at": datetime(2026, 12, 17, 10, 30, 0, tzinfo=timezone.utc),
                }
            ]
        )
        self.active_checkouts = 0
        self.released_count = 0
        self.closed = False

    def connection(self):
        return _FakePoolConnCtx(self)

    def close(self) -> None:
        self.closed = True


class TestDualBackendDatabaseFoundation(unittest.TestCase):
    """Verify SQLite preservation, Postgres URL parsing, pool mocking, and schema parity."""

    def test_default_sqlite_backend_selection_and_behavior(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "local.db"
            mgr = DatabaseManager(db_path, database_url="   ")
            self.assertEqual(mgr.backend, "sqlite")
            self.assertIsNone(mgr.database_url)

            with mgr.transaction() as conn:
                conn.execute(
                    "INSERT INTO users (email, password_hash) VALUES (?, ?);",
                    ("miku@example.com", "scrypt:test"),
                )
            with mgr.connection() as conn:
                count = conn.execute("SELECT COUNT(*) FROM users;").fetchone()[0]
                self.assertEqual(count, 1)

    def test_postgresql_url_selection_and_normalization(self):
        normalized = parse_database_url(
            "postgres://neondb_owner:supersecretpw@ep-cool-sky-123456-pooler.ap-southeast-1.aws.neon.tech/neondb"
        )
        self.assertTrue(normalized.startswith("postgresql://"))
        self.assertIn("sslmode=require", normalized)

        redacted = redact_database_url(normalized)
        self.assertNotIn("supersecretpw", redacted)
        self.assertNotIn("neondb_owner", redacted)
        self.assertIn("***:***@", redacted)
        self.assertIn("ep-cool-sky-123456-pooler.ap-southeast-1.aws.neon.tech/neondb", redacted)

        mgr = DatabaseManager(database_url=normalized)
        self.assertEqual(mgr.backend, "postgres")
        self.assertIsNone(mgr.db_path)

    def test_invalid_database_urls_fail_clearly_without_exposing_secrets(self):
        invalid_urls = [
            "",
            "   ",
            "sqlite:///instance/animatrix.db",
            "mysql://user:secretpass@localhost:3306/animatrix",
            "https://user:secretpass@example.com/db",
            "postgresql://user:secretpass@localhost/",
            "postgresql://user:secretpass@/animatrix",
            "postgresql://user:secretpass@host with spaces/db",
        ]
        for bad_url in invalid_urls:
            with self.assertRaises(DatabaseConfigError) as ctx:
                parse_database_url(bad_url)
            self.assertNotIn("secretpass", str(ctx.exception))

        with self.assertRaises(DatabaseConfigError):
            DatabaseManager(database_url="mysql://user:secretpass@db.example/app")

        with self.assertRaises(DatabaseConfigError):
            DatabaseManager(db_path=None, database_url=None)

    def test_postgres_pool_lifecycle_transactions_and_compat_row(self):
        fake_pools: list[_FakeConnectionPool] = []

        def _pool_factory(**kwargs):
            pool = _FakeConnectionPool(**kwargs)
            fake_pools.append(pool)
            return pool

        fake_pool_cls = MagicMock(side_effect=_pool_factory)
        fake_pool_cls.check_connection = _FakeConnectionPool.check_connection
        fake_dict_row = object()

        pg_url = "postgresql://neon_user:very-secret-pw@ep-test.neon.tech/animatrix?sslmode=require"
        mgr = DatabaseManager(database_url=pg_url)

        with patch(
            "backend.database.connection._import_psycopg",
            return_value=(MagicMock(), fake_dict_row, fake_pool_cls),
        ):
            # Transaction commits and runs schema initialization exactly once
            with mgr.transaction() as conn:
                cur = conn.execute(
                    "SELECT id, COUNT(*) AS cnt, created_at FROM users WHERE id = ?;",
                    (7,),
                )
                row = cur.fetchone()
                self.assertIsInstance(row, CompatRow)
                self.assertEqual(row["id"], 7)
                self.assertEqual(row[0], 7)
                self.assertEqual(row["cnt"], 3)
                self.assertEqual(row["created_at"], "2026-12-17 10:30:00")

            self.assertEqual(len(fake_pools), 1)
            pool = fake_pools[0]
            self.assertEqual(pool.init_kwargs["min_size"], 0)
            self.assertEqual(pool.init_kwargs["max_size"], 4)
            self.assertEqual(pool.init_kwargs["kwargs"]["row_factory"], fake_dict_row)
            self.assertEqual(pool.init_kwargs["kwargs"]["connect_timeout"], 10)
            self.assertIs(pool.init_kwargs["check"], _FakeConnectionPool.check_connection)
            self.assertEqual(pool.active_checkouts, 0)

            # Second read connection reuses same pool and translates '?' -> '%s'
            with mgr.connection() as conn:
                conn.execute("SELECT id FROM posts WHERE title = '?' AND author_id = ?;", (1,))

            self.assertEqual(len(fake_pools), 1)
            last_sql, last_params = pool.raw_conn.executed[-1]
            self.assertEqual(last_sql, "SELECT id FROM posts WHERE title = '?' AND author_id = %s;")
            self.assertEqual(last_params, (1,))
            self.assertEqual(pool.active_checkouts, 0)

            # Exception inside transaction triggers rollback and releases connection
            rollbacks_before = pool.raw_conn.rollback_count
            with self.assertRaises(RuntimeError):
                with mgr.transaction() as conn:
                    conn.execute("DELETE FROM posts WHERE id = ?;", (9,))
                    raise RuntimeError("boom")
            self.assertEqual(pool.raw_conn.rollback_count, rollbacks_before + 1)
            self.assertEqual(pool.active_checkouts, 0)

            mgr.close()
            self.assertTrue(pool.closed)
            self.assertIsNone(mgr._pool)

    def test_no_silent_fallback_to_sqlite_when_postgres_fails(self):
        fake_pool_cls = MagicMock(side_effect=OSError("connection refused for secretpass"))
        fake_pool_cls.check_connection = _FakeConnectionPool.check_connection

        with tempfile.TemporaryDirectory() as tmpdir:
            sqlite_path = Path(tmpdir) / "must_not_be_created.db"
            mgr = DatabaseManager(
                db_path=sqlite_path,
                database_url="postgresql://neon_user:topsecret99@ep-down.neon.tech/animatrix",
            )
            self.assertEqual(mgr.backend, "postgres")

            with patch(
                "backend.database.connection._import_psycopg",
                return_value=(MagicMock(), object(), fake_pool_cls),
            ):
                with self.assertRaises(DatabaseConnectionError) as ctx:
                    mgr.ensure_initialized()

            self.assertNotIn("topsecret99", str(ctx.exception))
            self.assertFalse(sqlite_path.exists())

    def test_postgres_schema_parity_and_sql_helpers(self):
        pg_sql = POSTGRES_SCHEMA_PATH.read_text(encoding="utf-8")
        sqlite_sql = SCHEMA_PATH.read_text(encoding="utf-8")

        self.assertNotIn("AUTOINCREMENT", pg_sql.upper())
        self.assertIn("GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY", pg_sql)
        self.assertIn("AUTOINCREMENT", sqlite_sql.upper())

        statements = _split_sql_statements(pg_sql)
        created_tables = re.findall(r"CREATE TABLE IF NOT EXISTS\s+(\w+)", pg_sql)
        created_indexes = re.findall(r"CREATE INDEX IF NOT EXISTS\s+(\w+)", pg_sql)

        self.assertEqual(
            created_tables,
            ["users", "profiles", "posts", "reviews", "comments", "reactions", "library_entries"],
        )
        self.assertEqual(len(created_indexes), 16)
        self.assertEqual(len(statements), len(created_tables) + len(created_indexes))

        translated = _translate_qmark_to_percent(
            "SELECT * FROM posts WHERE body LIKE '%50%' AND title = '?' AND author_id = ?;"
        )
        self.assertEqual(
            translated,
            "SELECT * FROM posts WHERE body LIKE '%%50%%' AND title = '?' AND author_id = %s;",
        )

    def test_app_initialization_selects_backend_from_config(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            sqlite_path = Path(tmpdir) / "app_sqlite.db"
            with patch.dict(
                os.environ,
                {
                    "FLASK_ENV": "development",
                    "DATABASE_PATH": str(sqlite_path),
                    "DATABASE_URL": "",
                },
                clear=True,
            ):
                sqlite_app = create_app(Config.from_env())
            self.assertEqual(sqlite_app.extensions["db_manager"].backend, "sqlite")

            with patch.dict(
                os.environ,
                {
                    "FLASK_ENV": "production",
                    "FLASK_SECRET_KEY": "prod-unit-test-secret-key-placeholder-value",
                    "SESSION_COOKIE_SECURE": "true",
                    "DATABASE_URL": "postgresql://u:p@ep-app.neon.tech/animatrix",
                },
                clear=True,
            ):
                pg_app = create_app(Config.from_env())
            self.assertEqual(pg_app.extensions["db_manager"].backend, "postgres")
            self.assertFalse(sqlite_path.exists())

            with patch.dict(
                os.environ,
                {
                    "FLASK_ENV": "development",
                    "DATABASE_URL": "mysql://u:p@bad-host/animatrix",
                },
                clear=True,
            ):
                with self.assertRaises(DatabaseConfigError):
                    create_app(Config.from_env())

    def test_testing_configs_are_isolated_from_inherited_env_database_url(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            sqlite_path = Path(tmpdir) / "isolated_sqlite.db"
            pg_env_url = "postgresql://u:p@ep-env-only.neon.tech/animatrix"

            with patch.object(Config, "DATABASE_URL", pg_env_url):
                # Subclass without explicit DATABASE_URL stays on SQLite when TESTING=True
                class InheritedTestConfig(Config):
                    TESTING = True
                    DATABASE_PATH = str(sqlite_path)

                inherited_app = create_app(InheritedTestConfig)
                self.assertEqual(inherited_app.extensions["db_manager"].backend, "sqlite")
                self.assertIsNone(inherited_app.config["DATABASE_URL"])

                # Subclass explicitly declaring DATABASE_URL=None stays on SQLite
                class ExplicitSqliteTestConfig(Config):
                    TESTING = True
                    DATABASE_URL = None
                    DATABASE_PATH = str(sqlite_path)

                explicit_sqlite_app = create_app(ExplicitSqliteTestConfig)
                self.assertEqual(explicit_sqlite_app.extensions["db_manager"].backend, "sqlite")

                # Subclass explicitly declaring a PostgreSQL DATABASE_URL intentionally uses postgres
                class IntentionalPgTestConfig(Config):
                    TESTING = True
                    DATABASE_URL = pg_env_url

                intentional_pg_app = create_app(IntentionalPgTestConfig)
                self.assertEqual(intentional_pg_app.extensions["db_manager"].backend, "postgres")


if __name__ == "__main__":
    unittest.main()
