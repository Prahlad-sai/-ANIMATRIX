"""Flask route blueprints package for ANIMATRIX."""

from .animai import animai_bp, init_animai_services
from .anime import anime_bp
from .auth import auth_bp, init_auth_services
from .characters import characters_bp
from .community import community_bp, init_community_services
from .health import health_bp
from .identify import identify_bp
from .library import init_library_services, library_bp
from .recommendations import init_recommendation_services, recommendations_bp

__all__ = [
    "animai_bp",
    "anime_bp",
    "auth_bp",
    "characters_bp",
    "community_bp",
    "health_bp",
    "identify_bp",
    "init_animai_services",
    "init_auth_services",
    "init_community_services",
    "init_library_services",
    "init_recommendation_services",
    "library_bp",
    "recommendations_bp",
]
