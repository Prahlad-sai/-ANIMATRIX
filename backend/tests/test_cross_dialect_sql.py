"""Tests for Stage 2.4 cross-dialect SQL compatibility and Stage 2.3 connection fixes."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch
import weakref

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.database.connection import (  # noqa: E402
    CompatRow,
    DatabaseManager,
    PostgresConnectionWrapper,
    _close_manager_from_ref,
    _translate_qmark_to_percent,
    get_integrity_error_types,
)
from backend.services.auth_service import AuthConflictError, AuthService  # noqa: E402
from backend.services.community_service import (  # noqa: E402
    CommunityConflictError,
    CommunityService,
)
from backend.services.library_service import LibraryService  # noqa: E402


class _FakePgIntegrityError(Exception):
    def __init__(self, message: str, *, pgcode: str = "23505", constraint_name: str = "") -> None:
        super().__init__(message)
        self.pgcode = pgcode
        self.diag = MagicMock(constraint_name=constraint_name)


class _FakePgUniqueViolation(_FakePgIntegrityError):
    pass


class _FakePgErrorsMod:
    IntegrityError = _FakePgIntegrityError
    UniqueViolation = _FakePgUniqueViolation


class _FakePgCursor:
    def __init__(self, rows: list[dict] | None = None, rowcount: int = 1) -> None:
        self._rows = list(rows or [])
        self.rowcount = rowcount

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)

    def fetchmany(self, size: int = 1):
        return self._rows[:size]


class _FakePgTx:
    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class _ScriptedRawPgConnection:
    def __init__(self, responder) -> None:
        self.autocommit = False
        self.executed: list[tuple[str, tuple]] = []
        self._responder = responder

    def transaction(self):
        return _FakePgTx()

    def execute(self, sql: str, params: tuple = ()):
        self.executed.append((sql, params))
        return self._responder(sql, params)

    def commit(self) -> None:
        pass

    def rollback(self) -> None:
        pass


class _ScriptedPgPool:
    check_connection = staticmethod(lambda conn: None)

    def __init__(self, raw_conn: _ScriptedRawPgConnection) -> None:
        self.raw_conn = raw_conn
        self.closed = False

    class _Ctx:
        def __init__(self, raw_conn):
            self.raw_conn = raw_conn

        def __enter__(self):
            return self.raw_conn

        def __exit__(self, exc_type, exc, tb):
            return False

    def connection(self):
        return self._Ctx(self.raw_conn)

    def close(self) -> None:
        self.closed = True


class TestCrossDialectSqlAndFixes(unittest.TestCase):
    """Verify Stage 2.4 cross-dialect SQL, error mapping, and connection fixes."""

    def test_translate_qmark_escapes_literal_percent_and_wrapper_handles_empty_params(self):
        sql = (
            "SELECT '50%' AS pct, \"col%\" FROM t -- comment 100% ?\n"
            "/* block 25% ? */ WHERE note LIKE ? AND tag = '?';"
        )
        translated = _translate_qmark_to_percent(sql)
        self.assertEqual(
            translated,
            "SELECT '50%%' AS pct, \"col%%\" FROM t -- comment 100%% ?\n"
            "/* block 25%% ? */ WHERE note LIKE %s AND tag = '?';",
        )

        raw = _ScriptedRawPgConnection(lambda s, p: _FakePgCursor([{"pct": "50%"}]))
        wrapper = PostgresConnectionWrapper(raw)
        wrapper.execute("SELECT '50%';")
        wrapper.execute("SELECT '50%';", None)
        wrapper.execute("SELECT '50%';", [])
        self.assertEqual(
            raw.executed,
            [
                ("SELECT '50%%';", ()),
                ("SELECT '50%%';", ()),
                ("SELECT '50%%';", ()),
            ],
        )

    def test_compat_row_rejects_boolean_indexing(self):
        row = CompatRow(
            {
                "id": 12,
                "title": "Frieren",
                "created_at": datetime(2026, 12, 17, 12, 0, 0, tzinfo=timezone.utc),
            }
        )
        self.assertEqual(row[0], 12)
        self.assertEqual(row["id"], 12)
        self.assertEqual(row["created_at"], "2026-12-17 12:00:00")
        with self.assertRaises(KeyError):
            _ = row[True]
        with self.assertRaises(KeyError):
            _ = row[False]

    def test_pool_shutdown_atexit_hook_and_weakref_cleanup(self):
        fake_pool = _ScriptedPgPool(_ScriptedRawPgConnection(lambda s, p: _FakePgCursor()))
        pool_cls = MagicMock(return_value=fake_pool)
        pool_cls.check_connection = _ScriptedPgPool.check_connection

        mgr = DatabaseManager(database_url="postgresql://u:p@ep-test.neon.tech/animatrix")
        with (
            patch(
                "backend.database.connection._import_psycopg",
                return_value=(MagicMock(), object(), pool_cls),
            ),
            patch("backend.database.connection.atexit.register") as mock_atexit,
        ):
            pool = mgr._get_pool()
            self.assertIs(pool, fake_pool)
            self.assertEqual(mock_atexit.call_count, 1)
            hook_fn, hook_arg = mock_atexit.call_args[0]
            self.assertIs(hook_fn, _close_manager_from_ref)
            self.assertIsInstance(hook_arg, weakref.ReferenceType)

            # Invoking shutdown callback closes the pool once
            hook_fn(hook_arg)
            self.assertTrue(fake_pool.closed)
            self.assertIsNone(mgr._pool)

            # Dead weakref is a safe no-op
            dead_ref = weakref.ref(DatabaseManager(database_url="postgresql://u:p@ep-test.neon.tech/animatrix"))
            _close_manager_from_ref(dead_ref)

    def test_sqlite_insert_returning_popular_sorting_title_sorting_and_duplicates(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "stage24.db"
            mgr = DatabaseManager(db_path)
            auth = AuthService(mgr)

            anilist = MagicMock()
            anilist.get_anime_by_id.side_effect = lambda aid: {
                "anime": {
                    "id": aid,
                    "title": {
                        101: "attack on titan",
                        102: "Bleach",
                        103: "clannad",
                        104: "Code Geass",
                    }[aid],
                    "posterUrl": f"https://img.example/{aid}.jpg",
                    "episodes": 24,
                }
            }

            community = CommunityService(mgr, anilist)
            library = LibraryService(mgr, anilist)

            user_a = auth.register_user(
                email="a@example.com",
                password="Password123!",
                username="alpha_user",
                display_name="Alpha",
            )
            user_b = auth.register_user(
                email="b@example.com",
                password="Password123!",
                username="beta_user",
                display_name="Beta",
            )
            self.assertGreater(user_b["id"], user_a["id"])

            with self.assertRaises(AuthConflictError) as dup_email:
                auth.register_user(
                    email="a@example.com",
                    password="Password123!",
                    username="unique_user",
                    display_name="Dup",
                )
            self.assertEqual(dup_email.exception.code, "EMAIL_TAKEN")

            # Library case-insensitive title sorting
            for aid in (104, 102, 103, 101):
                library.upsert_entry(user_a["id"], aid, {"status": "watching"})
            listed = library.list_library(user_a["id"], sort="title")
            self.assertEqual(
                [item["anime"]["title"] for item in listed["items"]],
                ["attack on titan", "Bleach", "clannad", "Code Geass"],
            )

            # Community INSERT RETURNING id + popular sorting for posts & reviews + duplicate review/reaction
            post1 = community.create_post(
                user_a["id"],
                category="discussion",
                title="First Post",
                body="Quiet post",
            )
            post2 = community.create_post(
                user_a["id"],
                category="discussion",
                title="Second Post",
                body="Popular post",
            )
            c1 = community.create_comment(
                user_b["id"],
                target_type="post",
                target_id=post2["id"],
                body="Nice thread!",
            )
            self.assertGreater(c1["id"], 0)
            r_on = community.toggle_reaction(
                user_b["id"],
                target_type="post",
                target_id=post2["id"],
                reaction_type="sakura",
            )
            self.assertTrue(r_on["active"])
            r_off = community.toggle_reaction(
                user_b["id"],
                target_type="post",
                target_id=post2["id"],
                reaction_type="sakura",
            )
            self.assertFalse(r_off["active"])
            community.toggle_reaction(
                user_a["id"],
                target_type="post",
                target_id=post2["id"],
                reaction_type="like",
            )

            popular_posts = community.list_posts(sort="popular")
            self.assertEqual([p["id"] for p in popular_posts["items"]], [post2["id"], post1["id"]])

            rev1 = community.create_review(
                user_a["id"],
                anilist_id=101,
                rating=8,
                title="Review One",
                body="Good show.",
            )
            rev2 = community.create_review(
                user_b["id"],
                anilist_id=101,
                rating=9,
                title="Review Two",
                body="Great show!",
            )
            community.create_comment(
                user_a["id"],
                target_type="review",
                target_id=rev2["id"],
                body="Agreed",
            )
            popular_reviews = community.list_reviews(sort="popular")
            self.assertEqual([r["id"] for r in popular_reviews["items"]], [rev2["id"], rev1["id"]])

            with self.assertRaises(CommunityConflictError) as dup_rev:
                community.create_review(
                    user_a["id"],
                    anilist_id=101,
                    rating=7,
                    title="Duplicate",
                    body="Should fail",
                )
            self.assertEqual(dup_rev.exception.code, "REVIEW_ALREADY_EXISTS")

    def test_postgres_insert_returning_and_integrity_error_mapping(self):
        now_utc = datetime(2026, 12, 17, 12, 0, 0, tzinfo=timezone.utc)

        def responder(sql: str, params: tuple):
            if "SELECT id FROM users WHERE email =" in sql:
                return _FakePgCursor([])
            if "SELECT id FROM profiles WHERE username =" in sql:
                return _FakePgCursor([])
            if "INSERT INTO users" in sql:
                return _FakePgCursor([{"id": 42}])
            if "INSERT INTO profiles" in sql:
                return _FakePgCursor([], rowcount=1)
            if "FROM users u" in sql and "JOIN profiles p" in sql:
                return _FakePgCursor(
                    [
                        {
                            "id": 42,
                            "email": "pg@example.com",
                            "username": "pg_user",
                            "display_name": "PG User",
                            "bio": None,
                            "created_at": now_utc,
                            "updated_at": now_utc,
                        }
                    ]
                )
            if "SELECT id FROM users WHERE id =" in sql:
                return _FakePgCursor([{"id": 42}])
            if "INSERT INTO posts" in sql:
                return _FakePgCursor([{"id": 88}])
            if "FROM posts p" in sql and "WHERE p.id =" in sql:
                return _FakePgCursor(
                    [
                        {
                            "id": 88,
                            "author_id": 42,
                            "author_username": "pg_user",
                            "author_display_name": "PG User",
                            "anilist_id": None,
                            "anime_title_snapshot": None,
                            "anime_poster_snapshot": None,
                            "category": "discussion",
                            "title": "PG Post",
                            "body": "Body",
                            "spoiler": 0,
                            "created_at": now_utc,
                            "updated_at": now_utc,
                        }
                    ]
                )
            if "FROM reactions" in sql or "FROM comments" in sql:
                return _FakePgCursor([])
            return _FakePgCursor([])

        raw = _ScriptedRawPgConnection(responder)
        pool = _ScriptedPgPool(raw)
        pool_cls = MagicMock(return_value=pool)
        pool_cls.check_connection = _ScriptedPgPool.check_connection

        mgr = DatabaseManager(database_url="postgresql://u:p@ep-test.neon.tech/animatrix")
        mgr._initialized = True  # skip DDL script execution in this unit mock
        auth = AuthService(mgr)
        community = CommunityService(mgr, MagicMock())

        with patch(
            "backend.database.connection._import_psycopg",
            return_value=(MagicMock(), object(), pool_cls),
        ):
            created_user = auth.register_user(
                email="pg@example.com",
                password="Password123!",
                username="pg_user",
                display_name="PG User",
            )
            self.assertEqual(created_user["id"], 42)
            user_inserts = [s for s, _ in raw.executed if "INSERT INTO users" in s]
            self.assertTrue(user_inserts and "RETURNING id" in user_inserts[0])

            created_post = community.create_post(
                42,
                category="discussion",
                title="PG Post",
                body="Body",
            )
            self.assertEqual(created_post["id"], 88)
            post_inserts = [s for s, _ in raw.executed if "INSERT INTO posts" in s]
            self.assertTrue(post_inserts and "RETURNING id" in post_inserts[0])

        # Verify dynamic Psycopg IntegrityError mapping without eager psycopg install
        with patch(
            "backend.database.connection._import_psycopg_errors",
            return_value=_FakePgErrorsMod,
        ):
            err_types = get_integrity_error_types()
            self.assertIn(_FakePgIntegrityError, err_types)
            self.assertIn(sqlite3.IntegrityError, err_types)

            def dup_email_responder(sql: str, params: tuple):
                if "SELECT id FROM users WHERE email =" in sql or "SELECT id FROM profiles" in sql:
                    return _FakePgCursor([])
                if "INSERT INTO users" in sql:
                    raise _FakePgUniqueViolation(
                        'duplicate key value violates unique constraint "users_email_key"',
                        pgcode="23505",
                        constraint_name="users_email_key",
                    )
                return _FakePgCursor([])

            dup_mgr = DatabaseManager(database_url="postgresql://u:p@ep-test.neon.tech/animatrix")
            dup_mgr._initialized = True
            dup_pool = _ScriptedPgPool(_ScriptedRawPgConnection(dup_email_responder))
            with patch(
                "backend.database.connection._import_psycopg",
                return_value=(MagicMock(), object(), MagicMock(return_value=dup_pool, check_connection=lambda c: None)),
            ):
                with self.assertRaises(AuthConflictError) as ctx:
                    AuthService(dup_mgr).register_user(
                        email="pg@example.com",
                        password="Password123!",
                        username="pg_user",
                        display_name="PG User",
                    )
                self.assertEqual(ctx.exception.code, "EMAIL_TAKEN")

            # Non-unique IntegrityError (e.g. CHECK/NOT NULL 23514) must not be swallowed
            def check_fail_responder(sql: str, params: tuple):
                if "SELECT id FROM users WHERE email =" in sql or "SELECT id FROM profiles" in sql:
                    return _FakePgCursor([])
                if "INSERT INTO users" in sql:
                    raise _FakePgIntegrityError(
                        "new row violates check constraint",
                        pgcode="23514",
                        constraint_name="users_check",
                    )
                return _FakePgCursor([])

            chk_mgr = DatabaseManager(database_url="postgresql://u:p@ep-test.neon.tech/animatrix")
            chk_mgr._initialized = True
            chk_pool = _ScriptedPgPool(_ScriptedRawPgConnection(check_fail_responder))
            with patch(
                "backend.database.connection._import_psycopg",
                return_value=(MagicMock(), object(), MagicMock(return_value=chk_pool, check_connection=lambda c: None)),
            ):
                with self.assertRaises(_FakePgIntegrityError):
                    AuthService(chk_mgr).register_user(
                        email="pg2@example.com",
                        password="Password123!",
                        username="pg_user2",
                        display_name="PG User 2",
                    )


if __name__ == "__main__":
    unittest.main()
