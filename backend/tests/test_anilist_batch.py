"""Unit tests for AniListClient.get_anime_summaries_by_ids batch metadata helper."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import requests

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.services import (  # noqa: E402
    AniListClient,
    AniListRateLimitError,
    AniListUpstreamError,
    AniListValidationError,
    TTLCache,
    build_cache_key,
    format_anime_summary,
)


def _make_mock_response(
    status_code: int,
    payload: object = None,
    headers: dict[str, str] | None = None,
):
    resp = MagicMock()
    resp.status_code = status_code
    resp.ok = 200 <= status_code < 300
    resp.headers = headers or {}
    if isinstance(payload, Exception):
        resp.json.side_effect = payload
    else:
        resp.json.return_value = payload
    return resp


def _media_node(
    anime_id: int,
    *,
    title_en: str | None = None,
    genres: list[str] | None = None,
    is_adult: bool = False,
    media_type: str = "ANIME",
    average_score: int | None = 85,
    popularity: int | None = 120000,
) -> dict:
    return {
        "id": anime_id,
        "isAdult": is_adult,
        "type": media_type,
        "title": {
            "romaji": f"Anime {anime_id}",
            "english": title_en if title_en is not None else f"Anime {anime_id} EN",
            "native": f"アニメ{anime_id}",
        },
        "format": "TV",
        "status": "FINISHED",
        "episodes": 24,
        "season": "FALL",
        "seasonYear": 2023,
        "averageScore": average_score,
        "popularity": popularity,
        "trending": 100,
        "genres": genres if genres is not None else ["Fantasy", "Adventure"],
        "coverImage": {
            "extraLarge": f"https://s4.anilist.co/cover/{anime_id}.jpg",
            "color": "#7c5cff",
        },
        "siteUrl": f"https://anilist.co/anime/{anime_id}",
    }


class TestAniListBatchSummaries(unittest.TestCase):
    """Verify bounded batching, caching, filtering, and error behavior."""

    def setUp(self) -> None:
        self.mock_session = MagicMock()
        self.mock_session.headers = {}
        self.cache = TTLCache(default_ttl_seconds=300, max_entries=128)
        self.client = AniListClient(cache=self.cache, session=self.mock_session)
        self._real_format_anime_summary = format_anime_summary

    def test_empty_input_makes_zero_upstream_requests(self) -> None:
        self.assertEqual(self.client.get_anime_summaries_by_ids([]), {})
        self.assertEqual(self.client.get_anime_summaries_by_ids(()), {})
        self.mock_session.post.assert_not_called()

    def test_invalid_and_non_positive_ids_handled_safely(self) -> None:
        # All invalid elements -> empty dict, zero upstream calls.
        self.assertEqual(
            self.client.get_anime_summaries_by_ids([0, -5, True, False, "154587", 1.5, None]),  # type: ignore[list-item]
            {},
        )
        self.mock_session.post.assert_not_called()

        # Mixed valid & invalid elements -> fetches only valid positive ints.
        self.mock_session.post.return_value = _make_mock_response(
            200,
            {"data": {"Page": {"media": [_media_node(154587)]}}},
        )
        result = self.client.get_anime_summaries_by_ids([0, -1, True, "bad", 154587])  # type: ignore[list-item]
        self.assertEqual(list(result.keys()), [154587])
        variables = self.mock_session.post.call_args.kwargs["json"]["variables"]
        self.assertEqual(variables["idIn"], [154587])
        self.assertEqual(variables["perPage"], 1)

        with self.assertRaises(AniListValidationError):
            self.client.get_anime_summaries_by_ids("154587")  # type: ignore[arg-type]

    def test_duplicate_ids_are_deduplicated(self) -> None:
        self.mock_session.post.return_value = _make_mock_response(
            200,
            {"data": {"Page": {"media": [_media_node(1), _media_node(21)]}}},
        )
        result = self.client.get_anime_summaries_by_ids([1, 21, 1, 21, 1])
        self.assertEqual(set(result.keys()), {1, 21})
        self.assertEqual(self.mock_session.post.call_count, 1)
        variables = self.mock_session.post.call_args.kwargs["json"]["variables"]
        self.assertEqual(variables["idIn"], [1, 21])
        self.assertEqual(variables["perPage"], 2)

    def test_up_to_25_uncached_ids_makes_single_upstream_request(self) -> None:
        ids = list(range(101, 126))  # 25 IDs
        self.mock_session.post.return_value = _make_mock_response(
            200,
            {"data": {"Page": {"media": [_media_node(aid) for aid in ids]}}},
        )
        result = self.client.get_anime_summaries_by_ids(ids)
        self.assertEqual(self.mock_session.post.call_count, 1)
        self.assertEqual(len(result), 25)

        req_payload = self.mock_session.post.call_args.kwargs["json"]
        self.assertIn("id_in: $idIn", req_payload["query"])
        self.assertIn("type: ANIME", req_payload["query"])
        self.assertIn("isAdult: false", req_payload["query"])
        self.assertEqual(req_payload["variables"]["perPage"], 25)
        self.assertEqual(req_payload["variables"]["idIn"], ids)

    def test_more_than_25_ids_enforces_25_id_bound_without_extra_requests(self) -> None:
        ids = list(range(1, 36))  # 35 IDs
        self.mock_session.post.return_value = _make_mock_response(
            200,
            {"data": {"Page": {"media": [_media_node(aid) for aid in ids[:25]]}}},
        )
        result = self.client.get_anime_summaries_by_ids(ids)
        self.assertEqual(self.mock_session.post.call_count, 1)
        variables = self.mock_session.post.call_args.kwargs["json"]["variables"]
        self.assertLessEqual(len(variables["idIn"]), 25)
        self.assertLessEqual(variables["perPage"], 25)
        self.assertEqual(variables["idIn"], ids[:25])
        self.assertEqual(len(result), 25)

    def test_cached_ids_return_without_upstream_request(self) -> None:
        cached_item = {"id": 9253, "title": "Steins;Gate", "genres": ["Sci-Fi", "Thriller"]}
        self.cache.set(build_cache_key("anime_summary", id=9253), cached_item, ttl_seconds=900)

        result = self.client.get_anime_summaries_by_ids([9253])
        self.assertEqual(result[9253]["title"], "Steins;Gate")
        self.mock_session.post.assert_not_called()

    def test_mixed_cached_and_uncached_requests_only_uncached(self) -> None:
        self.cache.set(
            build_cache_key("anime_summary", id=9253),
            {"id": 9253, "title": "Steins;Gate"},
            ttl_seconds=900,
        )
        self.mock_session.post.return_value = _make_mock_response(
            200,
            {"data": {"Page": {"media": [_media_node(154587)]}}},
        )
        result = self.client.get_anime_summaries_by_ids([9253, 154587])
        self.assertEqual(set(result.keys()), {9253, 154587})
        self.assertEqual(self.mock_session.post.call_count, 1)
        variables = self.mock_session.post.call_args.kwargs["json"]["variables"]
        self.assertEqual(variables["idIn"], [154587])
        self.assertEqual(variables["perPage"], 1)

    def test_results_keyed_correctly_when_anilist_returns_different_order(self) -> None:
        self.mock_session.post.return_value = _make_mock_response(
            200,
            {
                "data": {
                    "Page": {
                        "media": [
                            _media_node(300, title_en="Third"),
                            _media_node(100, title_en="First"),
                            _media_node(200, title_en="Second"),
                        ]
                    }
                }
            },
        )
        result = self.client.get_anime_summaries_by_ids([100, 200, 300])
        self.assertEqual(result[100]["title"], "First")
        self.assertEqual(result[200]["title"], "Second")
        self.assertEqual(result[300]["title"], "Third")

    def test_adult_and_non_anime_entries_are_excluded(self) -> None:
        self.mock_session.post.return_value = _make_mock_response(
            200,
            {
                "data": {
                    "Page": {
                        "media": [
                            _media_node(154587, title_en="Safe Anime", is_adult=False),
                            _media_node(999999, title_en="Adult Entry", is_adult=True),
                            _media_node(888888, title_en="Manga Entry", media_type="MANGA"),
                        ]
                    }
                }
            },
        )
        result = self.client.get_anime_summaries_by_ids([154587, 999999, 888888])
        self.assertEqual(list(result.keys()), [154587])
        self.assertIsNone(self.cache.get(build_cache_key("anime_summary", id=999999)))
        self.assertIsNone(self.cache.get(build_cache_key("anime_summary", id=888888)))

    def test_missing_or_malformed_optional_metadata_follows_formatter(self) -> None:
        malformed_node = {
            "id": 777,
            "isAdult": False,
            "type": "ANIME",
            "title": None,
            "format": None,
            "status": None,
            "episodes": "unknown",
            "season": None,
            "seasonYear": None,
            "averageScore": 0,
            "popularity": None,
            "trending": None,
            "genres": ["Action", 42, "  ", None],
            "coverImage": {"extraLarge": "javascript:alert(1)"},
            "siteUrl": "ftp://invalid.example.com",
        }
        self.mock_session.post.return_value = _make_mock_response(
            200,
            {"data": {"Page": {"media": [malformed_node, "not-a-dict"]}}},
        )
        result = self.client.get_anime_summaries_by_ids([777])
        item = result[777]
        self.assertEqual(item["title"], "Untitled Anime")
        self.assertEqual(item["genres"], ["Action"])
        self.assertEqual(item["posterUrl"], "")
        self.assertEqual(item["siteUrl"], "")
        self.assertIsNone(item["score"])
        self.assertEqual(item["popularity"], 0)

    def test_429_and_cooldown_behavior_consistent(self) -> None:
        self.mock_session.post.return_value = _make_mock_response(
            429,
            {"errors": [{"message": "Too Many Requests"}]},
            headers={"Retry-After": "45"},
        )
        with self.assertRaises(AniListRateLimitError) as ctx:
            self.client.get_anime_summaries_by_ids([154587])
        self.assertEqual(ctx.exception.retry_after, 45)
        self.assertEqual(self.mock_session.post.call_count, 1)

        # Active cooldown blocks subsequent batch calls without touching network.
        with self.assertRaises(AniListRateLimitError):
            self.client.get_anime_summaries_by_ids([11061])
        self.assertEqual(self.mock_session.post.call_count, 1)

    def test_timeout_behavior_consistent(self) -> None:
        self.mock_session.post.side_effect = requests.Timeout("timed out")
        with self.assertRaises(AniListUpstreamError) as ctx:
            self.client.get_anime_summaries_by_ids([154587, 11061])
        self.assertEqual(ctx.exception.code, "UPSTREAM_TIMEOUT")
        self.assertEqual(ctx.exception.status_code, 504)
        self.assertEqual(self.mock_session.post.call_count, 1)

    def test_graphql_and_upstream_errors_consistent(self) -> None:
        self.mock_session.post.return_value = _make_mock_response(
            500,
            {"errors": [{"message": "Internal AniList Error", "status": 500}]},
        )
        with self.assertRaises(AniListUpstreamError) as ctx:
            self.client.get_anime_summaries_by_ids([154587])
        self.assertEqual(ctx.exception.code, "GRAPHQL_ERROR")
        self.assertEqual(ctx.exception.status_code, 502)

        self.mock_session.post.return_value = _make_mock_response(200, {"data": {}})
        with self.assertRaises(AniListUpstreamError) as page_ctx:
            self.client.get_anime_summaries_by_ids([154587])
        self.assertEqual(page_ctx.exception.code, "UPSTREAM_INVALID_RESPONSE")

    def test_failed_batch_does_not_trigger_individual_fallback_requests(self) -> None:
        self.mock_session.post.side_effect = requests.ConnectionError("network down")
        with patch.object(self.client, "get_anime_by_id") as single_spy:
            with self.assertRaises(AniListUpstreamError):
                self.client.get_anime_summaries_by_ids([154587, 11061, 9253])
            single_spy.assert_not_called()
        self.assertEqual(self.mock_session.post.call_count, 1)

    def test_each_returned_summary_cached_individually_with_900s_ttl(self) -> None:
        self.mock_session.post.return_value = _make_mock_response(
            200,
            {"data": {"Page": {"media": [_media_node(154587), _media_node(11061)]}}},
        )
        with patch.object(self.cache, "set", wraps=self.cache.set) as set_spy:
            self.client.get_anime_summaries_by_ids([154587, 11061])

        self.assertEqual(set_spy.call_count, 2)
        cached_calls = {
            call.args[0]: call.kwargs.get("ttl_seconds") for call in set_spy.call_args_list
        }
        self.assertEqual(
            cached_calls,
            {
                build_cache_key("anime_summary", id=154587): 900,
                build_cache_key("anime_summary", id=11061): 900,
            },
        )

        # Subsequent per-ID lookup hits cache directly.
        cached_only = self.client.get_anime_summaries_by_ids([11061])
        self.assertEqual(cached_only[11061]["id"], 11061)
        self.assertEqual(self.mock_session.post.call_count, 1)

    def test_missing_or_malformed_is_adult_and_type_rejected(self) -> None:
        missing_is_adult = _media_node(201, title_en="Missing isAdult")
        del missing_is_adult["isAdult"]

        malformed_is_adult = _media_node(202, title_en="Malformed isAdult")
        malformed_is_adult["isAdult"] = "false"

        missing_type = _media_node(203, title_en="Missing type")
        del missing_type["type"]

        malformed_type = _media_node(204, title_en="Malformed type")
        malformed_type["type"] = 123

        valid_node = _media_node(205, title_en="Valid Anime", is_adult=False, media_type="ANIME")

        self.mock_session.post.return_value = _make_mock_response(
            200,
            {
                "data": {
                    "Page": {
                        "media": [
                            missing_is_adult,
                            malformed_is_adult,
                            missing_type,
                            malformed_type,
                            valid_node,
                        ]
                    }
                }
            },
        )

        result = self.client.get_anime_summaries_by_ids([201, 202, 203, 204, 205])
        self.assertEqual(list(result.keys()), [205])
        self.assertEqual(result[205]["title"], "Valid Anime")
        for rejected_id in (201, 202, 203, 204):
            self.assertIsNone(self.cache.get(build_cache_key("anime_summary", id=rejected_id)))

    def test_unexpected_and_boolean_ids_from_anilist_neither_returned_nor_cached(self) -> None:
        unexpected_node = _media_node(9999, title_en="Unexpected Anime")
        bool_id_node = _media_node(1, title_en="Bool ID Anime")
        bool_id_node["id"] = True
        valid_node = _media_node(154587, title_en="Requested Anime")

        self.mock_session.post.return_value = _make_mock_response(
            200,
            {"data": {"Page": {"media": [unexpected_node, bool_id_node, valid_node]}}},
        )

        with patch(
            "backend.services.anilist_client.format_anime_summary",
            wraps=self._real_format_anime_summary,
        ) as format_spy:
            result = self.client.get_anime_summaries_by_ids([154587])
        self.assertEqual(format_spy.call_count, 1)
        self.assertEqual(list(result.keys()), [154587])
        self.assertNotIn(9999, result)
        self.assertNotIn(True, result)
        self.assertIsNone(self.cache.get(build_cache_key("anime_summary", id=9999)))
        self.assertIsNone(self.cache.get(build_cache_key("anime_summary", id=True)))


if __name__ == "__main__":
    unittest.main()
