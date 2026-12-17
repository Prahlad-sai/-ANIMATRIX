"""Dual-backend database connection, pooling, initialization, and transaction helpers."""

from __future__ import annotations

import atexit
from collections.abc import Iterator, Mapping
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import importlib
from pathlib import Path
import sqlite3
import threading
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse
import weakref

try:
    from backend.config import PROJECT_ROOT
except ImportError:  # Allows running directly via `python backend/app.py`
    from config import PROJECT_ROOT

SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"
POSTGRES_SCHEMA_PATH = Path(__file__).resolve().parent / "schema_postgres.sql"
SUPPORTED_POSTGRES_SCHEMES = frozenset({"postgres", "postgresql"})


class DatabaseConfigError(ValueError):
    """Raised when database configuration or DATABASE_URL is invalid."""


class DatabaseConnectionError(RuntimeError):
    """Raised when connecting to or initializing the configured database fails."""


def redact_database_url(raw_url: str) -> str:
    """Return a credential-free representation of a database URL for safe diagnostics."""
    try:
        parsed = urlparse(raw_url.strip())
    except ValueError:
        return "<invalid-database-url>"

    scheme = parsed.scheme or "unknown"
    host = parsed.hostname or "<unknown-host>"
    port = f":{parsed.port}" if parsed.port else ""
    path = parsed.path or ""
    if parsed.username or parsed.password:
        auth_prefix = "***:***@"
    else:
        auth_prefix = ""
    return f"{scheme}://{auth_prefix}{host}{port}{path}"


def parse_database_url(raw_url: Any) -> str:
    """Validate and normalize a PostgreSQL DATABASE_URL without exposing credentials."""
    if not isinstance(raw_url, str) or not raw_url.strip():
        raise DatabaseConfigError("DATABASE_URL must be a non-empty PostgreSQL URL.")

    clean_url = raw_url.strip()
    if any(ch.isspace() for ch in clean_url):
        raise DatabaseConfigError("DATABASE_URL must not contain whitespace.")

    try:
        parsed = urlparse(clean_url)
    except ValueError as exc:
        raise DatabaseConfigError("DATABASE_URL is malformed.") from exc

    scheme = parsed.scheme.lower()
    if scheme not in SUPPORTED_POSTGRES_SCHEMES:
        raise DatabaseConfigError(
            "Unsupported DATABASE_URL scheme. Only 'postgresql://' and 'postgres://' URLs are supported."
        )

    if not parsed.hostname or not parsed.path.strip("/"):
        raise DatabaseConfigError(
            "Invalid PostgreSQL DATABASE_URL: hostname and database name are required."
        )

    query_pairs = parse_qsl(parsed.query, keep_blank_values=True)
    has_sslmode = any(key.lower() == "sslmode" for key, _ in query_pairs)
    if not has_sslmode:
        query_pairs.append(("sslmode", "require"))

    normalized = parsed._replace(
        scheme="postgresql",
        query=urlencode(query_pairs),
    )
    return urlunparse(normalized)


def _import_psycopg() -> tuple[Any, Any, Any]:
    """Lazily import Psycopg 3 and ConnectionPool so SQLite mode works offline."""
    try:
        psycopg_mod = importlib.import_module("psycopg")
        rows_mod = importlib.import_module("psycopg.rows")
        pool_mod = importlib.import_module("psycopg_pool")
    except ImportError as exc:  # pragma: no cover - covered via mocks when uninstalled
        raise DatabaseConnectionError(
            "PostgreSQL dependencies ('psycopg[binary]' and 'psycopg-pool') are not installed."
        ) from exc

    return psycopg_mod, rows_mod.dict_row, pool_mod.ConnectionPool


def _import_psycopg_errors() -> Any | None:
    """Return psycopg.errors module if Psycopg is installed, otherwise None."""
    try:
        return importlib.import_module("psycopg.errors")
    except ImportError:
        return None


def get_integrity_error_types() -> tuple[type[BaseException], ...]:
    """Return active integrity error classes for both SQLite and installed Psycopg."""
    errors_mod = _import_psycopg_errors()
    pg_integrity = getattr(errors_mod, "IntegrityError", None) if errors_mod is not None else None
    if isinstance(pg_integrity, type) and issubclass(pg_integrity, BaseException):
        return (sqlite3.IntegrityError, pg_integrity)
    return (sqlite3.IntegrityError,)


def get_constraint_name(exc: BaseException) -> str:
    """Extract constraint name from Psycopg diagnostic info when available."""
    diag = getattr(exc, "diag", None)
    name = getattr(diag, "constraint_name", None)
    return name.strip().lower() if isinstance(name, str) else ""


def is_unique_violation(exc: BaseException) -> bool:
    """Return True when exc represents a SQLite or PostgreSQL uniqueness violation."""
    errors_mod = _import_psycopg_errors()
    pg_unique = getattr(errors_mod, "UniqueViolation", None) if errors_mod is not None else None
    if isinstance(pg_unique, type) and isinstance(exc, pg_unique):
        return True

    pgcode = getattr(exc, "pgcode", None) or getattr(exc, "sqlstate", None)
    if pgcode == "23505":
        return True

    message = str(exc).lower()
    if isinstance(exc, sqlite3.IntegrityError):
        return "unique" in message

    return "unique" in message or "duplicate key" in message


def _close_manager_from_ref(manager_ref: weakref.ReferenceType["DatabaseManager"]) -> None:
    manager = manager_ref()
    if manager is not None:
        manager.close()


def _normalize_db_value(value: Any) -> Any:
    """Normalize PostgreSQL datetime values to UTC strings matching SQLite formatting."""
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            return value.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        return value.strftime("%Y-%m-%d %H:%M:%S")
    return value


def _translate_qmark_to_percent(sql: str) -> str:
    """Translate unquoted SQLite '?' bind placeholders to PostgreSQL '%s'."""
    out: list[str] = []
    i = 0
    length = len(sql)
    in_single = False
    in_double = False
    in_line_comment = False
    in_block_comment = False

    while i < length:
        ch = sql[i]
        nxt = sql[i + 1] if i + 1 < length else ""

        if in_line_comment:
            out.append("%%" if ch == "%" else ch)
            if ch == "\n":
                in_line_comment = False
            i += 1
            continue

        if in_block_comment:
            out.append("%%" if ch == "%" else ch)
            if ch == "*" and nxt == "/":
                out.append(nxt)
                in_block_comment = False
                i += 2
            else:
                i += 1
            continue

        if in_single:
            if ch == "'":
                out.append(ch)
                if nxt == "'":
                    out.append(nxt)
                    i += 2
                    continue
                in_single = False
            elif ch == "%":
                out.append("%%")
            else:
                out.append(ch)
            i += 1
            continue

        if in_double:
            if ch == '"':
                out.append(ch)
                if nxt == '"':
                    out.append(nxt)
                    i += 2
                    continue
                in_double = False
            elif ch == "%":
                out.append("%%")
            else:
                out.append(ch)
            i += 1
            continue

        if ch == "-" and nxt == "-":
            out.append(ch)
            out.append(nxt)
            in_line_comment = True
            i += 2
            continue

        if ch == "/" and nxt == "*":
            out.append(ch)
            out.append(nxt)
            in_block_comment = True
            i += 2
            continue

        if ch == "'":
            in_single = True
            out.append(ch)
            i += 1
            continue

        if ch == '"':
            in_double = True
            out.append(ch)
            i += 1
            continue

        if ch == "%":
            out.append("%%")
            i += 1
            continue

        if ch == "?":
            out.append("%s")
            i += 1
            continue

        out.append(ch)
        i += 1

    return "".join(out)


def _split_sql_statements(schema_sql: str) -> list[str]:
    """Split a DDL SQL script into individual statements outside quotes and comments."""
    statements: list[str] = []
    current: list[str] = []
    i = 0
    length = len(schema_sql)
    in_single = False
    in_double = False
    in_line_comment = False

    while i < length:
        ch = schema_sql[i]
        nxt = schema_sql[i + 1] if i + 1 < length else ""

        if in_line_comment:
            current.append(ch)
            if ch == "\n":
                in_line_comment = False
            i += 1
            continue

        if in_single:
            current.append(ch)
            if ch == "'":
                if nxt == "'":
                    current.append(nxt)
                    i += 2
                    continue
                in_single = False
            i += 1
            continue

        if in_double:
            current.append(ch)
            if ch == '"':
                if nxt == '"':
                    current.append(nxt)
                    i += 2
                    continue
                in_double = False
            i += 1
            continue

        if ch == "-" and nxt == "-":
            in_line_comment = True
            current.append(ch)
            current.append(nxt)
            i += 2
            continue

        if ch == "'":
            in_single = True
            current.append(ch)
            i += 1
            continue

        if ch == '"':
            in_double = True
            current.append(ch)
            i += 1
            continue

        if ch == ";":
            stmt = "".join(current).strip()
            if stmt:
                statements.append(stmt)
            current = []
            i += 1
            continue

        current.append(ch)
        i += 1

    trailing = "".join(current).strip()
    if trailing:
        statements.append(trailing)
    return statements


class CompatRow(Mapping[str, Any]):
    """Row wrapper supporting both sqlite3.Row column-name and positional lookup."""

    def __init__(self, row_data: Mapping[str, Any]) -> None:
        self._data: dict[str, Any] = {
            str(key): _normalize_db_value(val) for key, val in row_data.items()
        }
        self._values: tuple[Any, ...] = tuple(self._data.values())

    def __getitem__(self, key: str | int) -> Any:
        if isinstance(key, int) and not isinstance(key, bool):
            return self._values[key]
        return self._data[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._data)

    def __len__(self) -> int:
        return len(self._data)

    def keys(self):  # type: ignore[override]
        return self._data.keys()


class PostgresCursorWrapper:
    """Thin cursor wrapper normalizing Psycopg dict_row outputs to CompatRow."""

    def __init__(self, cursor: Any) -> None:
        self._cursor = cursor

    @property
    def rowcount(self) -> int:
        return int(getattr(self._cursor, "rowcount", -1))

    @property
    def lastrowid(self) -> Any:
        return getattr(self._cursor, "lastrowid", None)

    @staticmethod
    def _wrap_row(row: Any) -> Any:
        if row is None:
            return None
        if isinstance(row, Mapping):
            return CompatRow(row)
        return row

    def fetchone(self) -> Any:
        return self._wrap_row(self._cursor.fetchone())

    def fetchall(self) -> list[Any]:
        return [self._wrap_row(row) for row in self._cursor.fetchall()]

    def fetchmany(self, size: int = 1) -> list[Any]:
        return [self._wrap_row(row) for row in self._cursor.fetchmany(size)]


class PostgresConnectionWrapper:
    """Thin connection wrapper providing sqlite3-like execute() over Psycopg 3."""

    def __init__(self, raw_conn: Any) -> None:
        self._conn = raw_conn

    def execute(self, sql: str, params: Any = None) -> PostgresCursorWrapper:
        pg_sql = _translate_qmark_to_percent(sql)
        if params is None:
            bound_params: tuple[Any, ...] = ()
        else:
            bound_params = tuple(params)
        cursor = self._conn.execute(pg_sql, bound_params)
        return PostgresCursorWrapper(cursor)

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()


def resolve_db_path(db_path: str | Path) -> Path:
    """Resolve a configured SQLite path relative to the project root."""
    path = Path(db_path).expanduser()
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    return path.resolve()


def get_connection(db_path: str | Path) -> sqlite3.Connection:
    """Open a SQLite connection with row factory and foreign keys enabled."""
    raw_path = str(db_path).strip()
    if raw_path == ":memory:":
        target = ":memory:"
    else:
        resolved = resolve_db_path(db_path)
        resolved.parent.mkdir(parents=True, exist_ok=True)
        target = str(resolved)

    conn = sqlite3.connect(target, timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db(db_path: str | Path) -> Path:
    """Initialize the SQLite schema idempotently at the given path."""
    resolved = resolve_db_path(db_path)
    schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")
    with closing(get_connection(resolved)) as conn:
        conn.executescript(schema_sql)
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.commit()
    return resolved


def init_postgres_schema(raw_conn: Any) -> None:
    """Initialize the PostgreSQL schema idempotently on an open Psycopg connection."""
    schema_sql = POSTGRES_SCHEMA_PATH.read_text(encoding="utf-8")
    statements = _split_sql_statements(schema_sql)
    for stmt in statements:
        raw_conn.execute(stmt)


class DatabaseManager:
    """Thread-safe dual-backend database manager for SQLite and Neon PostgreSQL."""

    def __init__(
        self,
        db_path: str | Path | None = None,
        *,
        database_url: str | None = None,
        pool_min_size: int = 0,
        pool_max_size: int = 4,
        connect_timeout: int = 10,
        pool_timeout: float = 15.0,
        max_idle: float = 240.0,
    ) -> None:
        self._lock = threading.RLock()
        self._initialized = False
        self._pool: Any = None
        self._shutdown_registered = False

        clean_url = database_url.strip() if isinstance(database_url, str) else ""
        if database_url is not None and not isinstance(database_url, str):
            raise DatabaseConfigError("DATABASE_URL must be a string when provided.")

        if clean_url:
            self.backend = "postgres"
            self.database_url: str | None = parse_database_url(clean_url)
            self.db_path: Path | None = None
        else:
            if db_path is None or (isinstance(db_path, str) and not db_path.strip()):
                raise DatabaseConfigError(
                    "SQLite db_path is required when DATABASE_URL is not configured."
                )
            self.backend = "sqlite"
            self.database_url = None
            self.db_path = resolve_db_path(db_path)

        self.pool_min_size = max(0, int(pool_min_size))
        self.pool_max_size = max(1, int(pool_max_size))
        self.connect_timeout = max(1, int(connect_timeout))
        self.pool_timeout = max(1.0, float(pool_timeout))
        self.max_idle = max(10.0, float(max_idle))

    @classmethod
    def from_config(cls, config_map: Mapping[str, Any]) -> "DatabaseManager":
        """Construct a DatabaseManager from Flask/Config settings, never falling back silently."""
        raw_url = config_map.get("DATABASE_URL")
        if isinstance(raw_url, str) and raw_url.strip():
            return cls(
                database_url=raw_url,
                pool_min_size=int(config_map.get("DB_POOL_MIN_SIZE", 0)),
                pool_max_size=int(config_map.get("DB_POOL_MAX_SIZE", 4)),
                connect_timeout=int(config_map.get("DB_CONNECT_TIMEOUT_SECONDS", 10)),
                pool_timeout=float(config_map.get("DB_POOL_TIMEOUT_SECONDS", 15.0)),
                max_idle=float(config_map.get("DB_POOL_MAX_IDLE_SECONDS", 240.0)),
            )
        if raw_url is not None and not isinstance(raw_url, str):
            raise DatabaseConfigError("DATABASE_URL must be a string when configured.")

        return cls(db_path=config_map["DATABASE_PATH"])

    def _get_pool(self) -> Any:
        """Lazily create and return the PostgreSQL ConnectionPool."""
        if self.backend != "postgres" or not self.database_url:
            raise DatabaseConfigError("PostgreSQL pool requested while SQLite backend is active.")

        if self._pool is not None:
            return self._pool

        with self._lock:
            if self._pool is None:
                _, dict_row, pool_cls = _import_psycopg()
                safe_target = redact_database_url(self.database_url)
                try:
                    self._pool = pool_cls(
                        conninfo=self.database_url,
                        min_size=self.pool_min_size,
                        max_size=self.pool_max_size,
                        timeout=self.pool_timeout,
                        max_idle=self.max_idle,
                        max_lifetime=1800.0,
                        check=pool_cls.check_connection,
                        kwargs={
                            "row_factory": dict_row,
                            "connect_timeout": self.connect_timeout,
                        },
                        open=True,
                    )
                    if not self._shutdown_registered:
                        atexit.register(_close_manager_from_ref, weakref.ref(self))
                        self._shutdown_registered = True
                except Exception as exc:
                    raise DatabaseConnectionError(
                        f"Failed to initialize PostgreSQL connection pool for {safe_target}."
                    ) from exc
        return self._pool

    def close(self) -> None:
        """Close the active PostgreSQL connection pool if open."""
        with self._lock:
            pool = self._pool
            self._pool = None
        if pool is not None:
            pool.close()

    def ensure_initialized(self) -> Path | None:
        """Ensure the active database schema exists before operations."""
        if self.backend == "sqlite":
            assert self.db_path is not None
            if self._initialized and self.db_path.exists():
                return self.db_path
            with self._lock:
                if not self._initialized or not self.db_path.exists():
                    init_db(self.db_path)
                    self._initialized = True
            return self.db_path

        if self._initialized:
            return None

        with self._lock:
            if not self._initialized:
                pool = self._get_pool()
                safe_target = redact_database_url(self.database_url or "")
                try:
                    with pool.connection() as raw_conn:
                        if hasattr(raw_conn, "transaction"):
                            with raw_conn.transaction():
                                init_postgres_schema(raw_conn)
                        else:
                            try:
                                init_postgres_schema(raw_conn)
                                raw_conn.commit()
                            except Exception:
                                raw_conn.rollback()
                                raise
                except DatabaseConfigError:
                    raise
                except Exception as exc:
                    raise DatabaseConnectionError(
                        f"Failed to initialize PostgreSQL schema on {safe_target}."
                    ) from exc
                self._initialized = True
        return None

    @contextmanager
    def connection(self) -> Iterator[Any]:
        """Yield a managed database connection without opening a write transaction."""
        self.ensure_initialized()
        if self.backend == "sqlite":
            assert self.db_path is not None
            with closing(get_connection(self.db_path)) as conn:
                yield conn
            return

        pool = self._get_pool()
        safe_target = redact_database_url(self.database_url or "")
        try:
            cm = pool.connection()
            raw_conn = cm.__enter__()
        except Exception as exc:
            raise DatabaseConnectionError(
                f"Failed to acquire PostgreSQL connection from {safe_target}."
            ) from exc

        try:
            yield PostgresConnectionWrapper(raw_conn)
            if not getattr(raw_conn, "autocommit", False):
                raw_conn.rollback()
        except Exception as exc:
            try:
                if not getattr(raw_conn, "autocommit", False):
                    raw_conn.rollback()
            finally:
                cm.__exit__(type(exc), exc, exc.__traceback__)
            raise
        else:
            cm.__exit__(None, None, None)

    @contextmanager
    def transaction(self) -> Iterator[Any]:
        """Yield a managed database connection wrapped in an atomic transaction."""
        self.ensure_initialized()
        if self.backend == "sqlite":
            assert self.db_path is not None
            with closing(get_connection(self.db_path)) as conn:
                try:
                    conn.execute("BEGIN;")
                    yield conn
                    conn.commit()
                except Exception:
                    conn.rollback()
                    raise
            return

        pool = self._get_pool()
        safe_target = redact_database_url(self.database_url or "")
        try:
            cm = pool.connection()
            raw_conn = cm.__enter__()
        except Exception as exc:
            raise DatabaseConnectionError(
                f"Failed to acquire PostgreSQL connection for transaction on {safe_target}."
            ) from exc

        try:
            if hasattr(raw_conn, "transaction"):
                with raw_conn.transaction():
                    yield PostgresConnectionWrapper(raw_conn)
            else:
                try:
                    yield PostgresConnectionWrapper(raw_conn)
                    raw_conn.commit()
                except Exception:
                    raw_conn.rollback()
                    raise
        except Exception as exc:
            cm.__exit__(type(exc), exc, exc.__traceback__)
            raise
        else:
            cm.__exit__(None, None, None)
