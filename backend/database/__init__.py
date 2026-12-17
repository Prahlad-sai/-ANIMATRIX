"""Database package for ANIMATRIX (SQLite and Neon PostgreSQL)."""

from .connection import (
    DatabaseConfigError,
    DatabaseConnectionError,
    DatabaseManager,
    get_connection,
    get_constraint_name,
    get_integrity_error_types,
    init_db,
    init_postgres_schema,
    is_unique_violation,
    parse_database_url,
    redact_database_url,
    resolve_db_path,
)

__all__ = [
    "DatabaseConfigError",
    "DatabaseConnectionError",
    "DatabaseManager",
    "get_connection",
    "get_constraint_name",
    "get_integrity_error_types",
    "init_db",
    "init_postgres_schema",
    "is_unique_violation",
    "parse_database_url",
    "redact_database_url",
    "resolve_db_path",
]
