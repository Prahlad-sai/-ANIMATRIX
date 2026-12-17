"""Flask route and formatter tests for /api/characters/* backed by mocked AniList HTTP."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

import requests

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.app import create_app  # noqa: E402
from backend.config import Config  # noqa: E402
from backend.services import AniListClient, AniListNotFoundError, TTLCache  # noqa: E402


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


def _sample_page_payload() -> dict:
    return {
        "data": {
            "Page": {
                "pageInfo": {
                    "total": 2,
                    "perPage": 12,
                    "currentPage": 1,
                    "lastPage": 1,
                    "hasNextPage": False,
                },
                "characters": [
                    {
                        "id": 176754,
                        "name": {
                            "full": "Frieren",
                            "native": "フリーレン",
                            "alternative": ["Frieren the Slayer", "Frieren"],
                        },
                        "image": {
                            "large": "https://s4.anilist.co/char/frieren-large.png",
                            "medium": "https://s4.anilist.co/char/frieren-med.png",
                        },
                        "favourites": 18420,
                        "siteUrl": "https://anilist.co/character/176754",
                        "media": {
                            "edges": [
                                {
                                    "characterRole": "MAIN",
                                    "node": {
                                        "id": 154587,
                                        "type": "ANIME",
                                        "isAdult": False,
                                        "title": {
                                            "romaji": "Sousou no Frieren",
                                            "english": "Frieren: Beyond Journey's End",
                                            "native": "葬送のフリーレン",
                                        },
                                        "coverImage": {
                                            "extraLarge": "https://s4.anilist.co/anime/frieren.png",
                                            "color": "#64d2ff",
                                        },
                                    },
                                },
                                {
                                    "characterRole": "SUPPORTING",
                                    "node": {
                                        "id": 999991,
                                        "type": "ANIME",
                                        "isAdult": True,
                                        "title": {
                                            "romaji": "Secret Adult OVA",
                                            "english": "Secret Adult OVA",
                                        },
                                        "coverImage": {
                                            "large": "https://s4.anilist.co/anime/adult.png",
                                        },
                                    },
                                },
                                {
                                    "characterRole": "MAIN",
                                    "node": {
                                        "id": 888881,
                                        "type": "MANGA",
                                        "isAdult": False,
                                        "title": {
                                            "english": "Frieren Manga",
                                        },
                                        "coverImage": {
                                            "large": "https://s4.anilist.co/manga/frieren.png",
                                        },
                                    },
                                },
                            ]
                        },
                    },
                    {
                        "id": 22222,
                        "name": {
                            "full": "Adult-Only Media Character",
                            "native": "",
                            "alternative": [],
                        },
                        "image": {
                            "medium": "https://s4.anilist.co/char/c2-med.png",
                        },
                        "favourites": 120,
                        "siteUrl": "https://anilist.co/character/22222",
                        "media": {
                            "edges": [
                                {
                                    "characterRole": "MAIN",
                                    "node": {
                                        "id": 999992,
                                        "type": "ANIME",
                                        "isAdult": True,
                                        "title": {"english": "Hidden Adult Title"},
                                        "coverImage": {"large": "https://s4.anilist.co/adult2.png"},
                                    },
                                }
                            ]
                        },
                    },
                ],
            }
        }
    }


def _sample_detail_payload() -> dict:
    return {
        "data": {
            "Character": {
                "id": 176754,
                "name": {
                    "full": "Frieren",
                    "native": "フリーレン",
                    "alternative": ["Frieren the Slayer", "Thousand-Year Mage"],
                },
                "image": {
                    "large": "https://s4.anilist.co/char/frieren-large.png",
                    "medium": "https://s4.anilist.co/char/frieren-med.png",
                },
                "description": (
                    "Elven mage &amp; former member of the Hero Party.<br><br>"
                    "<i>Travels north</i> to Aureole. "
                    "~!She later defeats Aura the Guillotine and reveals true mana.!~\n"
                    "&lt;script&gt;alert(1)&lt;/script&gt; "
                    "&#126;!Entity encoded spoiler!&#126; "
                    "~!Unclosed trailing spoiler"
                ),
                "gender": "Female",
                "age": "1000+",
                "dateOfBirth": {"year": None, "month": 6, "day": 21},
                "favourites": 18420,
                "siteUrl": "https://anilist.co/character/176754",
                "media": {
                    "edges": [
                        {
                            "characterRole": "MAIN",
                            "voiceActorRoles": [
                                {
                                    "roleNotes": "",
                                    "voiceActor": {
                                        "id": 100720,
                                        "name": {"full": "Atsumi Tanezaki", "native": "種﨑敦美"},
                                        "languageV2": "JAPANESE",
                                        "image": {"large": "https://s4.anilist.co/staff/tanezaki.png"},
                                        "siteUrl": "https://anilist.co/staff/100720",
                                    },
                                },
                                {
                                    "roleNotes": "Duplicate should collapse",
                                    "voiceActor": {
                                        "id": 100720,
                                        "name": {"full": "Atsumi Tanezaki", "native": "種﨑敦美"},
                                        "languageV2": "JAPANESE",
                                        "image": {"large": "https://s4.anilist.co/staff/tanezaki.png"},
                                        "siteUrl": "https://anilist.co/staff/100720",
                                    },
                                },
                                {
                                    "roleNotes": "English Dub",
                                    "voiceActor": {
                                        "id": 115432,
                                        "name": {"full": "Mallorie Rodak", "native": ""},
                                        "languageV2": "ENGLISH",
                                        "image": {"medium": "https://s4.anilist.co/staff/rodak.png"},
                                        "siteUrl": "https://anilist.co/staff/115432",
                                    },
                                },
                            ],
                            "node": {
                                "id": 154587,
                                "type": "ANIME",
                                "isAdult": False,
                                "title": {
                                    "romaji": "Sousou no Frieren",
                                    "english": "Frieren: Beyond Journey's End",
                                    "native": "葬送のフリーレン",
                                },
                                "format": "TV",
                                "status": "FINISHED",
                                "episodes": 28,
                                "season": "FALL",
                                "seasonYear": 2023,
                                "averageScore": 91,
                                "popularity": 500000,
                                "trending": 120,
                                "genres": ["Adventure", "Drama", "Fantasy"],
                                "coverImage": {
                                    "extraLarge": "https://s4.anilist.co/anime/frieren.png",
                                    "color": "#64d2ff",
                                },
                                "siteUrl": "https://anilist.co/anime/154587",
                            },
                        },
                        {
                            "characterRole": "SUPPORTING",
                            "voiceActorRoles": [
                                {
                                    "roleNotes": "",
                                    "voiceActor": {
                                        "id": 999999,
                                        "name": {"full": "Should Not Appear"},
                                        "languageV2": "JAPANESE",
                                    },
                                }
                            ],
                            "node": {
                                "id": 999991,
                                "type": "ANIME",
                                "isAdult": True,
                                "title": {"english": "Adult Appearance Blocked"},
                                "coverImage": {"large": "https://s4.anilist.co/anime/adult.png"},
                            },
                        },
                    ]
                },
            }
        }
    }


class TestCharacterRoutes(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        db_path = Path(self._tmpdir.name) / "character_test.db"

        class CharacterTestConfig(Config):
            TESTING = True
            DATABASE_URL = None
            DATABASE_PATH = str(db_path)

        self.app = create_app(CharacterTestConfig)
        self.client = self.app.test_client()

        self.mock_session = MagicMock()
        self.mock_session.headers = {}
        self.anilist_client = AniListClient(
            timeout_seconds=10,
            cache=TTLCache(default_ttl_seconds=300, max_entries=64),
            session=self.mock_session,
        )
        self.app.extensions["anilist_client"] = self.anilist_client

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def test_popular_characters_formats_filters_adult_media_and_caches(self) -> None:
        self.mock_session.post.return_value = _make_mock_response(200, _sample_page_payload())

        resp = self.client.get("/api/characters/popular")
        self.assertEqual(resp.status_code, 200)
        body = resp.get_json()
        self.assertTrue(body["ok"])
        self.assertFalse(body["meta"]["cached"])
        self.assertEqual(body["meta"]["source"], "anilist")
        self.assertEqual(body["meta"]["pageInfo"]["total"], 2)

        items = body["data"]["items"]
        self.assertEqual(len(items), 2)

        first = items[0]
        self.assertEqual(first["id"], 176754)
        self.assertEqual(first["name"], "Frieren")
        self.assertEqual(first["nameNative"], "フリーレン")
        self.assertEqual(first["alternatives"], ["Frieren the Slayer"])
        self.assertEqual(first["favourites"], 18420)
        self.assertEqual(len(first["topAnime"]), 1)
        self.assertEqual(first["topAnime"][0]["id"], 154587)
        self.assertEqual(first["topAnime"][0]["role"], "Main")

        # Valid character whose only returned appearance is adult stays present with empty topAnime.
        second = items[1]
        self.assertEqual(second["id"], 22222)
        self.assertEqual(second["topAnime"], [])

        sent_payload = self.mock_session.post.call_args.kwargs["json"]
        self.assertEqual(sent_payload["variables"]["sort"], ["FAVOURITES_DESC"])
        self.assertEqual(sent_payload["variables"]["page"], 1)
        self.assertEqual(sent_payload["variables"]["perPage"], 12)

        # Second call hits cache with zero extra network POSTs.
        cached_resp = self.client.get("/api/characters/popular")
        self.assertEqual(cached_resp.status_code, 200)
        self.assertTrue(cached_resp.get_json()["meta"]["cached"])
        self.mock_session.post.assert_called_once()

    def test_search_characters_supports_query_empty_fallback_and_sorts(self) -> None:
        self.mock_session.post.return_value = _make_mock_response(200, _sample_page_payload())

        resp = self.client.get("/api/characters/search?q=Frieren&per_page=5")
        self.assertEqual(resp.status_code, 200)
        body = resp.get_json()
        self.assertEqual(body["data"]["query"], "Frieren")
        self.assertEqual(body["data"]["sort"], "relevance")
        vars_sent = self.mock_session.post.call_args.kwargs["json"]["variables"]
        self.assertEqual(vars_sent["search"], "Frieren")
        self.assertEqual(vars_sent["sort"], ["SEARCH_MATCH", "FAVOURITES_DESC"])
        self.assertEqual(vars_sent["perPage"], 5)

        # Empty query + relevance avoids SEARCH_MATCH and uses FAVOURITES_DESC.
        empty_resp = self.client.get("/api/characters/search?search=&sort=relevance&page=2")
        self.assertEqual(empty_resp.status_code, 200)
        empty_body = empty_resp.get_json()
        self.assertEqual(empty_body["data"]["query"], "")
        self.assertEqual(empty_body["data"]["sort"], "popular-desc")
        empty_vars = self.mock_session.post.call_args.kwargs["json"]["variables"]
        self.assertNotIn("search", empty_vars)
        self.assertEqual(empty_vars["sort"], ["FAVOURITES_DESC"])
        self.assertEqual(empty_vars["page"], 2)

    def test_search_and_pagination_validation_errors(self) -> None:
        too_long = "a" * 81
        for url in [
            f"/api/characters/search?q={too_long}",
            "/api/characters/search?sort=invalid-sort",
            "/api/characters/popular?page=0",
            "/api/characters/popular?perPage=26",
            "/api/characters/popular?page=٢",
        ]:
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 400, msg=f"Expected 400 for {url}")
            body = resp.get_json()
            self.assertFalse(body["ok"])
            self.assertEqual(body["error"]["code"], "VALIDATION_ERROR")

        self.mock_session.post.assert_not_called()

    def test_character_detail_strips_spoilers_html_adult_media_and_caches(self) -> None:
        self.mock_session.post.return_value = _make_mock_response(200, _sample_detail_payload())

        resp = self.client.get("/api/characters/176754")
        self.assertEqual(resp.status_code, 200)
        body = resp.get_json()
        self.assertTrue(body["ok"])
        self.assertFalse(body["meta"]["cached"])

        char = body["data"]["character"]
        self.assertEqual(char["id"], 176754)
        self.assertEqual(char["gender"], "Female")
        self.assertEqual(char["age"], "1000+")
        self.assertEqual(char["dateOfBirth"], {"year": None, "month": 6, "day": 21})

        desc = char["description"]
        self.assertIn("Elven mage & former member of the Hero Party.", desc)
        self.assertIn("Travels north to Aureole.", desc)
        self.assertIn("[Spoiler hidden]", desc)
        self.assertNotIn("Aura the Guillotine", desc)
        self.assertNotIn("Entity encoded spoiler", desc)
        self.assertNotIn("Unclosed trailing spoiler", desc)
        self.assertNotIn("<script>", desc)
        self.assertNotIn("<i>", desc)

        appearances = char["appearances"]
        self.assertEqual(len(appearances), 1)
        self.assertEqual(appearances[0]["role"], "Main")
        self.assertEqual(appearances[0]["anime"]["id"], 154587)
        self.assertEqual(appearances[0]["anime"]["score"], 9.1)
        self.assertEqual(len(appearances[0]["voiceActors"]), 3)
        self.assertEqual(appearances[0]["voiceActors"][0]["language"], "Japanese")
        self.assertEqual(appearances[0]["voiceActors"][2]["language"], "English")

        cached_resp = self.client.get("/api/characters/176754")
        self.assertEqual(cached_resp.status_code, 200)
        self.assertTrue(cached_resp.get_json()["meta"]["cached"])
        self.mock_session.post.assert_called_once()

    def test_character_not_found_does_not_alter_existing_anime_not_found(self) -> None:
        self.mock_session.post.return_value = _make_mock_response(200, {"data": {"Character": None}})
        resp = self.client.get("/api/characters/999999")
        self.assertEqual(resp.status_code, 404)
        body = resp.get_json()
        self.assertFalse(body["ok"])
        self.assertEqual(body["error"]["code"], "NOT_FOUND")
        self.assertIn("Character with id 999999", body["error"]["message"])

        self.mock_session.post.return_value = _make_mock_response(
            404,
            {"errors": [{"message": "Not Found.", "status": 404}]},
        )
        gql_resp = self.client.get("/api/characters/999998")
        self.assertEqual(gql_resp.status_code, 404)
        self.assertEqual(
            gql_resp.get_json()["error"]["message"],
            "Character with id 999998 was not found.",
        )

        # Shared anime error behaviour remains completely unchanged.
        with self.assertRaises(AniListNotFoundError) as anime_gql_err:
            self.anilist_client.get_anime_by_id(999997)
        self.assertEqual(str(anime_gql_err.exception), "Requested anime was not found on AniList.")

        self.mock_session.post.return_value = _make_mock_response(200, {"data": {"Media": None}})
        with self.assertRaises(AniListNotFoundError) as anime_null_err:
            self.anilist_client.get_anime_by_id(999996)
        self.assertEqual(str(anime_null_err.exception), "Anime with id 999996 was not found.")

    def test_upstream_rate_limit_timeout_and_connection_errors(self) -> None:
        self.mock_session.post.return_value = _make_mock_response(
            429,
            {"errors": [{"message": "Too Many Requests", "status": 429}]},
            headers={"Retry-After": "45"},
        )
        rate_resp = self.client.get("/api/characters/popular")
        self.assertEqual(rate_resp.status_code, 429)
        self.assertEqual(rate_resp.headers.get("Retry-After"), "45")
        self.assertEqual(rate_resp.get_json()["error"]["code"], "RATE_LIMITED")

        # Active cooldown blocks subsequent uncached calls without touching network.
        cooldown_resp = self.client.get("/api/characters/search?q=Fern")
        self.assertEqual(cooldown_resp.status_code, 429)
        self.mock_session.post.assert_called_once()

        # Clear cooldown and verify timeout / connection / malformed JSON mapping.
        self.anilist_client._cooldown_until = 0.0
        self.mock_session.post.side_effect = requests.Timeout("timed out")
        timeout_resp = self.client.get("/api/characters/popular")
        self.assertEqual(timeout_resp.status_code, 504)
        self.assertEqual(timeout_resp.get_json()["error"]["code"], "UPSTREAM_TIMEOUT")

        self.mock_session.post.side_effect = requests.ConnectionError("offline")
        conn_resp = self.client.get("/api/characters/popular")
        self.assertEqual(conn_resp.status_code, 503)
        self.assertEqual(conn_resp.get_json()["error"]["code"], "UPSTREAM_UNAVAILABLE")

        self.mock_session.post.side_effect = None
        self.mock_session.post.return_value = _make_mock_response(502, ValueError("bad json"))
        bad_json_resp = self.client.get("/api/characters/popular")
        self.assertEqual(bad_json_resp.status_code, 502)
        self.assertEqual(bad_json_resp.get_json()["error"]["code"], "UPSTREAM_INVALID_RESPONSE")


if __name__ == "__main__":
    unittest.main()
