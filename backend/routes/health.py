"""Health check blueprint for the ANIMATRIX backend."""

from __future__ import annotations

from flask import Blueprint, current_app, jsonify

health_bp = Blueprint("health", __name__, url_prefix="/api")


@health_bp.get("/health")
def health_check():
    """Confirm backend availability and active runtime configuration."""
    return (
        jsonify(
            {
                "ok": True,
                "service": "animatrix-backend",
                "status": "healthy",
                "environment": current_app.config.get("ENV_NAME", "development"),
            }
        ),
        200,
    )
