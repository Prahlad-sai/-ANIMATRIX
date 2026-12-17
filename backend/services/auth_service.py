"""Authentication and user account service backed by local SQLite and Werkzeug."""

from __future__ import annotations

import re
import sqlite3
from typing import Any

from werkzeug.security import check_password_hash, generate_password_hash

try:
    from backend.database import (
        DatabaseManager,
        get_constraint_name,
        get_integrity_error_types,
        is_unique_violation,
    )
except ImportError:
    from database import (
        DatabaseManager,
        get_constraint_name,
        get_integrity_error_types,
        is_unique_violation,
    )

EMAIL_PATTERN = re.compile(
    r"^[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@"
    r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    r"(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$"
)
USERNAME_PATTERN = re.compile(r"^[a-z0-9_]{3,24}$")

MIN_PASSWORD_LENGTH = 8
MAX_PASSWORD_LENGTH = 128
MAX_EMAIL_LENGTH = 254
MAX_DISPLAY_NAME_LENGTH = 50
MAX_BIO_LENGTH = 300

# Precomputed dummy hash used when an email is not found so login timing stays consistent.
_DUMMY_PASSWORD_HASH = generate_password_hash("animatrix-timing-guard-placeholder")


class AuthError(Exception):
    """Base error for authentication and account operations."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "AUTH_ERROR",
        status_code: int = 400,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code


class AuthValidationError(AuthError):
    """Raised when auth input fails validation."""

    def __init__(self, message: str, *, code: str = "VALIDATION_ERROR") -> None:
        super().__init__(message, code=code, status_code=400)


class AuthConflictError(AuthError):
    """Raised when registering a duplicate email or username."""

    def __init__(self, message: str, *, code: str = "CONFLICT") -> None:
        super().__init__(message, code=code, status_code=409)


class AuthUnauthorizedError(AuthError):
    """Raised for invalid credentials or unauthenticated requests."""

    def __init__(
        self,
        message: str = "Authentication required.",
        *,
        code: str = "UNAUTHORIZED",
    ) -> None:
        super().__init__(message, code=code, status_code=401)


class AuthNotFoundError(AuthError):
    """Raised when a requested user or profile record does not exist."""

    def __init__(
        self,
        message: str = "User profile was not found.",
        *,
        code: str = "PROFILE_NOT_FOUND",
    ) -> None:
        super().__init__(message, code=code, status_code=404)


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def normalize_email(raw_email: Any) -> str:
    """Validate and normalize an email address for registration."""
    if not isinstance(raw_email, str):
        raise AuthValidationError("Email must be a string.")
    normalized = raw_email.strip().lower()
    if not normalized or len(normalized) > MAX_EMAIL_LENGTH or _has_control_chars(normalized):
        raise AuthValidationError("Please enter a valid email address.")
    if not EMAIL_PATTERN.fullmatch(normalized):
        raise AuthValidationError("Please enter a valid email address.")
    return normalized


def normalize_username(raw_username: Any) -> str:
    """Validate and normalize a username (3-24 letters, digits, underscores)."""
    if not isinstance(raw_username, str):
        raise AuthValidationError("Username must be a string.")
    normalized = raw_username.strip().lower()
    if not USERNAME_PATTERN.fullmatch(normalized):
        raise AuthValidationError(
            "Username must be 3 to 24 characters using only letters, numbers, and underscores."
        )
    return normalized


def normalize_display_name(raw_display_name: Any) -> str:
    """Validate and normalize a user's public display name."""
    if not isinstance(raw_display_name, str):
        raise AuthValidationError("Display name must be a string.")
    if _has_control_chars(raw_display_name):
        raise AuthValidationError(
            f"Display name must be between 1 and {MAX_DISPLAY_NAME_LENGTH} characters."
        )
    normalized = " ".join(raw_display_name.strip().split())
    if not normalized or len(normalized) > MAX_DISPLAY_NAME_LENGTH:
        raise AuthValidationError(
            f"Display name must be between 1 and {MAX_DISPLAY_NAME_LENGTH} characters."
        )
    return normalized


def normalize_bio(raw_bio: Any) -> str | None:
    """Validate and normalize an optional profile bio, storing blank values as None."""
    if raw_bio is None:
        return None
    if not isinstance(raw_bio, str):
        raise AuthValidationError("Bio must be a string or null.")
    normalized = raw_bio.replace("\r\n", "\n").replace("\r", "\n").strip()
    for ch in normalized:
        code_point = ord(ch)
        if ch == "\n":
            continue
        if code_point < 32 or code_point == 127:
            raise AuthValidationError("Bio contains invalid control characters.")
    if not normalized:
        return None
    if len(normalized) > MAX_BIO_LENGTH:
        raise AuthValidationError(f"Bio must be {MAX_BIO_LENGTH} characters or fewer.")
    return normalized


def validate_password(raw_password: Any) -> str:
    """Validate password length and non-blank content without mutating it."""
    if not isinstance(raw_password, str):
        raise AuthValidationError("Password must be a string.")
    if len(raw_password) < MIN_PASSWORD_LENGTH:
        raise AuthValidationError(
            f"Password must be at least {MIN_PASSWORD_LENGTH} characters long."
        )
    if len(raw_password) > MAX_PASSWORD_LENGTH:
        raise AuthValidationError(
            f"Password must be {MAX_PASSWORD_LENGTH} characters or fewer."
        )
    if not raw_password.strip():
        raise AuthValidationError("Password cannot contain only whitespace.")
    return raw_password


def _format_user_profile(row: sqlite3.Row) -> dict[str, Any]:
    """Build a safe public/self user payload without exposing password hashes."""
    return {
        "id": row["id"],
        "email": row["email"],
        "username": row["username"],
        "displayName": row["display_name"],
        "bio": row["bio"],
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
    }


class AuthService:
    """Handles user registration, login verification, and profile lookups."""

    def __init__(self, db_manager: DatabaseManager) -> None:
        self.db = db_manager

    def register_user(
        self,
        *,
        email: Any,
        password: Any,
        username: Any,
        display_name: Any,
    ) -> dict[str, Any]:
        """Validate inputs, hash password, and create user + profile atomically."""
        clean_email = normalize_email(email)
        clean_username = normalize_username(username)
        clean_display_name = normalize_display_name(display_name)
        valid_password = validate_password(password)
        password_hash = generate_password_hash(valid_password)

        with self.db.transaction() as conn:
            existing_email = conn.execute(
                "SELECT id FROM users WHERE email = ? LIMIT 1;",
                (clean_email,),
            ).fetchone()
            if existing_email is not None:
                raise AuthConflictError(
                    "An account with this email already exists.",
                    code="EMAIL_TAKEN",
                )

            existing_username = conn.execute(
                "SELECT id FROM profiles WHERE username = ? LIMIT 1;",
                (clean_username,),
            ).fetchone()
            if existing_username is not None:
                raise AuthConflictError(
                    "This username is already taken.",
                    code="USERNAME_TAKEN",
                )

            try:
                user_row = conn.execute(
                    """
                    INSERT INTO users (email, password_hash)
                    VALUES (?, ?)
                    RETURNING id;
                    """,
                    (clean_email, password_hash),
                ).fetchone()
                if user_row is None:
                    raise AuthError("User record could not be created.", status_code=500)
                user_id = user_row["id"]
                conn.execute(
                    """
                    INSERT INTO profiles (id, username, display_name, bio)
                    VALUES (?, ?, ?, NULL);
                    """,
                    (user_id, clean_username, clean_display_name),
                )
            except get_integrity_error_types() as exc:
                if not is_unique_violation(exc):
                    raise
                constraint_name = get_constraint_name(exc)
                message = str(exc).lower()
                if (
                    "users_email" in constraint_name
                    or "users.email" in message
                    or "email" in message
                ):
                    raise AuthConflictError(
                        "An account with this email already exists.",
                        code="EMAIL_TAKEN",
                    ) from exc
                if (
                    "profiles_username" in constraint_name
                    or "profiles.username" in message
                    or "username" in message
                ):
                    raise AuthConflictError(
                        "This username is already taken.",
                        code="USERNAME_TAKEN",
                    ) from exc
                raise AuthConflictError("Account already exists.") from exc

            row = conn.execute(
                """
                SELECT
                    u.id,
                    u.email,
                    p.username,
                    p.display_name,
                    p.bio,
                    p.created_at,
                    p.updated_at
                FROM users u
                JOIN profiles p ON p.id = u.id
                WHERE u.id = ?
                LIMIT 1;
                """,
                (user_id,),
            ).fetchone()

        if row is None:
            raise AuthError("User record could not be loaded after registration.", status_code=500)
        return _format_user_profile(row)

    def authenticate_user(self, *, email: Any, password: Any) -> dict[str, Any]:
        """Verify credentials and return the safe user profile or raise generic 401."""
        if not isinstance(email, str) or not isinstance(password, str):
            raise AuthValidationError("Email and password must be strings.")

        normalized_email = email.strip().lower()
        if not normalized_email or not password:
            raise AuthValidationError("Email and password are required.")

        if len(normalized_email) > MAX_EMAIL_LENGTH or len(password) > MAX_PASSWORD_LENGTH:
            check_password_hash(_DUMMY_PASSWORD_HASH, "invalid")
            raise AuthUnauthorizedError(
                "Invalid email or password.",
                code="INVALID_CREDENTIALS",
            )

        with self.db.connection() as conn:
            row = conn.execute(
                """
                SELECT
                    u.id,
                    u.email,
                    u.password_hash,
                    p.username,
                    p.display_name,
                    p.bio,
                    p.created_at,
                    p.updated_at
                FROM users u
                JOIN profiles p ON p.id = u.id
                WHERE u.email = ?
                LIMIT 1;
                """,
                (normalized_email,),
            ).fetchone()

        if row is None:
            check_password_hash(_DUMMY_PASSWORD_HASH, password)
            raise AuthUnauthorizedError(
                "Invalid email or password.",
                code="INVALID_CREDENTIALS",
            )

        if not check_password_hash(row["password_hash"], password):
            raise AuthUnauthorizedError(
                "Invalid email or password.",
                code="INVALID_CREDENTIALS",
            )

        return _format_user_profile(row)

    def get_user_profile(self, user_id: int) -> dict[str, Any] | None:
        """Fetch a safe user profile by user ID, or None if not found."""
        if not isinstance(user_id, int) or isinstance(user_id, bool) or user_id <= 0:
            return None

        with self.db.connection() as conn:
            row = conn.execute(
                """
                SELECT
                    u.id,
                    u.email,
                    p.username,
                    p.display_name,
                    p.bio,
                    p.created_at,
                    p.updated_at
                FROM users u
                JOIN profiles p ON p.id = u.id
                WHERE u.id = ?
                LIMIT 1;
                """,
                (user_id,),
            ).fetchone()

        if row is None:
            return None
        return _format_user_profile(row)

    def update_user_profile(
        self,
        user_id: int,
        *,
        updates: Any,
    ) -> dict[str, Any]:
        """Validate and apply partial displayName/bio updates for an existing user."""
        if not isinstance(user_id, int) or isinstance(user_id, bool) or user_id <= 0:
            raise AuthNotFoundError("User profile was not found.")
        if not isinstance(updates, dict) or not updates:
            raise AuthValidationError(
                "Provide at least one editable profile field ('displayName' or 'bio')."
            )

        allowed_fields = {"displayName", "bio"}
        unknown_fields = set(updates.keys()) - allowed_fields
        if unknown_fields:
            raise AuthValidationError(
                f"Unsupported profile field(s): {', '.join(sorted(unknown_fields))}."
            )

        set_clauses: list[str] = []
        params: list[Any] = []
        if "displayName" in updates:
            set_clauses.append("display_name = ?")
            params.append(normalize_display_name(updates["displayName"]))
        if "bio" in updates:
            set_clauses.append("bio = ?")
            params.append(normalize_bio(updates["bio"]))
        set_clauses.append("updated_at = CURRENT_TIMESTAMP")

        with self.db.transaction() as conn:
            existing = conn.execute(
                """
                SELECT u.id
                FROM users u
                JOIN profiles p ON p.id = u.id
                WHERE u.id = ?
                LIMIT 1;
                """,
                (user_id,),
            ).fetchone()
            if existing is None:
                raise AuthNotFoundError("User profile was not found.")

            conn.execute(
                f"UPDATE profiles SET {', '.join(set_clauses)} WHERE id = ?;",
                [*params, user_id],
            )
            row = conn.execute(
                """
                SELECT
                    u.id,
                    u.email,
                    p.username,
                    p.display_name,
                    p.bio,
                    p.created_at,
                    p.updated_at
                FROM users u
                JOIN profiles p ON p.id = u.id
                WHERE u.id = ?
                LIMIT 1;
                """,
                (user_id,),
            ).fetchone()

        if row is None:
            raise AuthNotFoundError("User profile was not found.")
        return _format_user_profile(row)
