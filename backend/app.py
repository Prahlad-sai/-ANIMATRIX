"""ANIMATRIX Flask application entry point."""

from __future__ import annotations

from pathlib import Path

from flask import Flask, jsonify, request, send_from_directory
from werkzeug.middleware.proxy_fix import ProxyFix

try:
    from backend.config import Config, is_production_env, validate_production_config
    from backend.routes import (
        animai_bp,
        anime_bp,
        auth_bp,
        characters_bp,
        community_bp,
        health_bp,
        identify_bp,
        init_animai_services,
        init_auth_services,
        init_community_services,
        init_library_services,
        init_recommendation_services,
        library_bp,
        recommendations_bp,
    )
except ImportError:  # Allows running directly via `python backend/app.py`
    from config import Config, is_production_env, validate_production_config
    from routes import (
        animai_bp,
        anime_bp,
        auth_bp,
        characters_bp,
        community_bp,
        health_bp,
        identify_bp,
        init_animai_services,
        init_auth_services,
        init_community_services,
        init_library_services,
        init_recommendation_services,
        library_bp,
        recommendations_bp,
    )


def create_app(config_object: type[Config] = Config) -> Flask:
    """Create and configure the ANIMATRIX Flask application."""
    frontend_path = Path(config_object.FRONTEND_DIR).resolve()

    app = Flask(
        __name__,
        static_folder=str(frontend_path),
        static_url_path="",
    )
    app.config.from_object(config_object)
    app.json.sort_keys = False
    # Prevent TESTING subclasses of Config from inheriting a live DATABASE_URL from .env
    # unless DATABASE_URL was explicitly declared on that test configuration.
    if bool(app.config.get("TESTING", False)) and "DATABASE_URL" not in getattr(
        config_object, "__dict__", {}
    ):
        app.config["DATABASE_URL"] = None
    validate_production_config(app.config)

    if is_production_env(app.config.get("ENV_NAME")) and bool(
        app.config.get("TRUST_PROXY_HEADERS", False)
    ):
        app.wsgi_app = ProxyFix(
            app.wsgi_app,
            x_for=1,
            x_proto=1,
            x_host=0,
            x_port=0,
            x_prefix=0,
        )

    init_animai_services(app)
    init_auth_services(app)
    init_community_services(app)
    init_library_services(app)
    init_recommendation_services(app)

    app.register_blueprint(health_bp)
    app.register_blueprint(anime_bp)
    app.register_blueprint(identify_bp)
    app.register_blueprint(animai_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(characters_bp)
    app.register_blueprint(community_bp)
    app.register_blueprint(library_bp)
    app.register_blueprint(recommendations_bp)

    @app.get("/")
    def serve_landing():
        """Serve the ANIMATRIX landing page."""
        return send_from_directory(str(frontend_path), "index.html")

    @app.get("/home")
    def serve_home():
        """Serve the ANIMATRIX Explore dashboard."""
        return send_from_directory(str(frontend_path), "home.html")

    @app.errorhandler(413)
    def handle_payload_too_large(error):
        """Return JSON when a request exceeds Flask's MAX_CONTENT_LENGTH limit."""
        if request.path.startswith("/api/"):
            max_bytes = app.config.get("IDENTIFY_MAX_IMAGE_BYTES", 8 * 1024 * 1024)
            limit_mb = max(1, round(max_bytes / (1024 * 1024)))
            return (
                jsonify(
                    {
                        "ok": False,
                        "error": {
                            "code": "PAYLOAD_TOO_LARGE",
                            "message": f"Uploaded file exceeds the maximum allowed size of {limit_mb} MB.",
                        },
                    }
                ),
                413,
            )
        return error

    @app.errorhandler(404)
    def handle_not_found(error):
        """Return JSON for missing API routes while preserving normal page 404s."""
        if request.path.startswith("/api/"):
            return (
                jsonify(
                    {
                        "ok": False,
                        "error": {
                            "code": "NOT_FOUND",
                            "message": f"Endpoint '{request.path}' was not found.",
                        },
                    }
                ),
                404,
            )
        return error

    @app.errorhandler(405)
    def handle_method_not_allowed(error):
        """Return JSON when an unsupported HTTP method targets an API route."""
        if request.path.startswith("/api/"):
            return (
                jsonify(
                    {
                        "ok": False,
                        "error": {
                            "code": "METHOD_NOT_ALLOWED",
                            "message": f"Method '{request.method}' is not allowed for '{request.path}'.",
                        },
                    }
                ),
                405,
            )
        return error

    @app.errorhandler(500)
    def handle_internal_error(error):
        """Return a safe JSON payload on unexpected API errors."""
        if request.path.startswith("/api/"):
            return (
                jsonify(
                    {
                        "ok": False,
                        "error": {
                            "code": "INTERNAL_ERROR",
                            "message": "An unexpected server error occurred.",
                        },
                    }
                ),
                500,
            )
        return error

    return app


app = create_app()

if __name__ == "__main__":
    app.run(
        host=app.config["HOST"],
        port=app.config["PORT"],
        debug=app.config["DEBUG"],
    )
