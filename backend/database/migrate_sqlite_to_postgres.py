"""Standalone Stage 2.5.2 SQLite-to-PostgreSQL (Neon) migration tool for ANIMATRIX."""

from __future__ import annotations

import argparse
from collections import deque
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import importlib
from pathlib import Path
import sqlite3
import sys
from typing import Any

try:
    from backend.config import Config, PROJECT_ROOT
    from backend.database.connection import (
        DatabaseConfigError,
        DatabaseConnectionError,
        init_postgres_schema,
        parse_database_url,
        redact_database_url,
        resolve_db_path,
    )
except ImportError:  # Allows running directly via `python backend/database/migrate_sqlite_to_postgres.py`
    _ROOT = Path(__file__).resolve().parents[2]
    if str(_ROOT) not in sys.path:
        sys.path.insert(0, str(_ROOT))
    from backend.config import Config, PROJECT_ROOT
    from backend.database.connection import (
        DatabaseConfigError,
        DatabaseConnectionError,
        init_postgres_schema,
        parse_database_url,
        redact_database_url,
        resolve_db_path,
    )

MIGRATION_TABLES: tuple[str, ...] = (
    "users",
    "profiles",
    "posts",
    "reviews",
    "comments",
    "reactions",
    "library_entries",
)

IDENTITY_TABLES: tuple[str, ...] = (
    "users",
    "posts",
    "reviews",
    "comments",
    "reactions",
    "library_entries",
)

TABLE_COLUMNS: dict[str, tuple[str, ...]] = {
    "users": ("id", "email", "password_hash", "created_at", "updated_at"),
    "profiles": ("id", "username", "display_name", "bio", "created_at", "updated_at"),
    "posts": (
        "id",
        "author_id",
        "anilist_id",
        "anime_title_snapshot",
        "anime_poster_snapshot",
        "category",
        "title",
        "body",
        "spoiler",
        "created_at",
        "updated_at",
    ),
    "reviews": (
        "id",
        "author_id",
        "anilist_id",
        "anime_title_snapshot",
        "anime_poster_snapshot",
        "rating",
        "title",
        "body",
        "spoiler",
        "created_at",
        "updated_at",
    ),
    "comments": (
        "id",
        "author_id",
        "target_type",
        "target_id",
        "parent_id",
        "body",
        "created_at",
        "updated_at",
    ),
    "reactions": (
        "id",
        "user_id",
        "target_type",
        "target_id",
        "reaction_type",
        "created_at",
    ),
    "library_entries": (
        "id",
        "user_id",
        "anilist_id",
        "anime_title_snapshot",
        "anime_poster_snapshot",
        "episodes_total_snapshot",
        "status",
        "score",
        "progress",
        "notes",
        "created_at",
        "updated_at",
    ),
}

TIMESTAMP_COLUMNS: dict[str, tuple[str, ...]] = {
    "users": ("created_at", "updated_at"),
    "profiles": ("created_at", "updated_at"),
    "posts": ("created_at", "updated_at"),
    "reviews": ("created_at", "updated_at"),
    "comments": ("created_at", "updated_at"),
    "reactions": ("created_at",),
    "library_entries": ("created_at", "updated_at"),
}


class MigrationError(RuntimeError):
    """Raised when preflight, schema check, import, or verification fails."""


@dataclass(frozen=True)
class BackupInfo:
    """Metadata produced from a verified SQLite online backup."""

    backup_path: Path
    sha256: str
    size_bytes: int


@dataclass(frozen=True)
class TableExport:
    """Normalized rows and summary metrics extracted from one SQLite table."""

    table: str
    columns: tuple[str, ...]
    rows: tuple[dict[str, Any], ...]
    count: int
    min_id: int | None
    max_id: int | None
    ids: tuple[int, ...]


def _import_psycopg_direct() -> tuple[Any, Any]:
    """Lazily import psycopg and dict_row for direct non-pooled migration connection."""
    try:
        psycopg_mod = importlib.import_module("psycopg")
        rows_mod = importlib.import_module("psycopg.rows")
    except ImportError as exc:  # pragma: no cover - mocked in offline tests
        raise DatabaseConnectionError(
            "PostgreSQL driver 'psycopg[binary]' is required to execute migration."
        ) from exc
    return psycopg_mod, rows_mod.dict_row


def _import_psycopg_sql() -> Any:
    """Lazily import psycopg.sql for safe identifier composition."""
    try:
        return importlib.import_module("psycopg.sql")
    except ImportError as exc:  # pragma: no cover - mocked/installed in runtime
        raise DatabaseConnectionError(
            "PostgreSQL driver 'psycopg[binary]' is required to verify sequence state."
        ) from exc


def parse_sqlite_utc_timestamp(raw_value: Any, *, field_name: str = "timestamp") -> datetime:
    """Convert a SQLite UTC timestamp string into a timezone-aware UTC datetime."""
    if isinstance(raw_value, datetime):
        if raw_value.tzinfo is None:
            return raw_value.replace(tzinfo=timezone.utc)
        return raw_value.astimezone(timezone.utc)

    if not isinstance(raw_value, str) or not raw_value.strip():
        raise MigrationError(f"Missing or non-string UTC timestamp in '{field_name}'.")

    text = raw_value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"

    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M:%S.%f"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            pass

    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise MigrationError(f"Unrecognized timestamp format in '{field_name}'.") from exc

    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def format_utc_instant(value: Any, *, field_name: str = "timestamp") -> str:
    """Normalize a SQLite or PostgreSQL timestamp to canonical UTC 'YYYY-MM-DD HH:MM:SS'."""
    dt = parse_sqlite_utc_timestamp(value, field_name=field_name)
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def _compute_sha256(file_path: Path) -> str:
    digest = hashlib.sha256()
    with file_path.open("rb") as handle:
        while True:
            chunk = handle.read(65536)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _open_sqlite_readonly(db_path: Path) -> sqlite3.Connection:
    resolved = resolve_db_path(db_path)
    if not resolved.is_file():
        raise MigrationError(f"SQLite source database does not exist: {resolved}")
    uri = f"{resolved.as_uri()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def _verify_sqlite_integrity(conn: sqlite3.Connection, *, label: str) -> None:
    integrity_rows = conn.execute("PRAGMA integrity_check;").fetchall()
    messages = [str(row[0]) for row in integrity_rows]
    if messages != ["ok"]:
        raise MigrationError(f"SQLite integrity check failed on {label}.")

    fk_rows = conn.execute("PRAGMA foreign_key_check;").fetchall()
    if fk_rows:
        raise MigrationError(f"SQLite foreign-key check failed on {label} ({len(fk_rows)} violation(s)).")


def create_verified_sqlite_backup(
    source_path: Path,
    backup_dir: Path | None = None,
) -> BackupInfo:
    """Create a consistent SQLite online backup, verify integrity, and compute SHA-256."""
    resolved_source = resolve_db_path(source_path)
    target_dir = resolve_db_path(backup_dir) if backup_dir is not None else (PROJECT_ROOT / "instance" / "backups").resolve()
    target_dir.mkdir(parents=True, exist_ok=True)

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_path = target_dir / f"animatrix_pre_neon_{stamp}.db"
    suffix = 1
    while backup_path.exists():
        backup_path = target_dir / f"animatrix_pre_neon_{stamp}_{suffix}.db"
        suffix += 1

    with closing(_open_sqlite_readonly(resolved_source)) as src_conn:
        _verify_sqlite_integrity(src_conn, label="source database")
        with closing(sqlite3.connect(str(backup_path), timeout=15.0)) as dst_conn:
            src_conn.backup(dst_conn)

    with closing(_open_sqlite_readonly(backup_path)) as verify_conn:
        _verify_sqlite_integrity(verify_conn, label="SQLite backup")

    return BackupInfo(
        backup_path=backup_path,
        sha256=_compute_sha256(backup_path),
        size_bytes=backup_path.stat().st_size,
    )


def sort_comments_topologically(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Order comments parent-before-child for arbitrary nesting depth and reject cycles/orphans."""
    if not rows:
        return []

    by_id: dict[int, dict[str, Any]] = {}
    children_by_parent: dict[int | None, list[int]] = {}

    for row in rows:
        cid = row.get("id")
        if not isinstance(cid, int) or isinstance(cid, bool) or cid <= 0:
            raise MigrationError("Comment row has invalid primary key id.")
        if cid in by_id:
            raise MigrationError(f"Duplicate comment id {cid} encountered during export.")
        by_id[cid] = row

    for cid in sorted(by_id):
        row = by_id[cid]
        parent_id = row.get("parent_id")
        if parent_id is not None:
            if not isinstance(parent_id, int) or isinstance(parent_id, bool) or parent_id <= 0:
                raise MigrationError(f"Comment {cid} has invalid parent_id.")
            if parent_id == cid:
                raise MigrationError(f"Comment {cid} references itself as parent_id (cycle detected).")
            if parent_id not in by_id:
                raise MigrationError(
                    f"Comment {cid} references missing parent comment {parent_id}."
                )
            parent_row = by_id[parent_id]
            if (
                parent_row.get("target_type") != row.get("target_type")
                or parent_row.get("target_id") != row.get("target_id")
            ):
                raise MigrationError(
                    f"Comment {cid} target does not match parent comment {parent_id}."
                )
        children_by_parent.setdefault(parent_id, []).append(cid)

    queue: deque[int] = deque(sorted(children_by_parent.get(None, [])))
    ordered: list[dict[str, Any]] = []
    visited: set[int] = set()

    while queue:
        cid = queue.popleft()
        if cid in visited:
            raise MigrationError(f"Cycle detected in comments hierarchy at id {cid}.")
        visited.add(cid)
        ordered.append(by_id[cid])
        for child_id in sorted(children_by_parent.get(cid, [])):
            queue.append(child_id)

    if len(ordered) != len(by_id):
        raise MigrationError("Cycle detected in comments.parent_id hierarchy.")

    return ordered


def _validate_source_relationships(exports: dict[str, TableExport]) -> None:
    """Validate relational and polymorphic target invariants before touching PostgreSQL."""
    user_ids = {int(r["id"]) for r in exports["users"].rows}
    post_ids = {int(r["id"]) for r in exports["posts"].rows}
    review_ids = {int(r["id"]) for r in exports["reviews"].rows}
    comment_ids = {int(r["id"]) for r in exports["comments"].rows}

    for profile in exports["profiles"].rows:
        if int(profile["id"]) not in user_ids:
            raise MigrationError(f"Profile {profile['id']} references missing user.")

    for post in exports["posts"].rows:
        if int(post["author_id"]) not in user_ids:
            raise MigrationError(f"Post {post['id']} references missing author.")

    for review in exports["reviews"].rows:
        if int(review["author_id"]) not in user_ids:
            raise MigrationError(f"Review {review['id']} references missing author.")

    for comment in exports["comments"].rows:
        if int(comment["author_id"]) not in user_ids:
            raise MigrationError(f"Comment {comment['id']} references missing author.")
        ttype = comment["target_type"]
        tid = int(comment["target_id"])
        if ttype == "post" and tid not in post_ids:
            raise MigrationError(f"Comment {comment['id']} references missing post {tid}.")
        elif ttype == "review" and tid not in review_ids:
            raise MigrationError(f"Comment {comment['id']} references missing review {tid}.")
        elif ttype not in {"post", "review"}:
            raise MigrationError(f"Comment {comment['id']} has unsupported target_type '{ttype}'.")

    for reaction in exports["reactions"].rows:
        if int(reaction["user_id"]) not in user_ids:
            raise MigrationError(f"Reaction {reaction['id']} references missing user.")
        ttype = reaction["target_type"]
        tid = int(reaction["target_id"])
        if ttype == "post" and tid not in post_ids:
            raise MigrationError(f"Reaction {reaction['id']} references missing post {tid}.")
        elif ttype == "review" and tid not in review_ids:
            raise MigrationError(f"Reaction {reaction['id']} references missing review {tid}.")
        elif ttype == "comment" and tid not in comment_ids:
            raise MigrationError(f"Reaction {reaction['id']} references missing comment {tid}.")
        elif ttype not in {"post", "review", "comment"}:
            raise MigrationError(f"Reaction {reaction['id']} has unsupported target_type '{ttype}'.")

    for entry in exports["library_entries"].rows:
        if int(entry["user_id"]) not in user_ids:
            raise MigrationError(f"Library entry {entry['id']} references missing user.")


def export_sqlite_data(source_path: Path) -> dict[str, TableExport]:
    """Read and validate all 7 tables from the SQLite source in read-only mode."""
    exports: dict[str, TableExport] = {}
    with closing(_open_sqlite_readonly(source_path)) as conn:
        _verify_sqlite_integrity(conn, label="source database")

        existing_tables = {
            str(r[0])
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%';"
            ).fetchall()
        }
        missing_tables = [t for t in MIGRATION_TABLES if t not in existing_tables]
        if missing_tables:
            raise MigrationError(
                f"SQLite source is missing required table(s): {', '.join(missing_tables)}."
            )

        for table in MIGRATION_TABLES:
            cols = TABLE_COLUMNS[table]
            ts_cols = set(TIMESTAMP_COLUMNS[table])
            col_sql = ", ".join(f'"{col}"' for col in cols)
            db_rows = conn.execute(f'SELECT {col_sql} FROM "{table}" ORDER BY id ASC;').fetchall()

            normalized_rows: list[dict[str, Any]] = []
            for db_row in db_rows:
                item: dict[str, Any] = {}
                for col in cols:
                    val = db_row[col]
                    if col in ts_cols:
                        val = parse_sqlite_utc_timestamp(val, field_name=f"{table}.{col}")
                    item[col] = val
                normalized_rows.append(item)

            if table == "comments":
                normalized_rows = sort_comments_topologically(normalized_rows)

            ids = tuple(int(r["id"]) for r in normalized_rows)
            exports[table] = TableExport(
                table=table,
                columns=cols,
                rows=tuple(normalized_rows),
                count=len(normalized_rows),
                min_id=min(ids) if ids else None,
                max_id=max(ids) if ids else None,
                ids=ids,
            )

    _validate_source_relationships(exports)
    return exports


def compute_identity_restart_value(export: TableExport) -> int:
    """Compute PostgreSQL identity restart integer: max(id) + 1 or 1 when empty."""
    if export.max_id is None:
        return 1
    return export.max_id + 1


def _verify_postgres_target_schema_and_empty(pg_conn: Any) -> None:
    """Initialize schema if completely empty, validate schema parity, and abort if non-empty."""
    table_rows = pg_conn.execute(
        """
        SELECT table_name
        FROM information_schema.tables
        WHERE table_schema = current_schema()
          AND table_type = 'BASE TABLE';
        """
    ).fetchall()
    existing_tables = {str(r["table_name"]) for r in table_rows}
    present_app_tables = [t for t in MIGRATION_TABLES if t in existing_tables]

    if not present_app_tables:
        init_postgres_schema(pg_conn)
    elif len(present_app_tables) != len(MIGRATION_TABLES):
        missing = [t for t in MIGRATION_TABLES if t not in existing_tables]
        raise MigrationError(
            "Incompatible target schema: only a subset of application tables exists "
            f"(missing: {', '.join(missing)})."
        )

    col_rows = pg_conn.execute(
        """
        SELECT table_name, column_name, is_identity
        FROM information_schema.columns
        WHERE table_schema = current_schema();
        """
    ).fetchall()

    columns_by_table: dict[str, dict[str, str]] = {}
    for r in col_rows:
        tname = str(r["table_name"])
        cname = str(r["column_name"])
        is_ident = str(r.get("is_identity") or "").upper()
        columns_by_table.setdefault(tname, {})[cname] = is_ident

    for table in MIGRATION_TABLES:
        if table not in columns_by_table:
            raise MigrationError(f"Incompatible target schema: table '{table}' is missing.")
        actual_cols = columns_by_table[table]
        missing_cols = [c for c in TABLE_COLUMNS[table] if c not in actual_cols]
        if missing_cols:
            raise MigrationError(
                f"Incompatible target schema on '{table}': missing column(s) {', '.join(missing_cols)}."
            )
        if table in IDENTITY_TABLES and actual_cols.get("id") != "YES":
            raise MigrationError(
                f"Incompatible target schema on '{table}': column 'id' must be an identity column."
            )

    for table in MIGRATION_TABLES:
        count_row = pg_conn.execute(f'SELECT COUNT(*) AS cnt FROM "{table}";').fetchone()
        cnt = int(count_row["cnt"]) if count_row is not None else 0
        if cnt > 0:
            raise MigrationError(
                f"Target PostgreSQL table '{table}' is not empty ({cnt} existing row(s)); "
                "aborting without overwriting or merging data."
            )


def _insert_table_rows(pg_conn: Any, export: TableExport) -> None:
    if not export.rows:
        return
    cols_sql = ", ".join(f'"{c}"' for c in export.columns)
    placeholders = ", ".join(["%s"] * len(export.columns))
    insert_sql = f'INSERT INTO "{export.table}" ({cols_sql}) VALUES ({placeholders});'
    for row in export.rows:
        values = tuple(row[col] for col in export.columns)
        pg_conn.execute(insert_sql, values)


def _sync_identity_columns(pg_conn: Any, exports: dict[str, TableExport]) -> dict[str, int]:
    """Synchronize PostgreSQL identity columns transactionally using ALTER TABLE ... RESTART."""
    restart_values: dict[str, int] = {}
    for table in IDENTITY_TABLES:
        restart_val = compute_identity_restart_value(exports[table])
        if not isinstance(restart_val, int) or isinstance(restart_val, bool) or restart_val < 1:
            raise MigrationError(f"Computed invalid identity restart value for '{table}'.")
        # PostgreSQL ALTER TABLE ... RESTART WITH executes inside the enclosing transaction
        # and rolls back cleanly if the transaction aborts.
        pg_conn.execute(f'ALTER TABLE "{table}" ALTER COLUMN id RESTART WITH {restart_val};')
        restart_values[table] = restart_val
    return restart_values


def _verify_postgres_post_import(
    pg_conn: Any,
    exports: dict[str, TableExport],
    expected_restarts: dict[str, int],
) -> None:
    """Verify row counts, IDs, foreign/polymorphic targets, timestamps, and sequence readiness."""
    for table in MIGRATION_TABLES:
        expected = exports[table]
        agg = pg_conn.execute(
            f'SELECT COUNT(*) AS cnt, MIN(id) AS min_id, MAX(id) AS max_id FROM "{table}";'
        ).fetchone()
        if agg is None:
            raise MigrationError(f"Failed to verify summary counts on target table '{table}'.")

        actual_count = int(agg["cnt"])
        actual_min = int(agg["min_id"]) if agg["min_id"] is not None else None
        actual_max = int(agg["max_id"]) if agg["max_id"] is not None else None

        if actual_count != expected.count:
            raise MigrationError(
                f"Row count mismatch on '{table}': expected {expected.count}, got {actual_count}."
            )
        if actual_min != expected.min_id or actual_max != expected.max_id:
            raise MigrationError(
                f"ID bounds mismatch on '{table}': expected ({expected.min_id}, {expected.max_id}), "
                f"got ({actual_min}, {actual_max})."
            )

        ts_cols = TIMESTAMP_COLUMNS[table]
        select_cols = ", ".join(f'"{c}"' for c in ("id", *ts_cols))
        target_rows = pg_conn.execute(
            f'SELECT {select_cols} FROM "{table}" ORDER BY id ASC;'
        ).fetchall()

        actual_ids = tuple(int(r["id"]) for r in target_rows)
        expected_ids_sorted = tuple(sorted(expected.ids))
        if actual_ids != expected_ids_sorted:
            raise MigrationError(f"Explicit ID mismatch on '{table}' after import.")

        source_by_id = {int(r["id"]): r for r in expected.rows}
        for target_row in target_rows:
            rid = int(target_row["id"])
            src_row = source_by_id[rid]
            for ts_col in ts_cols:
                src_utc = format_utc_instant(src_row[ts_col], field_name=f"{table}.{ts_col}")
                dst_utc = format_utc_instant(target_row[ts_col], field_name=f"{table}.{ts_col}")
                if src_utc != dst_utc:
                    raise MigrationError(
                        f"UTC timestamp mismatch on '{table}' row id={rid} column '{ts_col}'."
                    )

    # Referential checks inside PostgreSQL
    orphan_profiles = pg_conn.execute(
        """
        SELECT COUNT(*) AS cnt
        FROM profiles p
        LEFT JOIN users u ON u.id = p.id
        WHERE u.id IS NULL;
        """
    ).fetchone()
    if int(orphan_profiles["cnt"]) > 0:
        raise MigrationError("Post-import check failed: orphan profile records found.")

    orphan_parents = pg_conn.execute(
        """
        SELECT COUNT(*) AS cnt
        FROM comments c
        LEFT JOIN comments p ON p.id = c.parent_id
        WHERE c.parent_id IS NOT NULL AND p.id IS NULL;
        """
    ).fetchone()
    if int(orphan_parents["cnt"]) > 0:
        raise MigrationError("Post-import check failed: comment rows with missing parent_id found.")

    bad_comment_targets = pg_conn.execute(
        """
        SELECT COUNT(*) AS cnt
        FROM comments c
        WHERE (c.target_type = 'post' AND NOT EXISTS (SELECT 1 FROM posts p WHERE p.id = c.target_id))
           OR (c.target_type = 'review' AND NOT EXISTS (SELECT 1 FROM reviews r WHERE r.id = c.target_id))
           OR c.target_type NOT IN ('post', 'review');
        """
    ).fetchone()
    if int(bad_comment_targets["cnt"]) > 0:
        raise MigrationError("Post-import check failed: invalid polymorphic comment targets found.")

    bad_reaction_targets = pg_conn.execute(
        """
        SELECT COUNT(*) AS cnt
        FROM reactions rx
        WHERE (rx.target_type = 'post' AND NOT EXISTS (SELECT 1 FROM posts p WHERE p.id = rx.target_id))
           OR (rx.target_type = 'review' AND NOT EXISTS (SELECT 1 FROM reviews r WHERE r.id = rx.target_id))
           OR (rx.target_type = 'comment' AND NOT EXISTS (SELECT 1 FROM comments c WHERE c.id = rx.target_id))
           OR rx.target_type NOT IN ('post', 'review', 'comment');
        """
    ).fetchone()
    if int(bad_reaction_targets["cnt"]) > 0:
        raise MigrationError("Post-import check failed: invalid polymorphic reaction targets found.")

    # Verify identity column metadata & sequence state without advancing sequences via nextval()
    sql_mod = _import_psycopg_sql()
    for table in IDENTITY_TABLES:
        expected_next = expected_restarts[table]
        seq_row = pg_conn.execute(
            """
            SELECT
                c.is_identity,
                current_schema() AS current_sch,
                pg_get_serial_sequence(%s, 'id') AS seq_name
            FROM information_schema.columns c
            WHERE c.table_schema = current_schema()
              AND c.table_name = %s
              AND c.column_name = 'id';
            """,
            (table, table),
        ).fetchone()
        if seq_row is None or str(seq_row.get("is_identity") or "").upper() != "YES":
            raise MigrationError(f"Identity metadata check failed on '{table}.id'.")
        seq_name = seq_row.get("seq_name")
        current_sch = str(seq_row.get("current_sch") or "public").strip().strip('"')
        if not isinstance(seq_name, str) or not seq_name.strip():
            raise MigrationError(f"Missing identity sequence for '{table}.id'.")

        if "." in seq_name:
            raw_schema, raw_seq = seq_name.split(".", 1)
            seq_schema = raw_schema.strip().strip('"')
            seq_ident = raw_seq.strip().strip('"')
        else:
            seq_schema = current_sch
            seq_ident = seq_name.strip().strip('"')

        if not seq_schema or not seq_ident:
            raise MigrationError(f"Invalid identity sequence name for '{table}.id'.")

        # Confirm sequence exists via valid PostgreSQL 18 pg_sequences columns (no is_called column)
        cat_row = pg_conn.execute(
            """
            SELECT schemaname, sequencename, last_value
            FROM pg_sequences
            WHERE schemaname = %s
              AND sequencename = %s;
            """,
            (seq_schema, seq_ident),
        ).fetchone()
        if cat_row is None:
            raise MigrationError(
                f"Identity sequence '{seq_ident}' for '{table}.id' was not found in pg_sequences."
            )

        # Read (last_value, is_called) directly from the trusted sequence relation
        seq_query = sql_mod.SQL("SELECT last_value, is_called FROM {};").format(
            sql_mod.Identifier(seq_schema, seq_ident)
        )
        seq_state = pg_conn.execute(seq_query).fetchone()
        if seq_state is None:
            raise MigrationError(f"Failed to read sequence state for '{table}.id'.")

        last_val = seq_state.get("last_value")
        if last_val is None or "is_called" not in seq_state:
            raise MigrationError(f"Incomplete sequence state returned for '{table}.id'.")

        is_called = bool(seq_state["is_called"])
        next_generated = (int(last_val) + 1) if is_called else int(last_val)
        if next_generated != expected_next:
            raise MigrationError(
                f"Sequence readiness mismatch on '{table}.id': expected next {expected_next}, "
                f"got {next_generated}."
            )


def run_migration(
    *,
    sqlite_path: Path | None = None,
    database_url: str | None = None,
    backup_dir: Path | None = None,
    confirm_migrate: bool = False,
) -> dict[str, Any]:
    """Execute preflight/backup (dry-run by default) or full atomic SQLite->PostgreSQL migration."""
    cfg = Config.from_env()
    resolved_sqlite = resolve_db_path(sqlite_path if sqlite_path is not None else cfg.DATABASE_PATH)

    backup = create_verified_sqlite_backup(resolved_sqlite, backup_dir=backup_dir)
    exports = export_sqlite_data(resolved_sqlite)

    counts = {table: exports[table].count for table in MIGRATION_TABLES}
    restart_plan = {table: compute_identity_restart_value(exports[table]) for table in IDENTITY_TABLES}

    raw_url = database_url if database_url is not None else cfg.DATABASE_URL
    clean_url = raw_url.strip() if isinstance(raw_url, str) else ""

    if not confirm_migrate:
        redacted = redact_database_url(parse_database_url(clean_url)) if clean_url else None
        return {
            "mode": "dry_run",
            "migrated": False,
            "sourcePath": str(resolved_sqlite),
            "targetRedacted": redacted,
            "backupPath": str(backup.backup_path),
            "backupSha256": backup.sha256,
            "backupBytes": backup.size_bytes,
            "counts": counts,
            "identityRestartPlan": restart_plan,
        }

    if not clean_url:
        raise DatabaseConfigError(
            "DATABASE_URL is required to execute migration. Never falls back to SQLite."
        )

    normalized_pg_url = parse_database_url(clean_url)
    redacted_target = redact_database_url(normalized_pg_url)
    psycopg_mod, dict_row = _import_psycopg_direct()

    try:
        pg_conn = psycopg_mod.connect(
            normalized_pg_url,
            row_factory=dict_row,
            connect_timeout=15,
        )
    except Exception as exc:
        raise DatabaseConnectionError(
            f"Failed to connect directly to PostgreSQL target {redacted_target}."
        ) from exc

    try:
        with closing(pg_conn):
            with pg_conn.transaction():
                pg_conn.execute("SET LOCAL TIME ZONE 'UTC';")
                _verify_postgres_target_schema_and_empty(pg_conn)
                for table in MIGRATION_TABLES:
                    _insert_table_rows(pg_conn, exports[table])
                restarts = _sync_identity_columns(pg_conn, exports)
                _verify_postgres_post_import(pg_conn, exports, restarts)
    except (MigrationError, DatabaseConfigError, DatabaseConnectionError):
        raise
    except Exception as exc:
        raise MigrationError(
            f"PostgreSQL migration failed on {redacted_target} and was rolled back."
        ) from exc

    return {
        "mode": "executed",
        "migrated": True,
        "sourcePath": str(resolved_sqlite),
        "targetRedacted": redacted_target,
        "backupPath": str(backup.backup_path),
        "backupSha256": backup.sha256,
        "backupBytes": backup.size_bytes,
        "counts": counts,
        "identityRestartValues": restarts,
    }


def main(argv: list[str] | None = None) -> int:
    """CLI entry point: runs dry-run preflight/backup by default unless --confirm-migrate is set."""
    parser = argparse.ArgumentParser(
        description="Safely migrate ANIMATRIX SQLite data to PostgreSQL (Neon)."
    )
    parser.add_argument(
        "--sqlite-path",
        type=Path,
        default=None,
        help="Path to source SQLite database (defaults to DATABASE_PATH from environment/config).",
    )
    parser.add_argument(
        "--backup-dir",
        type=Path,
        default=None,
        help="Directory for verified SQLite online backups (defaults to instance/backups).",
    )
    parser.add_argument(
        "--confirm-migrate",
        action="store_true",
        help="Explicitly execute the PostgreSQL migration using DATABASE_URL. Default is dry-run only.",
    )
    args = parser.parse_args(argv)

    try:
        summary = run_migration(
            sqlite_path=args.sqlite_path,
            backup_dir=args.backup_dir,
            confirm_migrate=bool(args.confirm_migrate),
        )
    except (MigrationError, DatabaseConfigError, DatabaseConnectionError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    print(f"Mode: {summary['mode']}")
    print(f"Source SQLite: {summary['sourcePath']}")
    if summary.get("targetRedacted"):
        print(f"Target PostgreSQL: {summary['targetRedacted']}")
    print(f"Backup Path: {summary['backupPath']}")
    print(f"Backup SHA-256: {summary['backupSha256']} ({summary['backupBytes']} bytes)")
    print(f"Table Counts: {summary['counts']}")
    if summary["migrated"]:
        print(f"Identity Restart Values: {summary['identityRestartValues']}")
    else:
        print(f"Planned Identity Restart Values: {summary['identityRestartPlan']}")
        print("Dry-run complete. Re-run with --confirm-migrate and DATABASE_URL set to import.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
