"""Configuration loader for the ANIMATRIX Flask backend."""

from __future__ import annotations

import os
from datetime import timedelta
from pathlib import Path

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


class Config:
    """Base application configuration sourced from environment variables."""

    ENV_NAME: str = os.getenv("FLASK_ENV", "development").strip() or "development"
    DEBUG: bool = _get_bool("FLASK_DEBUG", default=False)
    HOST: str = os.getenv("FLASK_HOST", "127.0.0.1").strip() or "127.0.0.1"
    PORT: int = _get_int("FLASK_PORT", default=5000, minimum=1)
    REQUEST_TIMEOUT_SECONDS: int = _get_int("REQUEST_TIMEOUT_SECONDS", default=10, minimum=1)
    FRONTEND_DIR: str = str(FRONTEND_DIR)

    # Screenshot upload & trace.moe integration settings
    IDENTIFY_MAX_IMAGE_BYTES: int = _get_int(
        "IDENTIFY_MAX_UPLOAD_BYTES",
        default=DEFAULT_MAX_IMAGE_BYTES,
        minimum=1024,
    )
    MAX_CONTENT_LENGTH: int = IDENTIFY_MAX_IMAGE_BYTES + MULTIPART_OVERHEAD_BYTES
    TRACE_MOE_API_URL: str = (
        os.getenv("TRACE_MOE_API_URL", "https://api.trace.moe/search").strip()
        or "https://api.trace.moe/search"
    )
    TRACE_MOE_TIMEOUT_SECONDS: int = _get_int("TRACE_MOE_TIMEOUT_SECONDS", default=20, minimum=1)
    TRACE_MOE_API_KEY: str = os.getenv("TRACE_MOE_API_KEY", "").strip()
    IDENTIFY_MIN_SIMILARITY: float = _get_float(
        "IDENTIFY_MIN_SIMILARITY",
        default=0.87,
        minimum=0.0,
        maximum=1.0,
    )
    IDENTIFY_ALLOW_ADULT: bool = _get_bool("IDENTIFY_ALLOW_ADULT", default=False)
    IDENTIFY_RATE_LIMIT_PER_MINUTE: int = _get_int(
        "IDENTIFY_RATE_LIMIT_PER_MINUTE",
        default=5,
        minimum=1,
    )

    # Google Gemini / ANIMAI assistant settings (server-side only)
    GEMINI_API_KEY: str = os.getenv("GEMINI_API_KEY", "").strip()
    GEMINI_MODEL: str = os.getenv("GEMINI_MODEL", "gemini-3.8-flash").strip() or "gemini-3.8-flash"
    GEMINI_TIMEOUT_SECONDS: int = _get_int("GEMINI_TIMEOUT_SECONDS", default=60, minimum=5)
    GEMINI_MAX_OUTPUT_TOKENS: int = _get_int("GEMINI_MAX_OUTPUT_TOKENS", default=512, minimum=32)
    ANIMAI_RATE_LIMIT_PER_MINUTE: int = _get_int(
        "ANIMAI_RATE_LIMIT_PER_MINUTE",
        default=10,
        minimum=1,
    )

    # Local SQLite database & Flask session authentication settings
    DATABASE_PATH: str = (
        os.getenv("DATABASE_PATH", "").strip()
        or str(PROJECT_ROOT / "instance" / "animatrix.db")
    )
    SECRET_KEY: str | None = os.getenv("FLASK_SECRET_KEY", "").strip() or None
    SESSION_COOKIE_HTTPONLY: bool = True
    SESSION_COOKIE_SAMESITE: str = "Lax"
    SESSION_COOKIE_SECURE: bool = _get_bool("SESSION_COOKIE_SECURE", default=False)
    PERMANENT_SESSION_LIFETIME: timedelta = timedelta(days=7)
    AUTH_RATE_LIMIT_PER_MINUTE: int = _get_int(
        "AUTH_RATE_LIMIT_PER_MINUTE",
        default=10,
        minimum=1,
    )
    COMMUNITY_WRITE_RATE_LIMIT_PER_MINUTE: int = _get_int(
        "COMMUNITY_WRITE_RATE_LIMIT_PER_MINUTE",
        default=30,
        minimum=1,
    )
