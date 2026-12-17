"""SQLite database connection, initialization, and transaction helpers."""

from __future__ import annotations

from contextlib import closing, contextmanager
from pathlib import Path
import sqlite3
import threading
from typing import Iterator

try:
    from backend.config import PROJECT_ROOT
except ImportError:
    from config import PROJECT_ROOT

SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"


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


class DatabaseManager:
    """Thread-safe SQLite manager with lazy schema initialization and transactions."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = resolve_db_path(db_path)
        self._lock = threading.Lock()
        self._initialized = False

    def ensure_initialized(self) -> Path:
        """Ensure the SQLite file and schema exist before database operations."""
        if self._initialized and self.db_path.exists():
            return self.db_path
        with self._lock:
            if not self._initialized or not self.db_path.exists():
                init_db(self.db_path)
                self._initialized = True
        return self.db_path

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        """Yield a managed SQLite connection without opening a write transaction."""
        self.ensure_initialized()
        with closing(get_connection(self.db_path)) as conn:
            yield conn

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Yield a managed SQLite connection wrapped in an atomic transaction."""
        self.ensure_initialized()
        with closing(get_connection(self.db_path)) as conn:
            try:
                conn.execute("BEGIN;")
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
