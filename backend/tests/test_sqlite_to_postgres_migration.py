"""Offline unit tests for Stage 2.5.2 SQLite-to-PostgreSQL migration tool."""

from __future__ import annotations

from contextlib import closing, redirect_stderr, redirect_stdout
from datetime import datetime, timezone
import hashlib
import io
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.database.connection import DatabaseConfigError, DatabaseConnectionError  # noqa: E402
from backend.database.migrate_sqlite_to_postgres import (  # noqa: E402
    IDENTITY_TABLES,
    MIGRATION_TABLES,
    TABLE_COLUMNS,
    MigrationError,
    _open_sqlite_readonly,
    create_verified_sqlite_backup,
    export_sqlite_data,
    main as migration_main,
    parse_sqlite_utc_timestamp,
    run_migration,
    sort_comments_topologically,
)
from backend.database.connection import init_db  # noqa: E402


class _FakePgTransaction:
    def __init__(self, pg_conn: "_StatefulFakePgConnection") -> None:
        self.pg_conn = pg_conn
        self._snapshot: dict | None = None

    def __enter__(self):
        self._snapshot = self.pg_conn.snapshot()
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is not None:
            assert self._snapshot is not None
            self.pg_conn.restore(self._snapshot)
        return False


class _FakePgCursor:
    def __init__(self, rows: list[dict] | None = None) -> None:
        self._rows = list(rows or [])

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)


class _StatefulFakePgConnection:
    """In-memory transactional fake PostgreSQL engine modeling tables and identity restarts."""

    def __init__(
        self,
        *,
        preseeded_schema: bool = False,
        incompatible_schema: bool = False,
        partial_schema: bool = False,
        fail_on_table: str | None = None,
        tamper_count_on: str | None = None,
        tamper_seq_is_called_on: str | None = None,
    ) -> None:
        self.tables: dict[str, list[dict]] = {}
        self.columns: dict[str, list[tuple[str, str]]] = {}
        self.identity_next: dict[str, int] = {}
        self.identity_is_called: dict[str, bool] = {}
        self.executed_sql: list[str] = []
        self.closed = False
        self.fail_on_table = fail_on_table
        self.tamper_count_on = tamper_count_on
        self.tamper_seq_is_called_on = tamper_seq_is_called_on

        if preseeded_schema:
            target_tables = MIGRATION_TABLES[:-1] if partial_schema else MIGRATION_TABLES
            for t in target_tables:
                self.tables[t] = []
                cols = []
                for c in TABLE_COLUMNS[t]:
                    if c == "notes" and incompatible_schema and t == "library_entries":
                        continue
                    is_ident = "YES" if (c == "id" and t in IDENTITY_TABLES and not incompatible_schema) else "NO"
                    cols.append((c, is_ident))
                self.columns[t] = cols
                if t in IDENTITY_TABLES:
                    self.identity_next[t] = 1
                    self.identity_is_called[t] = False

    def snapshot(self) -> dict:
        return {
            "tables": {k: [dict(r) for r in v] for k, v in self.tables.items()},
            "columns": {k: list(v) for k, v in self.columns.items()},
            "identity_next": dict(self.identity_next),
            "identity_is_called": dict(self.identity_is_called),
        }

    def restore(self, snap: dict) -> None:
        self.tables = {k: [dict(r) for r in v] for k, v in snap["tables"].items()}
        self.columns = {k: list(v) for k, v in snap["columns"].items()}
        self.identity_next = dict(snap["identity_next"])
        self.identity_is_called = dict(snap["identity_is_called"])

    def transaction(self):
        return _FakePgTransaction(self)

    def close(self) -> None:
        self.closed = True

    def execute(self, sql: Any, params: tuple = ()):
        sql_text = sql.as_string(None) if hasattr(sql, "as_string") else str(sql)
        clean = " ".join(sql_text.strip().split())
        self.executed_sql.append(clean)

        if clean.startswith("SET LOCAL TIME ZONE"):
            return _FakePgCursor([])

        if "CREATE TABLE IF NOT EXISTS " in clean:
            m = re.search(r"CREATE TABLE IF NOT EXISTS (\w+)", clean)
            assert m is not None
            tname = m.group(1)
            self.tables.setdefault(tname, [])
            is_id = "YES" if tname in IDENTITY_TABLES else "NO"
            self.columns[tname] = [
                (c, is_id if c == "id" else "NO") for c in TABLE_COLUMNS[tname]
            ]
            if tname in IDENTITY_TABLES:
                self.identity_next.setdefault(tname, 1)
                self.identity_is_called.setdefault(tname, False)
            return _FakePgCursor([])

        if clean.startswith("CREATE INDEX IF NOT EXISTS "):
            return _FakePgCursor([])

        if "FROM information_schema.tables" in clean:
            return _FakePgCursor([{"table_name": t} for t in self.tables])

        if "FROM information_schema.columns" in clean and "WHERE c.table_schema" not in clean:
            rows = []
            for t, cols in self.columns.items():
                for cname, is_id in cols:
                    rows.append({"table_name": t, "column_name": cname, "is_identity": is_id})
            return _FakePgCursor(rows)

        m_cnt = re.match(r'^SELECT COUNT\(\*\) AS cnt FROM "(\w+)";$', clean)
        if m_cnt:
            t = m_cnt.group(1)
            cnt = len(self.tables[t])
            return _FakePgCursor([{"cnt": cnt}])

        m_ins = re.match(r'^INSERT INTO "(\w+)" \(([^)]+)\) VALUES \(([^)]+)\);$', clean)
        if m_ins:
            t = m_ins.group(1)
            if self.fail_on_table == t:
                raise RuntimeError(f"Simulated insert error on {t}")
            cols = [c.strip().strip('"') for c in m_ins.group(2).split(",")]
            row = dict(zip(cols, params))
            self.tables[t].append(row)
            return _FakePgCursor([])

        m_alt = re.match(r'^ALTER TABLE "(\w+)" ALTER COLUMN id RESTART WITH (\d+);$', clean)
        if m_alt:
            t = m_alt.group(1)
            self.identity_next[t] = int(m_alt.group(2))
            self.identity_is_called[t] = False
            return _FakePgCursor([])

        m_agg = re.match(r'^SELECT COUNT\(\*\) AS cnt, MIN\(id\) AS min_id, MAX\(id\) AS max_id FROM "(\w+)";$', clean)
        if m_agg:
            t = m_agg.group(1)
            rows = self.tables[t]
            ids = [int(r["id"]) for r in rows]
            cnt = len(rows)
            if self.tamper_count_on == t:
                cnt += 1
            return _FakePgCursor(
                [{"cnt": cnt, "min_id": min(ids) if ids else None, "max_id": max(ids) if ids else None}]
            )

        m_sel = re.match(r'^SELECT (.+) FROM "(\w+)" ORDER BY id ASC;$', clean)
        if m_sel:
            cols = [c.strip().strip('"') for c in m_sel.group(1).split(",")]
            t = m_sel.group(2)
            sorted_rows = sorted(self.tables[t], key=lambda r: int(r["id"]))
            return _FakePgCursor([{c: r[c] for c in cols} for r in sorted_rows])

        if "LEFT JOIN users u ON u.id = p.id" in clean:
            uids = {int(r["id"]) for r in self.tables["users"]}
            orphans = sum(1 for p in self.tables["profiles"] if int(p["id"]) not in uids)
            return _FakePgCursor([{"cnt": orphans}])

        if "LEFT JOIN comments p ON p.id = c.parent_id" in clean:
            cids = {int(r["id"]) for r in self.tables["comments"]}
            orphans = sum(
                1
                for c in self.tables["comments"]
                if c["parent_id"] is not None and int(c["parent_id"]) not in cids
            )
            return _FakePgCursor([{"cnt": orphans}])

        if "FROM comments c WHERE" in clean:
            pids = {int(r["id"]) for r in self.tables["posts"]}
            rids = {int(r["id"]) for r in self.tables["reviews"]}
            bad = sum(
                1
                for c in self.tables["comments"]
                if (c["target_type"] == "post" and int(c["target_id"]) not in pids)
                or (c["target_type"] == "review" and int(c["target_id"]) not in rids)
            )
            return _FakePgCursor([{"cnt": bad}])

        if "FROM reactions rx WHERE" in clean:
            pids = {int(r["id"]) for r in self.tables["posts"]}
            rids = {int(r["id"]) for r in self.tables["reviews"]}
            cids = {int(r["id"]) for r in self.tables["comments"]}
            bad = sum(
                1
                for rx in self.tables["reactions"]
                if (rx["target_type"] == "post" and int(rx["target_id"]) not in pids)
                or (rx["target_type"] == "review" and int(rx["target_id"]) not in rids)
                or (rx["target_type"] == "comment" and int(rx["target_id"]) not in cids)
            )
            return _FakePgCursor([{"cnt": bad}])

        if "pg_get_serial_sequence" in clean:
            tname = params[0]
            ident = dict(self.columns[tname]).get("id", "NO")
            return _FakePgCursor(
                [{"is_identity": ident, "current_sch": "public", "seq_name": f"public.{tname}_id_seq"}]
            )

        if "FROM pg_sequences" in clean:
            if "is_called" in clean:
                raise AssertionError("pg_sequences does not expose is_called in PostgreSQL 18")
            schemaname, seq_name = params[0], params[1]
            tname = seq_name.removesuffix("_id_seq")
            if tname not in self.identity_next:
                return _FakePgCursor([])
            return _FakePgCursor(
                [
                    {
                        "schemaname": schemaname,
                        "sequencename": seq_name,
                        "last_value": self.identity_next[tname],
                    }
                ]
            )

        m_seq_rel = re.match(r'^SELECT last_value, is_called FROM "(\w+)"\."(\w+)";$', clean)
        if m_seq_rel:
            seq_ident = m_seq_rel.group(2)
            tname = seq_ident.removesuffix("_id_seq")
            is_called = self.identity_is_called[tname]
            if self.tamper_seq_is_called_on == tname:
                is_called = True
            return _FakePgCursor([{"last_value": self.identity_next[tname], "is_called": is_called}])

        raise AssertionError(f"Unexpected SQL in fake PostgreSQL engine: {clean}")


def _populate_rich_sqlite_source(db_path: Path) -> None:
    init_db(db_path)
    with closing(sqlite3.connect(str(db_path))) as conn:
        conn.execute("PRAGMA foreign_keys = ON;")
        # Gap IDs in users (1, 5)
        conn.execute(
            "INSERT INTO users (id, email, password_hash, created_at, updated_at) VALUES (?, ?, ?, ?, ?);",
            (1, "secret_alice@example.com", "scrypt:hash_alice_123", "2026-12-01 08:00:00", "2026-12-01 08:00:00"),
        )
        conn.execute(
            "INSERT INTO users (id, email, password_hash, created_at, updated_at) VALUES (?, ?, ?, ?, ?);",
            (5, "secret_bob@example.com", "scrypt:hash_bob_456", "2026-12-02 09:15:30", "2026-12-02 09:15:30"),
        )
        conn.execute(
            "INSERT INTO profiles (id, username, display_name, bio, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?);",
            (1, "alice_private", "Alice Secret Bio", "Private bio text", "2026-12-01 08:00:00", "2026-12-01 08:00:00"),
        )
        conn.execute(
            "INSERT INTO profiles (id, username, display_name, bio, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?);",
            (5, "bob_private", "Bob", None, "2026-12-02 09:15:30", "2026-12-02 09:15:30"),
        )
        conn.execute(
            "INSERT INTO posts (id, author_id, anilist_id, anime_title_snapshot, anime_poster_snapshot, category, title, body, spoiler, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);",
            (2, 1, 154587, "Frieren", "https://img.example/1.jpg", "discussion", "Private Post Title", "Private body", 0, "2026-12-03 10:00:00", "2026-12-03 10:05:00"),
        )
        # Multi-level nested comments inserted with child having lower ID (3) than parent (10) -> topological test!
        conn.execute(
            "INSERT INTO comments (id, author_id, target_type, target_id, parent_id, body, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?);",
            (10, 1, "post", 2, None, "Root comment secret", "2026-12-03 11:00:00", "2026-12-03 11:00:00"),
        )
        conn.execute(
            "INSERT INTO comments (id, author_id, target_type, target_id, parent_id, body, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?);",
            (3, 5, "post", 2, 10, "Level 1 reply secret", "2026-12-03 11:01:00", "2026-12-03 11:01:00"),
        )
        conn.execute(
            "INSERT INTO comments (id, author_id, target_type, target_id, parent_id, body, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?);",
            (7, 1, "post", 2, 3, "Level 2 nested reply secret", "2026-12-03 11:02:00", "2026-12-03 11:02:00"),
        )
        conn.execute(
            "INSERT INTO reactions (id, user_id, target_type, target_id, reaction_type, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?);",
            (4, 5, "comment", 7, "sakura", "2026-12-03 11:03:00"),
        )
        conn.execute(
            "INSERT INTO library_entries (id, user_id, anilist_id, anime_title_snapshot, anime_poster_snapshot, episodes_total_snapshot, status, score, progress, notes, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);",
            (9, 1, 154587, "Frieren", "https://img.example/1.jpg", 28, "completed", 10, 28, "Secret personal notes", "2026-12-04 12:00:00", "2026-12-05 14:30:00"),
        )
        conn.commit()


class TestSqliteToPostgresMigration(unittest.TestCase):
    """Offline tests for backup, preflight, topological comments, atomic rollback, and redaction."""

    def test_online_backup_sha256_and_source_readonly(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            src = root / "source.db"
            _populate_rich_sqlite_source(src)
            before_bytes = src.read_bytes()
            before_sha = hashlib.sha256(before_bytes).hexdigest()

            backup = create_verified_sqlite_backup(src, backup_dir=root / "backups")
            self.assertTrue(backup.backup_path.is_file())
            self.assertRegex(backup.backup_path.name, r"^animatrix_pre_neon_\d{8}T\d{6}Z\.db$")
            self.assertEqual(
                backup.sha256,
                hashlib.sha256(backup.backup_path.read_bytes()).hexdigest(),
            )
            # Source untouched
            self.assertEqual(hashlib.sha256(src.read_bytes()).hexdigest(), before_sha)

            # Confirm _open_sqlite_readonly prevents writes
            with closing(_open_sqlite_readonly(src)) as ro_conn:
                with self.assertRaises(sqlite3.OperationalError):
                    ro_conn.execute("DELETE FROM posts;")

    def test_integrity_and_foreign_key_preflight_failures_abort(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            fk_bad = root / "bad_fk.db"
            init_db(fk_bad)
            with closing(sqlite3.connect(str(fk_bad))) as conn:
                conn.execute("PRAGMA foreign_keys = OFF;")
                conn.execute("INSERT INTO profiles (id, username, display_name) VALUES (999, 'orphan', 'Orphan');")
                conn.commit()

            with self.assertRaisesRegex(MigrationError, "foreign-key check failed"):
                create_verified_sqlite_backup(fk_bad, backup_dir=root / "backups")

            corrupt = root / "corrupt.db"
            corrupt.write_bytes(b"not a sqlite database file")
            with self.assertRaises((MigrationError, sqlite3.DatabaseError)):
                create_verified_sqlite_backup(corrupt, backup_dir=root / "backups")

    def test_nested_comments_topological_order_and_cycle_detection(self):
        ordered = sort_comments_topologically(
            [
                {"id": 7, "parent_id": 3, "target_type": "post", "target_id": 2},
                {"id": 3, "parent_id": 10, "target_type": "post", "target_id": 2},
                {"id": 10, "parent_id": None, "target_type": "post", "target_id": 2},
            ]
        )
        self.assertEqual([r["id"] for r in ordered], [10, 3, 7])

        # Self-cycle
        with self.assertRaisesRegex(MigrationError, "cycle detected"):
            sort_comments_topologically(
                [{"id": 1, "parent_id": 1, "target_type": "post", "target_id": 2}]
            )

        # Multi-node cycle (1 <-> 2)
        with self.assertRaisesRegex(MigrationError, "Cycle detected"):
            sort_comments_topologically(
                [
                    {"id": 1, "parent_id": 2, "target_type": "post", "target_id": 2},
                    {"id": 2, "parent_id": 1, "target_type": "post", "target_id": 2},
                ]
            )

        # Missing parent
        with self.assertRaisesRegex(MigrationError, "missing parent"):
            sort_comments_topologically(
                [{"id": 2, "parent_id": 999, "target_type": "post", "target_id": 2}]
            )

    def test_utc_timestamp_conversion_and_explicit_ids_with_gaps(self):
        dt = parse_sqlite_utc_timestamp("2026-12-05 14:30:00")
        self.assertEqual(dt, datetime(2026, 12, 5, 14, 30, 0, tzinfo=timezone.utc))
        dt_offset = parse_sqlite_utc_timestamp("2026-12-05T20:00:00+05:30")
        self.assertEqual(dt_offset, datetime(2026, 12, 5, 14, 30, 0, tzinfo=timezone.utc))

        with tempfile.TemporaryDirectory() as tmpdir:
            src = Path(tmpdir) / "source.db"
            _populate_rich_sqlite_source(src)
            exports = export_sqlite_data(src)

            self.assertEqual(tuple(exports.keys()), MIGRATION_TABLES)
            self.assertEqual(exports["users"].ids, (1, 5))
            self.assertEqual(exports["library_entries"].ids, (9,))
            self.assertEqual(exports["reviews"].count, 0)
            # Comments topologically ordered: root 10 -> child 3 -> grandchild 7
            self.assertEqual(exports["comments"].ids, (10, 3, 7))
            self.assertEqual(exports["users"].rows[0]["password_hash"], "scrypt:hash_alice_123")

    def test_atomic_migration_identity_restarts_and_rollback(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            src = root / "source.db"
            _populate_rich_sqlite_source(src)

            fake_pg = _StatefulFakePgConnection()
            fake_psycopg = MagicMock()
            fake_psycopg.connect.return_value = fake_pg
            pg_url = "postgresql://neon_user:TOPSECRET_PW_999@ep-test.neon.tech/animatrix?sslmode=require"

            with patch(
                "backend.database.migrate_sqlite_to_postgres._import_psycopg_direct",
                return_value=(fake_psycopg, object()),
            ):
                result = run_migration(
                    sqlite_path=src,
                    database_url=pg_url,
                    backup_dir=root / "backups",
                    confirm_migrate=True,
                )

            self.assertTrue(result["migrated"])
            self.assertTrue(fake_pg.closed)
            self.assertNotIn("TOPSECRET_PW_999", result["targetRedacted"])

            # Verify exact FK insertion order and sequence restart values (max+1, or 1 when empty)
            self.assertEqual(
                result["identityRestartValues"],
                {
                    "users": 6,
                    "posts": 3,
                    "reviews": 1,
                    "comments": 11,
                    "reactions": 5,
                    "library_entries": 10,
                },
            )
            self.assertEqual(fake_pg.identity_next, result["identityRestartValues"])
            self.assertEqual([r["id"] for r in fake_pg.tables["comments"]], [10, 3, 7])
            self.assertEqual(fake_pg.tables["users"][0]["password_hash"], "scrypt:hash_alice_123")

            # Rollback test: verify BOTH inserted rows AND sequence restarts roll back on post-import mismatch!
            rollback_pg = _StatefulFakePgConnection(tamper_count_on="posts")
            fake_psycopg_rb = MagicMock()
            fake_psycopg_rb.connect.return_value = rollback_pg

            with patch(
                "backend.database.migrate_sqlite_to_postgres._import_psycopg_direct",
                return_value=(fake_psycopg_rb, object()),
            ):
                with self.assertRaisesRegex(MigrationError, "Row count mismatch on 'posts'"):
                    run_migration(
                        sqlite_path=src,
                        database_url=pg_url,
                        backup_dir=root / "backups_rb",
                        confirm_migrate=True,
                    )

            # Sequence restart & tables completely rolled back
            self.assertEqual(rollback_pg.tables, {})
            self.assertEqual(rollback_pg.identity_next, {})
            self.assertTrue(rollback_pg.closed)

            # Also verify rollback if preseeded schema existed prior to aborted transaction
            preseeded_rb_pg = _StatefulFakePgConnection(preseeded_schema=True, fail_on_table="library_entries")
            fake_psycopg_pre_rb = MagicMock()
            fake_psycopg_pre_rb.connect.return_value = preseeded_rb_pg
            with patch(
                "backend.database.migrate_sqlite_to_postgres._import_psycopg_direct",
                return_value=(fake_psycopg_pre_rb, object()),
            ):
                with self.assertRaisesRegex(MigrationError, "rolled back"):
                    run_migration(
                        sqlite_path=src,
                        database_url=pg_url,
                        backup_dir=root / "backups_rb2",
                        confirm_migrate=True,
                    )
            for t in MIGRATION_TABLES:
                self.assertEqual(preseeded_rb_pg.tables[t], [])
            for t in IDENTITY_TABLES:
                self.assertEqual(preseeded_rb_pg.identity_next[t], 1)

    def test_postgres18_sequence_relation_is_called_mismatch_triggers_rollback(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            src = root / "source.db"
            _populate_rich_sqlite_source(src)
            pg_url = "postgresql://neon_user:TOPSECRET_PW@ep-test.neon.tech/animatrix?sslmode=require"

            bad_seq_pg = _StatefulFakePgConnection(tamper_seq_is_called_on="users")
            with patch(
                "backend.database.migrate_sqlite_to_postgres._import_psycopg_direct",
                return_value=(MagicMock(connect=MagicMock(return_value=bad_seq_pg)), object()),
            ):
                with self.assertRaisesRegex(
                    MigrationError,
                    r"Sequence readiness mismatch on 'users\.id': expected next 6, got 7\.",
                ):
                    run_migration(
                        sqlite_path=src,
                        database_url=pg_url,
                        backup_dir=root / "backups_seq_rb",
                        confirm_migrate=True,
                    )

            self.assertEqual(bad_seq_pg.tables, {})
            self.assertEqual(bad_seq_pg.identity_next, {})
            self.assertTrue(any('SELECT last_value, is_called FROM "public"."users_id_seq";' == q for q in bad_seq_pg.executed_sql))
            self.assertTrue(bad_seq_pg.closed)

    def test_empty_target_and_incompatible_schema_protections(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            src = root / "source.db"
            _populate_rich_sqlite_source(src)
            pg_url = "postgresql://neon_user:SECRET_PW@ep-test.neon.tech/animatrix"

            # Non-empty target aborts without overwriting
            non_empty_pg = _StatefulFakePgConnection(preseeded_schema=True)
            non_empty_pg.tables["users"].append({"id": 1, "email": "existing@example.com"})
            with patch(
                "backend.database.migrate_sqlite_to_postgres._import_psycopg_direct",
                return_value=(MagicMock(connect=MagicMock(return_value=non_empty_pg)), object()),
            ):
                with self.assertRaisesRegex(MigrationError, "not empty"):
                    run_migration(
                        sqlite_path=src,
                        database_url=pg_url,
                        backup_dir=root / "b1",
                        confirm_migrate=True,
                    )
            self.assertEqual(len(non_empty_pg.tables["users"]), 1)
            self.assertEqual(non_empty_pg.tables["posts"], [])

            # Partial schema aborts
            partial_pg = _StatefulFakePgConnection(preseeded_schema=True, partial_schema=True)
            with patch(
                "backend.database.migrate_sqlite_to_postgres._import_psycopg_direct",
                return_value=(MagicMock(connect=MagicMock(return_value=partial_pg)), object()),
            ):
                with self.assertRaisesRegex(MigrationError, "subset of application tables"):
                    run_migration(
                        sqlite_path=src,
                        database_url=pg_url,
                        backup_dir=root / "b2",
                        confirm_migrate=True,
                    )

            # Incompatible columns / missing identity aborts
            bad_schema_pg = _StatefulFakePgConnection(preseeded_schema=True, incompatible_schema=True)
            with patch(
                "backend.database.migrate_sqlite_to_postgres._import_psycopg_direct",
                return_value=(MagicMock(connect=MagicMock(return_value=bad_schema_pg)), object()),
            ):
                with self.assertRaisesRegex(MigrationError, "Incompatible target schema"):
                    run_migration(
                        sqlite_path=src,
                        database_url=pg_url,
                        backup_dir=root / "b3",
                        confirm_migrate=True,
                    )

    def test_cli_dry_run_default_missing_url_guard_and_zero_personal_or_secret_output(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            src = root / "source.db"
            _populate_rich_sqlite_source(src)
            backup_dir = root / "cli_backups"

            stdout_buf = io.StringIO()
            stderr_buf = io.StringIO()
            # Default invocation (no --confirm-migrate) runs dry-run without touching Postgres
            with (
                patch.dict("os.environ", {"DATABASE_URL": "postgresql://neon:MY_SECRET_PASS_888@ep.neon.tech/db"}, clear=False),
                patch("backend.database.migrate_sqlite_to_postgres._import_psycopg_direct") as mock_pg,
                redirect_stdout(stdout_buf),
                redirect_stderr(stderr_buf),
            ):
                rc = migration_main(["--sqlite-path", str(src), "--backup-dir", str(backup_dir)])

            self.assertEqual(rc, 0)
            mock_pg.assert_not_called()
            output = stdout_buf.getvalue() + stderr_buf.getvalue()
            self.assertIn("Mode: dry_run", output)
            # Zero credentials or personal records leaked
            for sensitive in (
                "MY_SECRET_PASS_888",
                "secret_alice@example.com",
                "secret_bob@example.com",
                "scrypt:hash_alice_123",
                "Private bio text",
                "Private Post Title",
                "Level 2 nested reply secret",
                "Secret personal notes",
            ):
                self.assertNotIn(sensitive, output)

            # Confirm mode without DATABASE_URL fails cleanly (no SQLite fallback)
            err_buf = io.StringIO()
            with (
                patch.dict("os.environ", {"DATABASE_URL": ""}, clear=False),
                redirect_stderr(err_buf),
            ):
                rc_err = migration_main(
                    ["--sqlite-path", str(src), "--backup-dir", str(backup_dir), "--confirm-migrate"]
                )
            self.assertEqual(rc_err, 1)
            self.assertIn("DATABASE_URL is required", err_buf.getvalue())

            # Direct helper raises DatabaseConfigError on missing URL
            with self.assertRaises(DatabaseConfigError):
                run_migration(
                    sqlite_path=src,
                    database_url="",
                    backup_dir=backup_dir,
                    confirm_migrate=True,
                )


if __name__ == "__main__":
    unittest.main()
