"""Configuration loader for the ANIMATRIX Flask backend."""

from __future__ import annotations

import os
from collections.abc import Mapping
from datetime import timedelta
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BACKEND_DIR.parent
FRONTEND_DIR = PROJECT_ROOT / "frontend"

# Load local environment variables from .env at the project root if present.
load_dotenv(PROJECT_ROOT / ".env")

DEFAULT_MAX_IMAGE_BYTES = 8 * 1024 * 1024  # 8 MB
MULTIPART_OVERHEAD_BYTES = 64 * 1024  # 64 KB buffer for multipart/form-data headers


def _get_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _get_int(name: str, default: int, minimum: int = 1) -> int:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        value = int(raw.strip())
    except ValueError:
        return default
    return value if value >= minimum else default


def _get_float(name: str, default: float, minimum: float = 0.0, maximum: float = 1.0) -> float:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        value = float(raw.strip())
    except ValueError:
        return default
    if value < minimum or value > maximum:
        return default
    return value


def is_production_env(env_name: str | None) -> bool:
    """Return True when the configured runtime environment is production."""
    return isinstance(env_name, str) and env_name.strip().lower() == "production"


def validate_production_config(config_map: Mapping[str, Any]) -> None:
    """Fail fast when production is launched with insecure or missing settings."""
    if not is_production_env(config_map.get("ENV_NAME")):
        return

    secret_key = config_map.get("SECRET_KEY")
    if not isinstance(secret_key, str) or not secret_key.strip():
        raise RuntimeError(
            "FLASK_SECRET_KEY must be set to a non-empty secret in production."
        )

    if bool(config_map.get("DEBUG", False)):
        raise RuntimeError("FLASK_DEBUG must be false in production.")

    if not bool(config_map.get("SESSION_COOKIE_SECURE", False)):
        raise RuntimeError("SESSION_COOKIE_SECURE must be true in production.")

    if not bool(config_map.get("SESSION_COOKIE_HTTPONLY", False)):
        raise RuntimeError("SESSION_COOKIE_HTTPONLY must be true in production.")

    if config_map.get("SESSION_COOKIE_SAMESITE") != "Lax":
        raise RuntimeError("SESSION_COOKIE_SAMESITE must be 'Lax' in production.")


def _build_config_attributes() -> dict[str, Any]:
    """Read current environment variables into Config attribute values."""
    env_name = os.getenv("FLASK_ENV", "development").strip() or "development"
    production = is_production_env(env_name)
    identify_max_image_bytes = _get_int(
        "IDENTIFY_MAX_UPLOAD_BYTES",
        default=DEFAULT_MAX_IMAGE_BYTES,
        minimum=1024,
    )
    return {
        "ENV_NAME": env_name,
        "DEBUG": _get_bool("FLASK_DEBUG", default=False),
        "HOST": os.getenv("FLASK_HOST", "127.0.0.1").strip() or "127.0.0.1",
        "PORT": _get_int("FLASK_PORT", default=5000, minimum=1),
        "REQUEST_TIMEOUT_SECONDS": _get_int("REQUEST_TIMEOUT_SECONDS", default=10, minimum=1),
        "FRONTEND_DIR": str(FRONTEND_DIR),
        "TRUST_PROXY_HEADERS": _get_bool("TRUST_PROXY_HEADERS", default=False),
        # Screenshot upload & trace.moe integration settings
        "IDENTIFY_MAX_IMAGE_BYTES": identify_max_image_bytes,
        "MAX_CONTENT_LENGTH": identify_max_image_bytes + MULTIPART_OVERHEAD_BYTES,
        "TRACE_MOE_API_URL": (
            os.getenv("TRACE_MOE_API_URL", "https://api.trace.moe/search").strip()
            or "https://api.trace.moe/search"
        ),
        "TRACE_MOE_TIMEOUT_SECONDS": _get_int("TRACE_MOE_TIMEOUT_SECONDS", default=20, minimum=1),
        "TRACE_MOE_API_KEY": os.getenv("TRACE_MOE_API_KEY", "").strip(),
        "IDENTIFY_MIN_SIMILARITY": _get_float(
            "IDENTIFY_MIN_SIMILARITY",
            default=0.87,
            minimum=0.0,
            maximum=1.0,
        ),
        "IDENTIFY_ALLOW_ADULT": _get_bool("IDENTIFY_ALLOW_ADULT", default=False),
        "IDENTIFY_RATE_LIMIT_PER_MINUTE": _get_int(
            "IDENTIFY_RATE_LIMIT_PER_MINUTE",
            default=5,
            minimum=1,
        ),
        # Google Gemini / ANIMAI assistant settings (server-side only)
        "GEMINI_API_KEY": os.getenv("GEMINI_API_KEY", "").strip(),
        "GEMINI_MODEL": os.getenv("GEMINI_MODEL", "gemini-3.8-flash").strip() or "gemini-3.8-flash",
        "GEMINI_TIMEOUT_SECONDS": _get_int("GEMINI_TIMEOUT_SECONDS", default=60, minimum=5),
        "GEMINI_MAX_OUTPUT_TOKENS": _get_int("GEMINI_MAX_OUTPUT_TOKENS", default=512, minimum=32),
        "ANIMAI_RATE_LIMIT_PER_MINUTE": _get_int(
            "ANIMAI_RATE_LIMIT_PER_MINUTE",
            default=10,
            minimum=1,
        ),
        # Local SQLite database, PostgreSQL (Neon), & Flask session authentication settings
        "DATABASE_PATH": (
            os.getenv("DATABASE_PATH", "").strip()
            or str(PROJECT_ROOT / "instance" / "animatrix.db")
        ),
        "DATABASE_URL": os.getenv("DATABASE_URL", "").strip() or None,
        "DB_POOL_MIN_SIZE": _get_int("DB_POOL_MIN_SIZE", default=0, minimum=0),
        "DB_POOL_MAX_SIZE": _get_int("DB_POOL_MAX_SIZE", default=4, minimum=1),
        "DB_CONNECT_TIMEOUT_SECONDS": _get_int("DB_CONNECT_TIMEOUT_SECONDS", default=10, minimum=1),
        "DB_POOL_TIMEOUT_SECONDS": float(_get_int("DB_POOL_TIMEOUT_SECONDS", default=15, minimum=1)),
        "DB_POOL_MAX_IDLE_SECONDS": float(_get_int("DB_POOL_MAX_IDLE_SECONDS", default=240, minimum=10)),
        "SECRET_KEY": os.getenv("FLASK_SECRET_KEY", "").strip() or None,
        "SESSION_COOKIE_HTTPONLY": True,
        "SESSION_COOKIE_SAMESITE": "Lax",
        "SESSION_COOKIE_SECURE": _get_bool("SESSION_COOKIE_SECURE", default=production),
        "PERMANENT_SESSION_LIFETIME": timedelta(days=7),
        "AUTH_RATE_LIMIT_PER_MINUTE": _get_int(
            "AUTH_RATE_LIMIT_PER_MINUTE",
            default=10,
            minimum=1,
        ),
        "COMMUNITY_WRITE_RATE_LIMIT_PER_MINUTE": _get_int(
            "COMMUNITY_WRITE_RATE_LIMIT_PER_MINUTE",
            default=30,
            minimum=1,
        ),
    }


_INITIAL_CONFIG = _build_config_attributes()


class Config:
    """Base application configuration sourced from environment variables."""

    ENV_NAME: str = _INITIAL_CONFIG["ENV_NAME"]
    DEBUG: bool = _INITIAL_CONFIG["DEBUG"]
    HOST: str = _INITIAL_CONFIG["HOST"]
    PORT: int = _INITIAL_CONFIG["PORT"]
    REQUEST_TIMEOUT_SECONDS: int = _INITIAL_CONFIG["REQUEST_TIMEOUT_SECONDS"]
    FRONTEND_DIR: str = _INITIAL_CONFIG["FRONTEND_DIR"]
    TRUST_PROXY_HEADERS: bool = _INITIAL_CONFIG["TRUST_PROXY_HEADERS"]

    # Screenshot upload & trace.moe integration settings
    IDENTIFY_MAX_IMAGE_BYTES: int = _INITIAL_CONFIG["IDENTIFY_MAX_IMAGE_BYTES"]
    MAX_CONTENT_LENGTH: int = _INITIAL_CONFIG["MAX_CONTENT_LENGTH"]
    TRACE_MOE_API_URL: str = _INITIAL_CONFIG["TRACE_MOE_API_URL"]
    TRACE_MOE_TIMEOUT_SECONDS: int = _INITIAL_CONFIG["TRACE_MOE_TIMEOUT_SECONDS"]
    TRACE_MOE_API_KEY: str = _INITIAL_CONFIG["TRACE_MOE_API_KEY"]
    IDENTIFY_MIN_SIMILARITY: float = _INITIAL_CONFIG["IDENTIFY_MIN_SIMILARITY"]
    IDENTIFY_ALLOW_ADULT: bool = _INITIAL_CONFIG["IDENTIFY_ALLOW_ADULT"]
    IDENTIFY_RATE_LIMIT_PER_MINUTE: int = _INITIAL_CONFIG["IDENTIFY_RATE_LIMIT_PER_MINUTE"]

    # Google Gemini / ANIMAI assistant settings (server-side only)
    GEMINI_API_KEY: str = _INITIAL_CONFIG["GEMINI_API_KEY"]
    GEMINI_MODEL: str = _INITIAL_CONFIG["GEMINI_MODEL"]
    GEMINI_TIMEOUT_SECONDS: int = _INITIAL_CONFIG["GEMINI_TIMEOUT_SECONDS"]
    GEMINI_MAX_OUTPUT_TOKENS: int = _INITIAL_CONFIG["GEMINI_MAX_OUTPUT_TOKENS"]
    ANIMAI_RATE_LIMIT_PER_MINUTE: int = _INITIAL_CONFIG["ANIMAI_RATE_LIMIT_PER_MINUTE"]

    # Local SQLite database, PostgreSQL (Neon), & Flask session authentication settings
    DATABASE_PATH: str = _INITIAL_CONFIG["DATABASE_PATH"]
    DATABASE_URL: str | None = _INITIAL_CONFIG["DATABASE_URL"]
    DB_POOL_MIN_SIZE: int = _INITIAL_CONFIG["DB_POOL_MIN_SIZE"]
    DB_POOL_MAX_SIZE: int = _INITIAL_CONFIG["DB_POOL_MAX_SIZE"]
    DB_CONNECT_TIMEOUT_SECONDS: int = _INITIAL_CONFIG["DB_CONNECT_TIMEOUT_SECONDS"]
    DB_POOL_TIMEOUT_SECONDS: float = _INITIAL_CONFIG["DB_POOL_TIMEOUT_SECONDS"]
    DB_POOL_MAX_IDLE_SECONDS: float = _INITIAL_CONFIG["DB_POOL_MAX_IDLE_SECONDS"]
    SECRET_KEY: str | None = _INITIAL_CONFIG["SECRET_KEY"]
    SESSION_COOKIE_HTTPONLY: bool = _INITIAL_CONFIG["SESSION_COOKIE_HTTPONLY"]
    SESSION_COOKIE_SAMESITE: str = _INITIAL_CONFIG["SESSION_COOKIE_SAMESITE"]
    SESSION_COOKIE_SECURE: bool = _INITIAL_CONFIG["SESSION_COOKIE_SECURE"]
    PERMANENT_SESSION_LIFETIME: timedelta = _INITIAL_CONFIG["PERMANENT_SESSION_LIFETIME"]
    AUTH_RATE_LIMIT_PER_MINUTE: int = _INITIAL_CONFIG["AUTH_RATE_LIMIT_PER_MINUTE"]
    COMMUNITY_WRITE_RATE_LIMIT_PER_MINUTE: int = _INITIAL_CONFIG["COMMUNITY_WRITE_RATE_LIMIT_PER_MINUTE"]

    @classmethod
    def from_env(cls) -> type["Config"]:
        """Build a fresh Config subclass from the current process environment."""
        attrs = _build_config_attributes()
        return type("RuntimeConfig", (cls,), attrs)
