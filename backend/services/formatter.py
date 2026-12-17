"""Response formatting helpers for normalizing AniList GraphQL payloads."""

from __future__ import annotations

import html
import re
from typing import Any

_HTML_BR_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_MULTI_NEWLINE_RE = re.compile(r"\n{3,}")
_SPOILER_RE = re.compile(r"~!.*?!~", re.DOTALL)
_UNCLOSED_SPOILER_RE = re.compile(r"~!.*$", re.DOTALL)

_CHARACTER_ROLE_LABELS = {
    "MAIN": "Main",
    "SUPPORTING": "Supporting",
    "BACKGROUND": "Background",
}

_STAFF_LANGUAGE_LABELS = {
    "JAPANESE": "Japanese",
    "ENGLISH": "English",
    "KOREAN": "Korean",
    "ITALIAN": "Italian",
    "SPANISH": "Spanish",
    "PORTUGUESE": "Portuguese",
    "PORTUGUESE_BR": "Portuguese (BR)",
    "FRENCH": "French",
    "GERMAN": "German",
    "HEBREW": "Hebrew",
    "HUNGARIAN": "Hungarian",
    "CHINESE": "Chinese",
}

_STATUS_LABELS = {
    "FINISHED": "Finished",
    "RELEASING": "Airing",
    "NOT_YET_RELEASED": "Upcoming",
    "CANCELLED": "Cancelled",
    "HIATUS": "Hiatus",
}

_FORMAT_LABELS = {
    "TV": "TV",
    "TV_SHORT": "TV Short",
    "MOVIE": "Film",
    "SPECIAL": "Special",
    "OVA": "OVA",
    "ONA": "ONA",
    "MUSIC": "Music",
}

_SEASON_LABELS = {
    "WINTER": "Winter",
    "SPRING": "Spring",
    "SUMMER": "Summer",
    "FALL": "Fall",
}


def _safe_str(value: Any, default: str = "") -> str:
    if isinstance(value, str):
        stripped = value.strip()
        return stripped if stripped else default
    return default


def _safe_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    return None


def _safe_url(value: Any) -> str:
    url = _safe_str(value)
    if url.startswith(("https://", "http://")):
        return url
    return ""


def _strip_spoilers(text: str) -> str:
    """Replace AniList ~!...!~ spoiler blocks and unclosed spoiler markers safely."""
    redacted = _SPOILER_RE.sub("[Spoiler hidden]", text)
    redacted = _UNCLOSED_SPOILER_RE.sub("[Spoiler hidden]", redacted)
    return redacted.replace("!~", "")


def _clean_description(
    raw_text: Any,
    *,
    default: str = "No synopsis available.",
    strip_spoilers: bool = False,
) -> str:
    if not isinstance(raw_text, str) or not raw_text.strip():
        return default
    text = _strip_spoilers(raw_text) if strip_spoilers else raw_text
    normalized = _HTML_BR_RE.sub("\n", text)
    stripped = _HTML_TAG_RE.sub("", normalized)
    unescaped = html.unescape(stripped)
    if strip_spoilers:
        unescaped = _strip_spoilers(unescaped)
    unescaped = _HTML_TAG_RE.sub("", unescaped)
    cleaned = _MULTI_NEWLINE_RE.sub("\n\n", unescaped).strip()
    return cleaned or default


def _format_score(average_score: int | None) -> float | None:
    if average_score is None or average_score <= 0:
        return None
    return round(average_score / 10.0, 1)


def _extract_title(title_obj: Any) -> tuple[str, str, str, str]:
    if not isinstance(title_obj, dict):
        return ("Untitled Anime", "", "", "")

    romaji = _safe_str(title_obj.get("romaji"))
    english = _safe_str(title_obj.get("english"))
    native = _safe_str(title_obj.get("native"))
    preferred = english or romaji or native or "Untitled Anime"
    return (preferred, romaji, english, native)


def _extract_poster(cover_obj: Any) -> tuple[str, str]:
    if not isinstance(cover_obj, dict):
        return ("", "")
    poster_url = (
        _safe_url(cover_obj.get("extraLarge"))
        or _safe_url(cover_obj.get("large"))
        or _safe_url(cover_obj.get("medium"))
    )
    color = _safe_str(cover_obj.get("color"))
    return (poster_url, color)


def format_page_info(page_info: Any) -> dict[str, Any]:
    """Normalize AniList PageInfo into a predictable pagination dictionary."""
    info = page_info if isinstance(page_info, dict) else {}
    return {
        "total": _safe_int(info.get("total")) or 0,
        "perPage": _safe_int(info.get("perPage")) or 0,
        "currentPage": _safe_int(info.get("currentPage")) or 1,
        "lastPage": _safe_int(info.get("lastPage")) or 1,
        "hasNextPage": bool(info.get("hasNextPage", False)),
    }


def format_anime_summary(media: Any) -> dict[str, Any]:
    """Normalize an AniList Media item into a frontend-ready summary object."""
    item = media if isinstance(media, dict) else {}
    title, romaji, english, native = _extract_title(item.get("title"))
    poster_url, cover_color = _extract_poster(item.get("coverImage"))

    raw_status = _safe_str(item.get("status"))
    raw_format = _safe_str(item.get("format"))
    raw_season = _safe_str(item.get("season"))
    average_score = _safe_int(item.get("averageScore"))

    raw_genres = item.get("genres")
    genres = [g.strip() for g in raw_genres if isinstance(g, str) and g.strip()] if isinstance(raw_genres, list) else []

    return {
        "id": _safe_int(item.get("id")),
        "title": title,
        "titleRomaji": romaji,
        "titleEnglish": english,
        "titleNative": native,
        "score": _format_score(average_score),
        "averageScore": average_score,
        "status": _STATUS_LABELS.get(raw_status, raw_status.title() if raw_status else "Unknown"),
        "rawStatus": raw_status,
        "format": _FORMAT_LABELS.get(raw_format, raw_format or "Anime"),
        "rawFormat": raw_format,
        "episodes": _safe_int(item.get("episodes")),
        "season": _SEASON_LABELS.get(raw_season, ""),
        "rawSeason": raw_season,
        "year": _safe_int(item.get("seasonYear")),
        "genres": genres,
        "posterUrl": poster_url,
        "coverColor": cover_color,
        "popularity": _safe_int(item.get("popularity")) or 0,
        "trending": _safe_int(item.get("trending")) or 0,
        "siteUrl": _safe_url(item.get("siteUrl")),
    }


def format_anime_list(media_items: Any) -> list[dict[str, Any]]:
    """Normalize a list of AniList Media records, skipping malformed entries."""
    if not isinstance(media_items, list):
        return []
    return [format_anime_summary(item) for item in media_items if isinstance(item, dict)]


def format_anime_detail(media: Any) -> dict[str, Any]:
    """Normalize a full AniList Media payload for detail views and modals."""
    item = media if isinstance(media, dict) else {}
    summary = format_anime_summary(item)

    studios_obj = item.get("studios")
    studios: list[str] = []
    if isinstance(studios_obj, dict) and isinstance(studios_obj.get("nodes"), list):
        for node in studios_obj["nodes"]:
            if isinstance(node, dict):
                name = _safe_str(node.get("name"))
                if name and name not in studios:
                    studios.append(name)

    tags_raw = item.get("tags")
    tags: list[str] = []
    if isinstance(tags_raw, list):
        for tag in tags_raw:
            if isinstance(tag, dict) and not tag.get("isMediaSpoiler", False):
                name = _safe_str(tag.get("name"))
                if name:
                    tags.append(name)
            if len(tags) >= 8:
                break

    trailer_obj = item.get("trailer")
    trailer = None
    if isinstance(trailer_obj, dict):
        trailer_id = _safe_str(trailer_obj.get("id"))
        trailer_site = _safe_str(trailer_obj.get("site")).lower()
        if trailer_id and trailer_site:
            trailer = {
                "id": trailer_id,
                "site": trailer_site,
                "thumbnail": _safe_url(trailer_obj.get("thumbnail")),
            }

    next_ep_obj = item.get("nextAiringEpisode")
    next_airing = None
    if isinstance(next_ep_obj, dict):
        ep_num = _safe_int(next_ep_obj.get("episode"))
        airing_at = _safe_int(next_ep_obj.get("airingAt"))
        if ep_num is not None:
            next_airing = {
                "episode": ep_num,
                "airingAt": airing_at,
                "timeUntilAiring": _safe_int(next_ep_obj.get("timeUntilAiring")),
            }

    summary.update(
        {
            "description": _clean_description(item.get("description")),
            "bannerImage": _safe_url(item.get("bannerImage")),
            "duration": _safe_int(item.get("duration")),
            "source": _safe_str(item.get("source")),
            "studios": studios,
            "tags": tags,
            "trailer": trailer,
            "nextAiringEpisode": next_airing,
        }
    )
    return summary


def _extract_character_name(name_obj: Any) -> tuple[str, str, list[str]]:
    if not isinstance(name_obj, dict):
        return ("Unknown Character", "", [])
    full = _safe_str(name_obj.get("full"))
    native = _safe_str(name_obj.get("native"))
    preferred = full or native or "Unknown Character"

    alternatives: list[str] = []
    seen = {preferred.lower()}
    if native:
        seen.add(native.lower())

    raw_alts = name_obj.get("alternative")
    if isinstance(raw_alts, list):
        for alt in raw_alts:
            cleaned = _safe_str(alt)
            if cleaned and cleaned.lower() not in seen:
                seen.add(cleaned.lower())
                alternatives.append(cleaned)
    return (preferred, native, alternatives)


def _extract_image_url(image_obj: Any) -> str:
    if not isinstance(image_obj, dict):
        return ""
    return _safe_url(image_obj.get("large")) or _safe_url(image_obj.get("medium"))


def _format_character_role(raw_role: Any) -> str:
    cleaned = _safe_str(raw_role).upper()
    if not cleaned:
        return ""
    return _CHARACTER_ROLE_LABELS.get(cleaned, cleaned.title())


def _format_staff_language(raw_lang: Any) -> str:
    cleaned = _safe_str(raw_lang)
    if not cleaned:
        return ""
    return _STAFF_LANGUAGE_LABELS.get(cleaned.upper(), cleaned.replace("_", " ").title())


def _is_public_anime_node(node: Any) -> bool:
    if not isinstance(node, dict):
        return False
    if node.get("isAdult") is True:
        return False
    raw_type = _safe_str(node.get("type")).upper()
    if raw_type and raw_type != "ANIME":
        return False
    return _safe_int(node.get("id")) is not None


def _get_media_edges(character: dict[str, Any]) -> list[dict[str, Any]]:
    media_obj = character.get("media")
    if not isinstance(media_obj, dict):
        return []
    edges = media_obj.get("edges")
    if not isinstance(edges, list):
        return []
    return [edge for edge in edges if isinstance(edge, dict)]


def _format_character_base(character: dict[str, Any]) -> dict[str, Any]:
    name, name_native, alternatives = _extract_character_name(character.get("name"))
    return {
        "id": _safe_int(character.get("id")),
        "name": name,
        "nameNative": name_native,
        "alternatives": alternatives,
        "imageUrl": _extract_image_url(character.get("image")),
        "favourites": _safe_int(character.get("favourites")) or 0,
        "siteUrl": _safe_url(character.get("siteUrl")),
    }


def _format_voice_actors(raw_roles: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_roles, list):
        return []
    actors: list[dict[str, Any]] = []
    seen_keys: set[tuple[int | None, str, str]] = set()
    for role_entry in raw_roles:
        if not isinstance(role_entry, dict):
            continue
        va = role_entry.get("voiceActor")
        if not isinstance(va, dict):
            continue
        va_id = _safe_int(va.get("id"))
        va_name_obj = va.get("name") if isinstance(va.get("name"), dict) else {}
        va_full = _safe_str(va_name_obj.get("full"))
        va_native = _safe_str(va_name_obj.get("native"))
        va_display = va_full or va_native
        if not va_display:
            continue
        language = _format_staff_language(va.get("languageV2"))
        role_notes = _safe_str(role_entry.get("roleNotes"))
        dedupe_key = (va_id, language.lower(), role_notes.lower())
        if dedupe_key in seen_keys:
            continue
        seen_keys.add(dedupe_key)
        actors.append(
            {
                "id": va_id,
                "name": va_display,
                "nameNative": va_native,
                "language": language,
                "roleNotes": role_notes,
                "imageUrl": _extract_image_url(va.get("image")),
                "siteUrl": _safe_url(va.get("siteUrl")),
            }
        )
    return actors


def format_character_summary(character: Any) -> dict[str, Any]:
    """Normalize an AniList Character payload into a public summary card object."""
    item = character if isinstance(character, dict) else {}
    summary = _format_character_base(item)

    top_anime: list[dict[str, Any]] = []
    seen_anime_ids: set[int] = set()
    for edge in _get_media_edges(item):
        node = edge.get("node")
        if not _is_public_anime_node(node):
            continue
        anime_id = _safe_int(node.get("id"))
        if anime_id is None or anime_id in seen_anime_ids:
            continue
        seen_anime_ids.add(anime_id)
        title, _, _, _ = _extract_title(node.get("title"))
        poster_url, _ = _extract_poster(node.get("coverImage"))
        top_anime.append(
            {
                "id": anime_id,
                "title": title,
                "role": _format_character_role(edge.get("characterRole")),
                "posterUrl": poster_url,
            }
        )
        if len(top_anime) >= 3:
            break

    summary["topAnime"] = top_anime
    return summary


def format_character_list(characters: Any) -> list[dict[str, Any]]:
    """Normalize a list of AniList Character records, skipping malformed entries."""
    if not isinstance(characters, list):
        return []
    return [format_character_summary(item) for item in characters if isinstance(item, dict)]


def format_character_detail(character: Any) -> dict[str, Any]:
    """Normalize a full AniList Character payload for detail views and modals."""
    item = character if isinstance(character, dict) else {}
    detail = _format_character_base(item)

    raw_dob = item.get("dateOfBirth")
    dob_obj = raw_dob if isinstance(raw_dob, dict) else {}
    date_of_birth = {
        "year": _safe_int(dob_obj.get("year")),
        "month": _safe_int(dob_obj.get("month")),
        "day": _safe_int(dob_obj.get("day")),
    }

    appearances: list[dict[str, Any]] = []
    seen_anime_ids: set[int] = set()
    for edge in _get_media_edges(item):
        node = edge.get("node")
        if not _is_public_anime_node(node):
            continue
        anime_summary = format_anime_summary(node)
        anime_id = anime_summary.get("id")
        if anime_id is None or anime_id in seen_anime_ids:
            continue
        seen_anime_ids.add(anime_id)
        appearances.append(
            {
                "role": _format_character_role(edge.get("characterRole")),
                "anime": anime_summary,
                "voiceActors": _format_voice_actors(edge.get("voiceActorRoles")),
            }
        )

    detail.update(
        {
            "description": _clean_description(
                item.get("description"),
                default="No biography available.",
                strip_spoilers=True,
            ),
            "gender": _safe_str(item.get("gender")),
            "age": _safe_str(item.get("age")),
            "dateOfBirth": date_of_birth,
            "appearances": appearances,
        }
    )
    return detail
