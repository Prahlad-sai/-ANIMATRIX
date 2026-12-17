"""Unit tests for Phase 7 Step 7.2b RecommendationService."""

from __future__ import annotations

from contextlib import closing
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.database import DatabaseManager, get_connection, init_db  # noqa: E402
from backend.services import (  # noqa: E402
    AniListClient,
    AniListRateLimitError,
    AniListUpstreamError,
    AuthService,
    RecommendationService,
    RecommendationUpstreamError,
    RecommendationValidationError,
    TTLCache,
)
from backend.services.recommendation_service import _compute_seed_weight  # noqa: E402


def _anime_summary(
    anime_id: int,
    *,
    title: str | None = None,
    genres: list[str] | None = None,
    average_score: int | None = 85,
    popularity: int = 100000,
    fmt: str = "TV",
    episodes: int | None = 24,
    year: int | None = 2023,
) -> dict:
    return {
        "id": anime_id,
        "title": title or f"Anime {anime_id}",
        "titleRomaji": title or f"Anime {anime_id}",
        "titleEnglish": title or f"Anime {anime_id}",
        "titleNative": "",
        "score": round(average_score / 10.0, 1) if average_score else None,
        "averageScore": average_score,
        "status": "Finished",
        "rawStatus": "FINISHED",
        "format": fmt,
        "rawFormat": fmt,
        "episodes": episodes,
        "season": "Fall",
        "rawSeason": "FALL",
        "year": year,
        "genres": genres if genres is not None else ["Fantasy", "Adventure"],
        "posterUrl": f"https://cdn.example.com/{anime_id}.jpg",
        "coverColor": "#7c5cff",
        "popularity": popularity,
        "trending": 500,
        "siteUrl": f"https://anilist.co/anime/{anime_id}",
    }


def _make_mock_http_response(
    status_code: int,
    payload: object,
    headers: dict[str, str] | None = None,
) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status_code
    resp.ok = 200 <= status_code < 300
    resp.headers = headers or {}
    resp.json.return_value = payload
    return resp


def _raw_anilist_media(
    anime_id: int,
    *,
    title_en: str,
    genres: list[str],
    average_score: int = 86,
    popularity: int = 120000,
) -> dict:
    return {
        "id": anime_id,
        "isAdult": False,
        "type": "ANIME",
        "title": {
            "romaji": title_en,
            "english": title_en,
            "native": f"アニメ{anime_id}",
        },
        "format": "TV",
        "status": "FINISHED",
        "episodes": 24,
        "season": "FALL",
        "seasonYear": 2023,
        "averageScore": average_score,
        "popularity": popularity,
        "trending": 450,
        "genres": genres,
        "coverImage": {
            "extraLarge": f"https://cdn.example.com/{anime_id}.jpg",
            "color": "#7c5cff",
        },
        "siteUrl": f"https://anilist.co/anime/{anime_id}",
    }


class TestRecommendationService(unittest.TestCase):
    """Verify recommendation scoring, exclusions, caching, digest invalidation, and fallbacks."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "rec_service.sqlite3"
        init_db(self.db_path)
        self.db = DatabaseManager(self.db_path)
        self.auth = AuthService(self.db)
        self.user_a = self.auth.register_user(
            email="a@example.com",
            password="Password123!",
            username="user_a",
            display_name="User A",
        )
        self.user_b = self.auth.register_user(
            email="b@example.com",
            password="Password123!",
            username="user_b",
            display_name="User B",
        )

        self.mock_anilist = MagicMock()
        self.mock_anilist.get_popular.return_value = {
            "items": [
                _anime_summary(1001, title="Popular Fantasy", genres=["Fantasy"], average_score=88, popularity=200000),
                _anime_summary(1002, title="Popular Sci-Fi", genres=["Sci-Fi", "Thriller"], average_score=90, popularity=180000),
                _anime_summary(1003, title="Popular Action", genres=["Action"], average_score=80, popularity=220000),
            ],
            "pageInfo": {},
            "cached": False,
        }
        self.mock_anilist.get_trending.return_value = {
            "items": [
                _anime_summary(1001, title="Popular Fantasy", genres=["Fantasy"], average_score=88, popularity=200000),
                _anime_summary(1004, title="Trending Comedy", genres=["Comedy"], average_score=82, popularity=90000),
            ],
            "pageInfo": {},
            "cached": False,
        }
        self.mock_anilist.search_anime.return_value = {
            "items": [
                _anime_summary(2001, title="Top Sci-Fi Pick", genres=["Sci-Fi", "Mystery"], average_score=89, popularity=150000),
            ],
            "pageInfo": {},
            "cached": False,
        }
        self.mock_anilist.get_anime_summaries_by_ids.return_value = {}

        self.cache = TTLCache(default_ttl_seconds=120, max_entries=64)
        self.service = RecommendationService(self.db, self.mock_anilist, cache=self.cache)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _insert_library(
        self,
        user_id: int,
        anilist_id: int,
        status: str = "completed",
        score: int | None = None,
        progress: int = 0,
        notes: str | None = None,
    ) -> None:
        with closing(get_connection(self.db_path)) as conn:
            with conn:
                conn.execute(
                    """
                    INSERT INTO library_entries (
                        user_id, anilist_id, anime_title_snapshot, anime_poster_snapshot,
                        episodes_total_snapshot, status, score, progress, notes
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        user_id,
                        anilist_id,
                        f"Seed {anilist_id}",
                        f"https://cdn.example.com/{anilist_id}.jpg",
                        12,
                        status,
                        score,
                        progress,
                        notes,
                    ),
                )

    def _insert_review(self, user_id: int, anilist_id: int, rating: int) -> int:
        with closing(get_connection(self.db_path)) as conn:
            with conn:
                cur = conn.execute(
                    """
                    INSERT INTO reviews (
                        author_id, anilist_id, anime_title_snapshot, anime_poster_snapshot,
                        rating, title, body, spoiler
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 0);
                    """,
                    (
                        user_id,
                        anilist_id,
                        f"Reviewed {anilist_id}",
                        f"https://cdn.example.com/{anilist_id}.jpg",
                        rating,
                        "Review title",
                        "Review body",
                    ),
                )
                return int(cur.lastrowid)

    def test_guest_cold_start_recommendations(self) -> None:
        res = self.service.get_recommendations(user_id=None, page=1, per_page=12)
        self.assertEqual(res["mode"], "guest_fallback")
        self.assertFalse(res["isPersonalized"])
        self.assertEqual(res["excludedCount"], 0)
        self.assertEqual(res["profileSummary"], {"hasSignals": False, "seedCount": 0, "topGenres": []})
        # Deduplicated 1001..1004 = 4 items
        self.assertEqual(len(res["items"]), 4)
        self.mock_anilist.get_anime_summaries_by_ids.assert_not_called()

    def test_authenticated_empty_library_cold_start(self) -> None:
        res = self.service.get_recommendations(user_id=self.user_a["id"], page=1, per_page=12)
        self.assertEqual(res["mode"], "cold_start")
        self.assertFalse(res["isPersonalized"])
        self.assertEqual(res["excludedCount"], 0)
        self.assertFalse(res["profileSummary"]["hasSignals"])
        self.assertEqual(len(res["items"]), 4)

    def test_status_signal_weights_and_high_rated_dropped_not_negative(self) -> None:
        # 101: completed unrated -> +2.5 (Drama)
        # 102: watching unrated -> +2.0 (Sci-Fi)
        # 103: on_hold unrated -> +0.8 (Mystery)
        # 104: plan_to_watch unrated -> +0.6 (Mecha)
        # 105: dropped unrated -> -1.5 (Horror)
        # 106: dropped rated 9 -> +1.28 (Music) -> NOT negative!
        # 107: completed rated 2 -> -1.94 (Sports) -> negative!
        self._insert_library(self.user_a["id"], 101, status="completed", score=None)
        self._insert_library(self.user_a["id"], 102, status="watching", score=None)
        self._insert_library(self.user_a["id"], 103, status="on_hold", score=None)
        self._insert_library(self.user_a["id"], 104, status="plan_to_watch", score=None)
        self._insert_library(self.user_a["id"], 105, status="dropped", score=None)
        self._insert_library(self.user_a["id"], 106, status="dropped", score=9)
        self._insert_library(self.user_a["id"], 107, status="completed", score=2)

        self.mock_anilist.get_anime_summaries_by_ids.return_value = {
            101: _anime_summary(101, genres=["Drama"]),
            102: _anime_summary(102, genres=["Sci-Fi"]),
            103: _anime_summary(103, genres=["Mystery"]),
            104: _anime_summary(104, genres=["Mecha"]),
            105: _anime_summary(105, genres=["Horror"]),
            106: _anime_summary(106, genres=["Music"]),
            107: _anime_summary(107, genres=["Sports"]),
        }
        self.mock_anilist.get_popular.return_value = {
            "items": [
                _anime_summary(501, title="Music Show", genres=["Music"], average_score=80),
                _anime_summary(502, title="Horror Show", genres=["Horror"], average_score=80),
                _anime_summary(503, title="Sports Show", genres=["Sports"], average_score=80),
                _anime_summary(504, title="Drama Show", genres=["Drama"], average_score=80),
            ],
            "pageInfo": {},
            "cached": False,
        }
        self.mock_anilist.get_trending.return_value = {"items": [], "pageInfo": {}, "cached": False}
        self.mock_anilist.search_anime.return_value = {"items": [], "pageInfo": {}, "cached": False}

        res = self.service.get_recommendations(user_id=self.user_a["id"])
        self.assertEqual(res["mode"], "personalized")
        self.assertTrue(res["isPersonalized"])
        self.assertEqual(res["profileSummary"]["topGenres"], ["Drama", "Sci-Fi", "Music"])
        ranked_ids = [item["id"] for item in res["items"]]
        # Drama (+2.5) > Music (high-rated dropped, +1.28) > Horror/Sports (negative)
        self.assertEqual(ranked_ids[0], 504)
        self.assertLess(ranked_ids.index(501), ranked_ids.index(502))
        self.assertLess(ranked_ids.index(501), ranked_ids.index(503))

    def test_review_only_user_and_library_review_rating_merge(self) -> None:
        # User A has only a review (no library entry) -> personalized.
        self._insert_review(self.user_a["id"], 901, rating=9)
        # User B has library score 10 + review rating 8 on same anime (mean=9) vs dropped 6 (neutral)
        self._insert_library(self.user_b["id"], 901, status="completed", score=10)
        self._insert_review(self.user_b["id"], 901, rating=8)
        self._insert_library(self.user_b["id"], 902, status="dropped", score=6)

        self.mock_anilist.get_anime_summaries_by_ids.return_value = {
            901: _anime_summary(901, genres=["Sci-Fi"]),
            902: _anime_summary(902, genres=["Horror"]),
        }

        res_a = self.service.get_recommendations(user_id=self.user_a["id"])
        self.assertTrue(res_a["isPersonalized"])
        self.assertEqual(res_a["profileSummary"]["topGenres"], ["Sci-Fi"])
        self.assertEqual(res_a["excludedCount"], 1)

        res_b = self.service.get_recommendations(user_id=self.user_b["id"])
        self.assertTrue(res_b["isPersonalized"])
        self.assertEqual(res_b["profileSummary"]["topGenres"], ["Sci-Fi"])
        self.assertEqual(res_b["excludedCount"], 2)

    def test_no_positive_genres_falls_back_to_cold_start(self) -> None:
        # User only dropped shows with rating 2 -> all genre weights negative -> cold_start.
        self._insert_library(self.user_a["id"], 1001, status="dropped", score=2)
        self.mock_anilist.get_anime_summaries_by_ids.return_value = {
            1001: _anime_summary(1001, genres=["Fantasy"]),
        }

        res = self.service.get_recommendations(user_id=self.user_a["id"])
        self.assertEqual(res["mode"], "cold_start")
        self.assertFalse(res["isPersonalized"])
        # Still excludes 1001 already in library!
        returned_ids = {item["id"] for item in res["items"]}
        self.assertNotIn(1001, returned_ids)

    def test_excludes_all_library_and_reviewed_anime_and_deduplicates(self) -> None:
        self._insert_library(self.user_a["id"], 1001, status="completed", score=9)
        self._insert_library(self.user_a["id"], 1003, status="plan_to_watch", score=None)
        self._insert_review(self.user_a["id"], 1004, rating=8)

        self.mock_anilist.get_anime_summaries_by_ids.return_value = {
            1001: _anime_summary(1001, genres=["Fantasy", "Adventure"]),
            1003: _anime_summary(1003, genres=["Action"]),
            1004: _anime_summary(1004, genres=["Comedy"]),
        }
        # Duplicate 2001 across popular + search_anime pools
        self.mock_anilist.get_popular.return_value["items"].append(
            _anime_summary(2001, title="Top Sci-Fi Pick", genres=["Sci-Fi"], average_score=89)
        )

        res = self.service.get_recommendations(user_id=self.user_a["id"])
        returned_ids = [item["id"] for item in res["items"]]
        self.assertEqual(len(returned_ids), len(set(returned_ids)))
        self.assertNotIn(1001, returned_ids)
        self.assertNotIn(1003, returned_ids)
        self.assertNotIn(1004, returned_ids)
        self.assertEqual(res["excludedCount"], 3)

    def test_deterministic_tie_breaking(self) -> None:
        self.mock_anilist.get_popular.return_value = {
            "items": [
                _anime_summary(302, title="B", genres=["Action"], average_score=85, popularity=100000),
                _anime_summary(301, title="A", genres=["Action"], average_score=85, popularity=100000),
                _anime_summary(303, title="C", genres=["Action"], average_score=85, popularity=150000),
            ],
            "pageInfo": {},
            "cached": False,
        }
        self.mock_anilist.get_trending.return_value = {"items": [], "pageInfo": {}, "cached": False}

        first = [i["id"] for i in self.service.get_recommendations()["items"]]
        self.cache.clear()
        second = [i["id"] for i in self.service.get_recommendations()["items"]]
        self.assertEqual(first, [303, 301, 302])
        self.assertEqual(first, second)

    def test_pagination_and_validation_bounds(self) -> None:
        self.mock_anilist.get_popular.return_value = {
            "items": [_anime_summary(100 + i, genres=["Action"], popularity=1000 - i) for i in range(5)],
            "pageInfo": {},
            "cached": False,
        }
        self.mock_anilist.get_trending.return_value = {"items": [], "pageInfo": {}, "cached": False}

        p1 = self.service.get_recommendations(page=1, per_page=2)
        p2 = self.service.get_recommendations(page=2, per_page=2)
        p3 = self.service.get_recommendations(page=3, per_page=2)
        p4 = self.service.get_recommendations(page=4, per_page=2)

        self.assertEqual([i["id"] for i in p1["items"]], [100, 101])
        self.assertEqual([i["id"] for i in p2["items"]], [102, 103])
        self.assertEqual([i["id"] for i in p3["items"]], [104])
        self.assertEqual(p4["items"], [])
        self.assertTrue(p1["pagination"]["hasNext"])
        self.assertFalse(p1["pagination"]["hasPrev"])
        self.assertTrue(p3["pagination"]["hasPrev"])
        self.assertFalse(p3["pagination"]["hasNext"])
        self.assertEqual(p1["pagination"]["totalPages"], 3)

        for bad_kwargs in (
            {"page": 0, "per_page": 12},
            {"page": -1, "per_page": 12},
            {"page": True, "per_page": 12},
            {"page": 1, "per_page": 0},
            {"page": 1, "per_page": 25},
        ):
            with self.assertRaises(RecommendationValidationError):
                self.service.get_recommendations(**bad_kwargs)  # type: ignore[arg-type]

    def test_cache_reuse_and_digest_invalidation_on_signals_and_deletions(self) -> None:
        self._insert_library(self.user_a["id"], 101, status="completed", score=9, progress=12, notes="great")
        self.mock_anilist.get_anime_summaries_by_ids.return_value = {
            101: _anime_summary(101, genres=["Sci-Fi"]),
        }

        first = self.service.get_recommendations(user_id=self.user_a["id"])
        self.assertFalse(first["cached"])
        call_count_after_first = self.mock_anilist.get_popular.call_count

        # Unchanged signals -> cached hit
        second = self.service.get_recommendations(user_id=self.user_a["id"])
        self.assertTrue(second["cached"])
        self.assertEqual(self.mock_anilist.get_popular.call_count, call_count_after_first)

        # Progress and notes-only edit -> digest unchanged -> cache hit!
        with closing(get_connection(self.db_path)) as conn:
            with conn:
                conn.execute(
                    "UPDATE library_entries SET progress = 24, notes = 'rewatched' WHERE user_id = ? AND anilist_id = 101;",
                    (self.user_a["id"],),
                )
        after_notes = self.service.get_recommendations(user_id=self.user_a["id"])
        self.assertTrue(after_notes["cached"])

        # Score edit in library -> digest changes -> cache invalidated immediately!
        with closing(get_connection(self.db_path)) as conn:
            with conn:
                conn.execute(
                    "UPDATE library_entries SET score = 4 WHERE user_id = ? AND anilist_id = 101;",
                    (self.user_a["id"],),
                )
        after_score = self.service.get_recommendations(user_id=self.user_a["id"])
        self.assertFalse(after_score["cached"])

        # Library delete -> digest changes to empty state -> cold_start!
        with closing(get_connection(self.db_path)) as conn:
            with conn:
                conn.execute(
                    "DELETE FROM library_entries WHERE user_id = ? AND anilist_id = 101;",
                    (self.user_a["id"],),
                )
        after_lib_delete = self.service.get_recommendations(user_id=self.user_a["id"])
        self.assertFalse(after_lib_delete["cached"])
        self.assertEqual(after_lib_delete["mode"], "cold_start")

        # Review add + review update + review delete -> each produces a distinct digest!
        review_id = self._insert_review(self.user_a["id"], 102, rating=10)
        self._insert_review(self.user_a["id"], 103, rating=9)
        self.mock_anilist.get_anime_summaries_by_ids.return_value[102] = _anime_summary(102, genres=["Fantasy"])
        self.mock_anilist.get_anime_summaries_by_ids.return_value[103] = _anime_summary(103, genres=["Drama"])
        after_review_add = self.service.get_recommendations(user_id=self.user_a["id"])
        self.assertFalse(after_review_add["cached"])
        self.assertEqual(after_review_add["excludedCount"], 2)

        with closing(get_connection(self.db_path)) as conn:
            with conn:
                conn.execute("UPDATE reviews SET rating = 2 WHERE id = ?;", (review_id,))
        after_review_edit = self.service.get_recommendations(user_id=self.user_a["id"])
        self.assertFalse(after_review_edit["cached"])

        with closing(get_connection(self.db_path)) as conn:
            with conn:
                conn.execute("DELETE FROM reviews WHERE id = ?;", (review_id,))
        after_review_delete = self.service.get_recommendations(user_id=self.user_a["id"])
        self.assertFalse(after_review_delete["cached"])
        self.assertEqual(after_review_delete["excludedCount"], 1)

    def test_anilist_batch_failure_degrades_gracefully_without_single_lookup(self) -> None:
        self._insert_library(self.user_a["id"], 1001, status="completed", score=9)
        self.mock_anilist.get_anime_summaries_by_ids.side_effect = AniListRateLimitError("429", retry_after=30)

        res = self.service.get_recommendations(user_id=self.user_a["id"])
        self.assertEqual(res["mode"], "cold_start")
        self.assertFalse(res["isPersonalized"])
        self.assertNotIn(1001, {item["id"] for item in res["items"]})
        self.mock_anilist.get_anime_by_id.assert_not_called()

    def test_empty_candidate_pools_and_total_upstream_failure(self) -> None:
        self.mock_anilist.get_popular.return_value = {"items": [], "pageInfo": {}, "cached": False}
        self.mock_anilist.get_trending.return_value = {"items": [], "pageInfo": {}, "cached": False}
        empty_res = self.service.get_recommendations()
        self.assertEqual(empty_res["items"], [])
        self.assertEqual(empty_res["pagination"]["total"], 0)

        self.cache.clear()
        self.mock_anilist.get_popular.side_effect = AniListUpstreamError("down", status_code=503)
        self.mock_anilist.get_trending.side_effect = AniListUpstreamError("down", status_code=503)
        with self.assertRaises(RecommendationUpstreamError):
            self.service.get_recommendations()

    def test_cached_anilist_dicts_are_not_mutated(self) -> None:
        seed_cached = _anime_summary(101, genres=["Fantasy"])
        cand_cached = _anime_summary(1001, genres=["Fantasy"])
        self.mock_anilist.get_anime_summaries_by_ids.return_value = {101: seed_cached}
        self.mock_anilist.get_popular.return_value = {"items": [cand_cached], "pageInfo": {}, "cached": False}
        self.mock_anilist.get_trending.return_value = {"items": [], "pageInfo": {}, "cached": False}
        self.mock_anilist.search_anime.return_value = {"items": [], "pageInfo": {}, "cached": False}

        self._insert_library(self.user_a["id"], 101, status="completed", score=10)
        res = self.service.get_recommendations(user_id=self.user_a["id"])
        self.assertEqual(len(res["items"]), 1)
        self.assertIn("reasons", res["items"][0])
        self.assertNotIn("reasons", cand_cached)
        self.assertNotIn("reasons", seed_cached)
        self.assertNotIn("status", res["items"][0])

    def test_compute_seed_weight_all_branches_and_boundaries(self) -> None:
        # Unrated base weights
        self.assertAlmostEqual(_compute_seed_weight("completed", None, None), 2.5)
        self.assertAlmostEqual(_compute_seed_weight("watching", None, None), 2.0)
        self.assertAlmostEqual(_compute_seed_weight("on_hold", None, None), 0.8)
        self.assertAlmostEqual(_compute_seed_weight("plan_to_watch", None, None), 0.6)
        self.assertAlmostEqual(_compute_seed_weight("dropped", None, None), -1.5)
        self.assertAlmostEqual(_compute_seed_weight(None, None, None), 1.0)

        # Non-dropped rated >= 6: status_base + 2 * r_val, where r_val = (eff_rating - 5.5) / 4.5
        self.assertAlmostEqual(
            _compute_seed_weight("completed", 6, None),
            2.5 + 2.0 * ((6.0 - 5.5) / 4.5),
        )
        self.assertAlmostEqual(
            _compute_seed_weight("watching", 6, None),
            2.0 + 2.0 * ((6.0 - 5.5) / 4.5),
        )
        self.assertAlmostEqual(
            _compute_seed_weight("plan_to_watch", 8, 6),
            0.6 + 2.0 * ((7.0 - 5.5) / 4.5),
        )
        self.assertAlmostEqual(
            _compute_seed_weight("completed", 10, None),
            4.5,
        )
        self.assertAlmostEqual(
            _compute_seed_weight(None, None, 9),
            1.0 + 2.0 * ((9.0 - 5.5) / 4.5),
        )

        # Non-dropped rated <= 5 (and merged mean < 6.0): 2.5 * r_val
        self.assertAlmostEqual(
            _compute_seed_weight("completed", 5, None),
            2.5 * ((5.0 - 5.5) / 4.5),
        )
        self.assertAlmostEqual(
            _compute_seed_weight("watching", 1, None),
            -2.5,
        )
        self.assertAlmostEqual(
            _compute_seed_weight(None, None, 5),
            2.5 * ((5.0 - 5.5) / 4.5),
        )
        self.assertAlmostEqual(
            _compute_seed_weight("completed", 5, 6),
            2.5 * ((5.5 - 5.5) / 4.5),
        )

        # Dropped rated >= 7: 0.5 + r_val
        self.assertAlmostEqual(
            _compute_seed_weight("dropped", 7, None),
            0.5 + ((7.0 - 5.5) / 4.5),
        )
        self.assertAlmostEqual(
            _compute_seed_weight("dropped", 10, None),
            1.5,
        )

        # Dropped rated exactly 6: 0.0
        self.assertAlmostEqual(_compute_seed_weight("dropped", 6, None), 0.0)
        self.assertAlmostEqual(_compute_seed_weight("dropped", 5, 7), 0.0)

        # Dropped rated <= 5: -1.5 + 1.5 * r_val
        self.assertAlmostEqual(
            _compute_seed_weight("dropped", 5, None),
            -1.5 + 1.5 * ((5.0 - 5.5) / 4.5),
        )
        self.assertAlmostEqual(
            _compute_seed_weight("dropped", 1, None),
            -3.0,
        )

    def test_genre_affinity_normalization_multi_seed_and_clamps(self) -> None:
        # Multi-seed contribution to Sci-Fi (2.0 + 2.0 = +4.0 -> max_pos = 4.0 -> +1.0)
        # Positive Action (+2.0 / 4.0 = +0.5)
        # Negative Drama (-1.0 / 4.0 = -0.25)
        # Strong negative Horror (-3.0 / 4.0 = -0.75 -> lower-clamped to -0.5)
        self.mock_anilist.get_anime_summaries_by_ids.return_value = {
            101: _anime_summary(101, genres=["Sci-Fi", "Action"]),
            102: _anime_summary(102, genres=["Sci-Fi"]),
            103: _anime_summary(103, genres=["Drama"]),
            104: _anime_summary(104, genres=["Horror"]),
        }
        normalized, top_positive, hydrated_count = self.service._build_genre_profile(
            {101: 2.0, 102: 2.0, 103: -1.0, 104: -3.0}
        )
        self.assertEqual(hydrated_count, 4)
        self.assertAlmostEqual(normalized["Sci-Fi"], 1.0)
        self.assertAlmostEqual(normalized["Action"], 0.5)
        self.assertAlmostEqual(normalized["Drama"], -0.25)
        self.assertAlmostEqual(normalized["Horror"], -0.5)
        self.assertEqual(top_positive, ["Sci-Fi", "Action"])

        # Direct _score_and_rank check: normalized negative affinity pushes Drama below neutral Comedy
        # despite higher averageScore, while upper/lower clamps keep genre_match bounded to [-0.5, 1.0].
        candidates = {
            301: (_anime_summary(301, title="Sci-Fi Hit", genres=["Sci-Fi"], average_score=70, popularity=50000), {"popular"}),
            302: (_anime_summary(302, title="Action Pick", genres=["Action"], average_score=70, popularity=50000), {"popular"}),
            303: (_anime_summary(303, title="Neutral Comedy", genres=["Comedy"], average_score=70, popularity=50000), {"popular"}),
            304: (_anime_summary(304, title="Negative Drama", genres=["Drama"], average_score=75, popularity=50000), {"popular"}),
            305: (_anime_summary(305, title="Clamped Horror", genres=["Horror"], average_score=80, popularity=50000), {"popular"}),
        }
        ranked = self.service._score_and_rank(
            candidates,
            excluded_ids=set(),
            normalized_genres={"Sci-Fi": 2.5, "Action": 0.5, "Drama": -0.25, "Horror": -2.0},
            is_personalized=True,
        )
        self.assertEqual([item["id"] for item in ranked], [301, 302, 303, 304, 305])

        # Exact positive + negative cancellation on the same genre leaves zero positive genres -> cold_start.
        self._insert_library(self.user_a["id"], 201, status="completed", score=None)  # +2.5
        self._insert_library(self.user_a["id"], 202, status="watching", score=1)  # -2.5
        self.mock_anilist.get_anime_summaries_by_ids.return_value = {
            201: _anime_summary(201, genres=["Mecha"]),
            202: _anime_summary(202, genres=["Mecha"]),
        }
        cancel_res = self.service.get_recommendations(user_id=self.user_a["id"])
        self.assertEqual(cancel_res["mode"], "cold_start")
        self.assertFalse(cancel_res["isPersonalized"])
        self.assertEqual(cancel_res["profileSummary"]["topGenres"], [])

    def test_empty_and_missing_genre_metadata_handling(self) -> None:
        # Seeds whose batch metadata omits genres or returns empty/malformed genre lists
        # must not invent fallback genres and should degrade cleanly to cold_start.
        self._insert_library(self.user_a["id"], 101, status="completed", score=9)
        self._insert_library(self.user_a["id"], 102, status="watching", score=8)
        self._insert_library(self.user_a["id"], 103, status="completed", score=8)
        self._insert_library(self.user_a["id"], 104, status="completed", score=7)
        self.mock_anilist.get_anime_summaries_by_ids.return_value = {
            101: {"id": 101, "title": "Empty Genres", "genres": []},
            102: {"id": 102, "title": "Missing Genres Key"},
            103: {"id": 103, "title": "Malformed Genres", "genres": ["   ", "", 42, None]},
            # 104 omitted from AniList batch response
        }

        res = self.service.get_recommendations(user_id=self.user_a["id"])
        self.assertEqual(res["mode"], "cold_start")
        self.assertFalse(res["isPersonalized"])
        self.assertEqual(res["excludedCount"], 4)
        self.assertEqual(res["profileSummary"], {"hasSignals": True, "seedCount": 4, "topGenres": []})

        # Adding one seed with valid genres alongside empty/missing ones should use only the valid seed.
        self._insert_library(self.user_b["id"], 101, status="completed", score=9)
        self._insert_library(self.user_b["id"], 105, status="completed", score=9)
        self.mock_anilist.get_anime_summaries_by_ids.return_value = {
            101: {"id": 101, "title": "Empty Genres", "genres": []},
            105: {"id": 105, "title": "Valid Seed", "genres": ["Mystery", "Mystery"]},
        }
        res_mixed = self.service.get_recommendations(user_id=self.user_b["id"])
        self.assertEqual(res_mixed["mode"], "personalized")
        self.assertTrue(res_mixed["isPersonalized"])
        self.assertEqual(res_mixed["profileSummary"]["topGenres"], ["Mystery"])

    def test_real_anilist_client_http_transport_integration(self) -> None:
        self._insert_library(self.user_a["id"], 501, status="completed", score=10)

        mock_session = MagicMock()
        mock_session.headers = {}
        recorded_requests: list[dict] = []

        def fake_post(url: str, *, json: dict, timeout: int) -> MagicMock:
            self.assertEqual(url, "https://graphql.anilist.co")
            self.assertEqual(timeout, 10)
            variables = json.get("variables", {})
            recorded_requests.append({"query": json.get("query", ""), "variables": variables})

            if "idIn" in variables:
                return _make_mock_http_response(
                    200,
                    {
                        "data": {
                            "Page": {
                                "media": [
                                    _raw_anilist_media(
                                        501,
                                        title_en="Seed Sci-Fi Mystery",
                                        genres=["Sci-Fi", "Mystery"],
                                        average_score=90,
                                        popularity=250000,
                                    )
                                ]
                            }
                        }
                    },
                )

            if "genreIn" in variables:
                return _make_mock_http_response(
                    200,
                    {
                        "data": {
                            "Page": {
                                "pageInfo": {
                                    "total": 1,
                                    "perPage": 25,
                                    "currentPage": 1,
                                    "lastPage": 1,
                                    "hasNextPage": False,
                                },
                                "media": [
                                    _raw_anilist_media(
                                        2001,
                                        title_en="Genre Match Show",
                                        genres=["Sci-Fi", "Mystery"],
                                        average_score=91,
                                        popularity=180000,
                                    )
                                ],
                            }
                        }
                    },
                )

            if variables.get("sort") == ["POPULARITY_DESC"]:
                return _make_mock_http_response(
                    200,
                    {
                        "data": {
                            "Page": {
                                "pageInfo": {
                                    "total": 2,
                                    "perPage": 25,
                                    "currentPage": 1,
                                    "lastPage": 1,
                                    "hasNextPage": False,
                                },
                                "media": [
                                    _raw_anilist_media(
                                        501,
                                        title_en="Seed Sci-Fi Mystery",
                                        genres=["Sci-Fi", "Mystery"],
                                        average_score=90,
                                        popularity=250000,
                                    ),
                                    _raw_anilist_media(
                                        1001,
                                        title_en="Popular Drama",
                                        genres=["Drama"],
                                        average_score=85,
                                        popularity=200000,
                                    ),
                                ],
                            }
                        }
                    },
                )

            if variables.get("sort") == ["TRENDING_DESC", "POPULARITY_DESC"]:
                return _make_mock_http_response(
                    200,
                    {
                        "data": {
                            "Page": {
                                "pageInfo": {
                                    "total": 1,
                                    "perPage": 25,
                                    "currentPage": 1,
                                    "lastPage": 1,
                                    "hasNextPage": False,
                                },
                                "media": [
                                    _raw_anilist_media(
                                        1002,
                                        title_en="Trending Comedy",
                                        genres=["Comedy"],
                                        average_score=82,
                                        popularity=110000,
                                    )
                                ],
                            }
                        }
                    },
                )

            raise AssertionError(f"Unexpected AniList GraphQL variables: {variables!r}")

        mock_session.post.side_effect = fake_post

        real_anilist = AniListClient(
            timeout_seconds=10,
            cache=TTLCache(default_ttl_seconds=300, max_entries=64),
            session=mock_session,
        )
        service = RecommendationService(
            self.db,
            real_anilist,
            cache=TTLCache(default_ttl_seconds=120, max_entries=64),
        )

        res = service.get_recommendations(user_id=self.user_a["id"], page=1, per_page=10)
        self.assertFalse(res["cached"])
        self.assertEqual(res["mode"], "personalized")
        self.assertTrue(res["isPersonalized"])
        self.assertEqual(res["excludedCount"], 1)
        self.assertEqual(res["profileSummary"]["topGenres"], ["Mystery", "Sci-Fi"])

        # Seed 501 excluded; candidate 2001 formatted from raw AniList payload ranks first.
        returned_ids = [item["id"] for item in res["items"]]
        self.assertNotIn(501, returned_ids)
        self.assertEqual(returned_ids[0], 2001)
        self.assertEqual(res["items"][0]["seasonYear"], 2023)
        self.assertEqual(res["items"][0]["posterUrl"], "https://cdn.example.com/2001.jpg")
        self.assertEqual(res["items"][0]["reasons"], ["Matches Mystery & Sci-Fi", "Rated 9.1 on AniList"])

        # Verify GraphQL variables sent by real AniListClient across batch, popular, trending, and genre search.
        self.assertEqual(len(recorded_requests), 5)
        batch_calls = [r for r in recorded_requests if "idIn" in r["variables"]]
        self.assertEqual(len(batch_calls), 1)
        self.assertEqual(batch_calls[0]["variables"], {"perPage": 1, "idIn": [501]})

        popular_calls = [r for r in recorded_requests if r["variables"].get("sort") == ["POPULARITY_DESC"]]
        self.assertEqual(popular_calls[0]["variables"], {"page": 1, "perPage": 25, "sort": ["POPULARITY_DESC"]})

        trending_calls = [
            r for r in recorded_requests if r["variables"].get("sort") == ["TRENDING_DESC", "POPULARITY_DESC"]
        ]
        self.assertEqual(
            trending_calls[0]["variables"],
            {"page": 1, "perPage": 25, "sort": ["TRENDING_DESC", "POPULARITY_DESC"]},
        )

        search_calls = [r for r in recorded_requests if "genreIn" in r["variables"]]
        self.assertEqual(len(search_calls), 2)
        for search_call in search_calls:
            self.assertEqual(search_call["variables"]["page"], 1)
            self.assertEqual(search_call["variables"]["perPage"], 25)
            self.assertEqual(search_call["variables"]["sort"], ["SCORE_DESC", "POPULARITY_DESC"])
            self.assertNotIn("search", search_call["variables"])
        self.assertEqual(
            sorted(call["variables"]["genreIn"][0] for call in search_calls),
            ["Mystery", "Sci-Fi"],
        )

        # Second call reuses recommendation cache with zero extra HTTP calls.
        cached_res = service.get_recommendations(user_id=self.user_a["id"], page=1, per_page=10)
        self.assertTrue(cached_res["cached"])
        self.assertEqual(mock_session.post.call_count, 5)


if __name__ == "__main__":
    unittest.main()
