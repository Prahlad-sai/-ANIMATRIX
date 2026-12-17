"""Screenshot validation, trace.moe normalization, and optional AniList enrichment."""

from __future__ import annotations

import re
import struct
from typing import Any

from .anilist_client import AniListClient, AniListError
from .tracemoe_client import TraceMoeClient, TraceMoeValidationError

DEFAULT_MAX_IMAGE_BYTES = 8 * 1024 * 1024  # 8 MB
MAX_ANILIST_ENRICHMENT_IDS = 3

SUPPORTED_IMAGE_MIME_TYPES = {
    "image/jpeg": "image/jpeg",
    "image/jpg": "image/jpeg",
    "image/png": "image/png",
    "image/webp": "image/webp",
}

_GENERIC_MIME_TYPES = {"", "application/octet-stream", "binary/octet-stream"}
_JPEG_SOF_MARKERS = {
    0xC0,
    0xC1,
    0xC2,
    0xC3,
    0xC5,
    0xC6,
    0xC7,
    0xC9,
    0xCA,
    0xCB,
    0xCD,
    0xCE,
    0xCF,
}
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")


def _safe_https_url(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    url = value.strip()
    if url.startswith("https://"):
        return url
    return ""


def _safe_text(value: Any, default: str = "") -> str:
    if not isinstance(value, str):
        return default
    cleaned = _CONTROL_CHARS_RE.sub("", value).strip()
    return cleaned if cleaned else default


def _safe_float(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def _safe_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    return None


def format_timestamp(seconds: float | None) -> str:
    """Format a scene offset in seconds as MM:SS."""
    if seconds is None or seconds < 0:
        return "00:00"
    total_seconds = int(seconds)
    minutes, secs = divmod(total_seconds, 60)
    return f"{minutes:02d}:{secs:02d}"


def _is_valid_jpeg(data: bytes) -> bool:
    if len(data) < 20 or not data.startswith(b"\xff\xd8\xff"):
        return False

    # Walk JPEG marker segments lightly to ensure a valid frame header exists.
    pos = 2
    length = len(data)
    while pos + 3 < length:
        if data[pos] != 0xFF:
            return False
        while pos < length and data[pos] == 0xFF:
            pos += 1
        if pos >= length:
            break
        marker = data[pos]
        pos += 1

        # Standalone markers (SOI/EOI/RST)
        if marker in (0xD8, 0xD9, 0x00) or (0xD0 <= marker <= 0xD7):
            continue
        # Start of Scan means header segments succeeded
        if marker == 0xDA:
            return True
        if pos + 2 > length:
            return False
        seg_len = struct.unpack(">H", data[pos : pos + 2])[0]
        if seg_len < 2 or pos + seg_len > length:
            return False
        if marker in _JPEG_SOF_MARKERS:
            if seg_len < 7:
                return False
            height, width = struct.unpack(">HH", data[pos + 3 : pos + 7])
            return width > 0 and height > 0
        pos += seg_len

    return False


def _is_valid_png(data: bytes) -> bool:
    if len(data) < 24 or not data.startswith(b"\x89PNG\r\n\x1a\n"):
        return False
    chunk_len = struct.unpack(">I", data[8:12])[0]
    chunk_type = data[12:16]
    if chunk_type != b"IHDR" or chunk_len != 13:
        return False
    width, height = struct.unpack(">II", data[16:24])
    return width > 0 and height > 0


def _is_valid_webp(data: bytes) -> bool:
    if len(data) < 20:
        return False
    if data[0:4] != b"RIFF" or data[8:12] != b"WEBP":
        return False
    riff_size = struct.unpack("<I", data[4:8])[0]
    if riff_size < 12:
        return False
    chunk_id = data[12:16]
    return chunk_id in (b"VP8 ", b"VP8L", b"VP8X")


def validate_image_bytes(
    image_bytes: bytes,
    declared_mime: str | None = None,
    max_bytes: int = DEFAULT_MAX_IMAGE_BYTES,
) -> str:
    """Validate upload size, declared MIME type, and actual binary image signature."""
    if not isinstance(image_bytes, (bytes, bytearray)) or len(image_bytes) == 0:
        raise TraceMoeValidationError(
            "Uploaded image file is empty.",
            code="EMPTY_IMAGE",
            status_code=400,
        )

    if len(image_bytes) > max_bytes:
        limit_mb = max(1, round(max_bytes / (1024 * 1024)))
        raise TraceMoeValidationError(
            f"Image exceeds the maximum allowed size of {limit_mb} MB.",
            code="PAYLOAD_TOO_LARGE",
            status_code=413,
        )

    normalized_declared = (declared_mime or "").split(";")[0].strip().lower()
    if normalized_declared and normalized_declared not in SUPPORTED_IMAGE_MIME_TYPES:
        if normalized_declared not in _GENERIC_MIME_TYPES:
            raise TraceMoeValidationError(
                "Unsupported image format. Please upload a JPEG, PNG, or WebP screenshot.",
                code="UNSUPPORTED_MEDIA_TYPE",
                status_code=415,
            )

    raw = bytes(image_bytes)
    detected_mime = ""
    if _is_valid_jpeg(raw):
        detected_mime = "image/jpeg"
    elif _is_valid_png(raw):
        detected_mime = "image/png"
    elif _is_valid_webp(raw):
        detected_mime = "image/webp"

    if not detected_mime:
        raise TraceMoeValidationError(
            "File content is not a valid JPEG, PNG, or WebP image.",
            code="UNSUPPORTED_MEDIA_TYPE",
            status_code=415,
        )

    if normalized_declared in SUPPORTED_IMAGE_MIME_TYPES:
        expected_mime = SUPPORTED_IMAGE_MIME_TYPES[normalized_declared]
        if expected_mime != detected_mime:
            raise TraceMoeValidationError(
                "Uploaded file signature does not match its declared image type.",
                code="INVALID_IMAGE",
                status_code=400,
            )

    return detected_mime


def _extract_tracemoe_anilist(anilist_field: Any) -> dict[str, Any]:
    if isinstance(anilist_field, int) and not isinstance(anilist_field, bool):
        return {
            "anilistId": anilist_field,
            "title": "",
            "titleRomaji": "",
            "titleEnglish": "",
            "titleNative": "",
            "isAdult": False,
        }

    if isinstance(anilist_field, dict):
        title_obj = anilist_field.get("title") if isinstance(anilist_field.get("title"), dict) else {}
        romaji = _safe_text(title_obj.get("romaji"))
        english = _safe_text(title_obj.get("english"))
        native = _safe_text(title_obj.get("native"))
        preferred = english or romaji or native
        return {
            "anilistId": _safe_int(anilist_field.get("id")),
            "title": preferred,
            "titleRomaji": romaji,
            "titleEnglish": english,
            "titleNative": native,
            "isAdult": bool(anilist_field.get("isAdult", False)),
        }

    return {
        "anilistId": None,
        "title": "",
        "titleRomaji": "",
        "titleEnglish": "",
        "titleNative": "",
        "isAdult": False,
    }


def _normalize_episode(value: Any) -> int | str | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        cleaned = _safe_text(value)
        return cleaned if cleaned else None
    return None


class IdentifyService:
    """Coordinates screenshot validation, trace.moe lookup, normalization, and AniList enrichment."""

    def __init__(
        self,
        tracemoe_client: TraceMoeClient,
        anilist_client: AniListClient | None = None,
        max_image_bytes: int = DEFAULT_MAX_IMAGE_BYTES,
        min_similarity: float = 0.87,
        allow_adult: bool = False,
    ) -> None:
        self.tracemoe_client = tracemoe_client
        self.anilist_client = anilist_client
        self.max_image_bytes = max_image_bytes
        self.min_similarity = min_similarity
        self.allow_adult = allow_adult

    def _enrich_top_ids(self, matches: list[dict[str, Any]]) -> tuple[dict[int, dict[str, Any]], bool]:
        if not self.anilist_client:
            return ({}, False)

        unique_ids: list[int] = []
        for match in matches:
            anilist_id = match.get("anilistId")
            if isinstance(anilist_id, int) and anilist_id > 0 and anilist_id not in unique_ids:
                unique_ids.append(anilist_id)
            if len(unique_ids) >= MAX_ANILIST_ENRICHMENT_IDS:
                break

        enriched: dict[int, dict[str, Any]] = {}
        for anilist_id in unique_ids:
            try:
                response = self.anilist_client.get_anime_by_id(anilist_id)
                anime = response.get("anime")
                if isinstance(anime, dict):
                    enriched[anilist_id] = anime
            except AniListError:
                # Enrichment is optional; continue gracefully if AniList fails or rate-limits.
                continue

        return (enriched, bool(enriched))

    def identify_frame(
        self,
        image_bytes: bytes,
        declared_mime: str | None = None,
        cut_borders: bool = True,
    ) -> dict[str, Any]:
        """Validate screenshot bytes, search trace.moe, and normalize/enrich matches."""
        verified_mime = validate_image_bytes(
            image_bytes,
            declared_mime=declared_mime,
            max_bytes=self.max_image_bytes,
        )

        raw_payload = self.tracemoe_client.search_by_image(
            image_bytes=image_bytes,
            mime_type=verified_mime,
            cut_borders=cut_borders,
            anilist_info=True,
        )

        raw_results = raw_payload.get("result") or []
        normalized_matches: list[dict[str, Any]] = []
        filtered_adult_count = 0

        for entry in raw_results:
            if not isinstance(entry, dict):
                continue

            meta = _extract_tracemoe_anilist(entry.get("anilist"))
            is_adult = bool(meta["isAdult"])
            if is_adult and not self.allow_adult:
                filtered_adult_count += 1
                continue

            similarity_raw = _safe_float(entry.get("similarity"))
            similarity = max(0.0, min(1.0, round(similarity_raw or 0.0, 4)))
            similarity_percent = round(similarity * 100.0, 1)

            from_sec = _safe_float(entry.get("from"))
            to_sec = _safe_float(entry.get("to"))
            ts_from = format_timestamp(from_sec)
            ts_to = format_timestamp(to_sec)

            filename = _safe_text(entry.get("filename"))
            fallback_title = meta["title"] or filename or "Unknown Anime"

            normalized_matches.append(
                {
                    "anilistId": meta["anilistId"],
                    "title": fallback_title,
                    "titleRomaji": meta["titleRomaji"],
                    "titleEnglish": meta["titleEnglish"],
                    "titleNative": meta["titleNative"],
                    "episode": _normalize_episode(entry.get("episode")),
                    "fromSeconds": round(from_sec, 2) if from_sec is not None else None,
                    "toSeconds": round(to_sec, 2) if to_sec is not None else None,
                    "timestamp": ts_from,
                    "timestampRange": f"{ts_from} – {ts_to}",
                    "similarity": similarity,
                    "similarityPercent": similarity_percent,
                    "lowConfidence": similarity < self.min_similarity,
                    "filename": filename,
                    "previewImage": _safe_https_url(entry.get("image")),
                    "previewVideo": _safe_https_url(entry.get("video")),
                    "isAdult": is_adult,
                    "posterUrl": "",
                    "coverColor": "",
                    "format": "",
                    "status": "",
                    "score": None,
                    "genres": [],
                    "siteUrl": "",
                }
            )

        enriched_map, was_enriched = self._enrich_top_ids(normalized_matches)
        for match in normalized_matches:
            anilist_id = match.get("anilistId")
            extra = enriched_map.get(anilist_id) if isinstance(anilist_id, int) else None
            if extra:
                match["title"] = extra.get("title") or match["title"]
                match["titleRomaji"] = extra.get("titleRomaji") or match["titleRomaji"]
                match["titleEnglish"] = extra.get("titleEnglish") or match["titleEnglish"]
                match["titleNative"] = extra.get("titleNative") or match["titleNative"]
                match["posterUrl"] = extra.get("posterUrl") or ""
                match["coverColor"] = extra.get("coverColor") or ""
                match["format"] = extra.get("format") or ""
                match["status"] = extra.get("status") or ""
                match["score"] = extra.get("score")
                match["genres"] = extra.get("genres") or []
                match["siteUrl"] = extra.get("siteUrl") or ""

        return {
            "frameCount": _safe_int(raw_payload.get("frameCount")) or 0,
            "matches": normalized_matches,
            "filteredAdultCount": filtered_adult_count,
            "enriched": was_enriched,
        }
