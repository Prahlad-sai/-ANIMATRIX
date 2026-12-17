"""Unit and Flask route tests for Phase 5 Step 5.6a personal anime library backend."""

from __future__ import annotations

from contextlib import closing
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.app import create_app  # noqa: E402
from backend.config import Config  # noqa: E402
from backend.database import get_connection, init_db  # noqa: E402
from backend.services import (  # noqa: E402
    AniListError,
    AniListNotFoundError,
    AniListRateLimitError,
    VALID_LIBRARY_STATUSES,
)

ANIME_CATALOG = {
    154587: {
        "anime": {
            "id": 154587,
            "title": "Frieren: Beyond Journey's End",
            "posterUrl": "https://cdn.example.com/frieren.jpg",
            "episodes": 28,
        },
        "cached": False,
    },
    11061: {
        "anime": {
            "id": 11061,
            "title": "Hunter x Hunter (2011)",
            "posterUrl": "https://cdn.example.com/hxh.jpg",
            "episodes": 148,
        },
        "cached": False,
    },
    9253: {
        "anime": {
            "id": 9253,
            "title": "Steins;Gate",
            "posterUrl": "https://cdn.example.com/sg.jpg",
            "episodes": 24,
        },
        "cached": False,
    },
    21: {
        "anime": {
            "id": 21,
            "title": "One Piece",
            "posterUrl": "https://cdn.example.com/onepiece.jpg",
            "episodes": None,
        },
        "cached": False,
    },
}


def _make_library_test_config(
    db_path: Path,
    *,
    write_rate_limit: int = 50,
) -> type[Config]:
    class LibraryTestConfig(Config):
        TESTING = True
        DATABASE_URL = None
        DATABASE_PATH = str(db_path)
        SECRET_KEY = "library-test-secret-key-0123456789abcdef"
        SESSION_COOKIE_SECURE = False
        AUTH_RATE_LIMIT_PER_MINUTE = 50
        LIBRARY_WRITE_RATE_LIMIT_PER_MINUTE = write_rate_limit

    return LibraryTestConfig


def _mock_get_anime_by_id(anime_id: int):
    if anime_id in ANIME_CATALOG:
        return ANIME_CATALOG[anime_id]
    raise AniListNotFoundError(f"Anime {anime_id} not found.")


class LibraryRouteTests(unittest.TestCase):
    """Verify personal anime library routes, validation, security, and DB lifecycle."""

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "library_test.db"
        self.app = create_app(_make_library_test_config(self.db_path))

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def _register_user(
        self,
        *,
        email: str = "frieren@example.com",
        username: str = "frieren_mage",
        display_name: str = "Frieren",
    ):
        client = self.app.test_client()
        csrf_resp = client.get("/api/auth/csrf")
        self.assertEqual(csrf_resp.status_code, 200)
        csrf = csrf_resp.get_json()["data"]["csrfToken"]

        reg = client.post(
            "/api/auth/register",
            headers={"X-CSRF-Token": csrf},
            json={
                "email": email,
                "password": "StrongPassword123!",
                "username": username,
                "displayName": display_name,
            },
        )
        self.assertEqual(reg.status_code, 201)
        data = reg.get_json()["data"]
        return client, data["user"], data["csrfToken"]

    def test_all_library_endpoints_require_authentication(self) -> None:
        anon = self.app.test_client()

        for method, path in (
            ("get", "/api/library"),
            ("get", "/api/library/entry/154587"),
            ("put", "/api/library/154587"),
            ("patch", "/api/library/154587"),
            ("delete", "/api/library/154587"),
        ):
            resp = getattr(anon, method)(path, json={"status": "watching"})
            self.assertEqual(resp.status_code, 401, msg=f"{method.upper()} {path}")
            self.assertEqual(resp.get_json()["error"]["code"], "UNAUTHENTICATED")

    def test_write_endpoints_require_valid_csrf(self) -> None:
        client, _, csrf = self._register_user()

        for method, payload in (
            ("put", {"status": "watching"}),
            ("patch", {"status": "completed"}),
            ("delete", None),
        ):
            missing = getattr(client, method)("/api/library/154587", json=payload)
            self.assertEqual(missing.status_code, 403)
            self.assertEqual(missing.get_json()["error"]["code"], "CSRF_INVALID")

            invalid = getattr(client, method)(
                "/api/library/154587",
                headers={"X-CSRF-Token": "invalid-token"},
                json=payload,
            )
            self.assertEqual(invalid.status_code, 403)
            self.assertEqual(invalid.get_json()["error"]["code"], "CSRF_INVALID")

        self.assertTrue(csrf)

    def test_upsert_creates_deduplicates_and_uses_server_snapshot(self) -> None:
        client, user, csrf = self._register_user()
        anilist_client = self.app.extensions["library_service"].anilist

        with patch.object(anilist_client, "get_anime_by_id", side_effect=_mock_get_anime_by_id):
            create_resp = client.put(
                "/api/library/154587",
                headers={"X-CSRF-Token": csrf},
                json={
                    "status": "watching",
                    "score": 9,
                    "progress": 12,
                    "notes": "Beautiful score and pacing.",
                },
            )
            self.assertEqual(create_resp.status_code, 201)
            envelope = create_resp.get_json()
            self.assertTrue(envelope["ok"])
            body = envelope["data"]
            self.assertTrue(body["created"])
            entry = body["entry"]
            self.assertEqual(entry["userId"], user["id"])
            self.assertEqual(entry["anilistId"], 154587)
            self.assertEqual(entry["anime"]["title"], "Frieren: Beyond Journey's End")
            self.assertEqual(entry["anime"]["posterUrl"], "https://cdn.example.com/frieren.jpg")
            self.assertEqual(entry["anime"]["episodes"], 28)
            self.assertEqual(entry["status"], "watching")
            self.assertEqual(entry["score"], 9)
            self.assertEqual(entry["progress"], 12)
            self.assertEqual(entry["notes"], "Beautiful score and pacing.")

            # Second PUT updates the same unique row in-place rather than inserting a duplicate
            replace_resp = client.put(
                "/api/library/154587",
                headers={"X-CSRF-Token": csrf},
                json={
                    "status": "completed",
                    "score": 10,
                    "progress": 28,
                },
            )
            self.assertEqual(replace_resp.status_code, 200)
            replace_envelope = replace_resp.get_json()
            self.assertTrue(replace_envelope["ok"])
            replace_body = replace_envelope["data"]
            self.assertFalse(replace_body["created"])
            self.assertEqual(replace_body["entry"]["id"], entry["id"])
            self.assertEqual(replace_body["entry"]["status"], "completed")
            self.assertEqual(replace_body["entry"]["score"], 10)
            self.assertEqual(replace_body["entry"]["progress"], 28)
            self.assertIsNone(replace_body["entry"]["notes"])

        with closing(get_connection(self.db_path)) as conn:
            count_row = conn.execute(
                "SELECT COUNT(*) AS c FROM library_entries WHERE user_id = ? AND anilist_id = ?;",
                (user["id"], 154587),
            ).fetchone()
            self.assertEqual(count_row["c"], 1)

    def test_partial_update_preserves_omitted_fields_and_clears_explicit_nulls(self) -> None:
        client, _, csrf = self._register_user()
        anilist_client = self.app.extensions["library_service"].anilist

        with patch.object(anilist_client, "get_anime_by_id", side_effect=_mock_get_anime_by_id):
            created = client.put(
                "/api/library/154587",
                headers={"X-CSRF-Token": csrf},
                json={
                    "status": "watching",
                    "score": 8,
                    "progress": 5,
                    "notes": "Strong start",
                },
            )
            self.assertEqual(created.status_code, 201)

        # Partial update changing only progress should preserve status, score, notes
        patch_progress = client.patch(
            "/api/library/154587",
            headers={"X-CSRF-Token": csrf},
            json={"progress": 10},
        )
        self.assertEqual(patch_progress.status_code, 200)
        patch_envelope = patch_progress.get_json()
        self.assertTrue(patch_envelope["ok"])
        entry = patch_envelope["data"]["entry"]
        self.assertEqual(entry["status"], "watching")
        self.assertEqual(entry["score"], 8)
        self.assertEqual(entry["progress"], 10)
        self.assertEqual(entry["notes"], "Strong start")

        # Partial update clearing score and whitespace notes stores NULL cleanly
        patch_clear = client.patch(
            "/api/library/154587",
            headers={"X-CSRF-Token": csrf},
            json={"score": None, "notes": "   \n  "},
        )
        self.assertEqual(patch_clear.status_code, 200)
        clear_envelope = patch_clear.get_json()
        self.assertTrue(clear_envelope["ok"])
        cleared = clear_envelope["data"]["entry"]
        self.assertEqual(cleared["status"], "watching")
        self.assertEqual(cleared["progress"], 10)
        self.assertIsNone(cleared["score"])
        self.assertIsNone(cleared["notes"])

    def test_validation_and_spoofed_field_rejection(self) -> None:
        client, _, csrf = self._register_user()
        anilist_client = self.app.extensions["library_service"].anilist

        with patch.object(anilist_client, "get_anime_by_id", side_effect=_mock_get_anime_by_id):
            invalid_cases = [
                {"status": "favorite"},
                {"status": "watching", "userId": 999},
                {"status": "watching", "animeTitle": "Spoofed Title"},
                {"status": "watching", "posterUrl": "https://evil.example/x.jpg"},
                {"status": "watching", "score": 0},
                {"status": "watching", "score": 11},
                {"status": "watching", "score": True},
                {"status": "watching", "score": 8.5},
                {"status": "watching", "progress": -1},
                {"status": "watching", "progress": True},
                {"status": "watching", "progress": 29},  # > 28 episodes
                {"status": "watching", "notes": "bad\x00note"},
                {"status": "watching", "notes": "a" * 501},
                {"progress": 3},  # missing status on PUT
            ]
            for payload in invalid_cases:
                resp = client.put(
                    "/api/library/154587",
                    headers={"X-CSRF-Token": csrf},
                    json=payload,
                )
                self.assertEqual(resp.status_code, 400, msg=f"Unexpected status for {payload}")

            # Seed valid entry, then test PATCH validation
            ok_resp = client.put(
                "/api/library/154587",
                headers={"X-CSRF-Token": csrf},
                json={"status": "watching", "progress": 1},
            )
            self.assertEqual(ok_resp.status_code, 201)

        empty_patch = client.patch(
            "/api/library/154587",
            headers={"X-CSRF-Token": csrf},
            json={},
        )
        self.assertEqual(empty_patch.status_code, 400)

        bad_patch = client.patch(
            "/api/library/154587",
            headers={"X-CSRF-Token": csrf},
            json={"progress": 99},
        )
        self.assertEqual(bad_patch.status_code, 400)

    def test_unknown_episode_total_allows_unbounded_non_negative_progress(self) -> None:
        client, _, csrf = self._register_user()
        anilist_client = self.app.extensions["library_service"].anilist

        with patch.object(anilist_client, "get_anime_by_id", side_effect=_mock_get_anime_by_id):
            resp = client.put(
                "/api/library/21",
                headers={"X-CSRF-Token": csrf},
                json={"status": "watching", "progress": 1122},
            )
            self.assertEqual(resp.status_code, 201)
            envelope = resp.get_json()
            self.assertTrue(envelope["ok"])
            entry = envelope["data"]["entry"]
            self.assertIsNone(entry["anime"]["episodes"])
            self.assertEqual(entry["progress"], 1122)

    def test_upstream_anilist_errors_map_cleanly(self) -> None:
        client, _, csrf = self._register_user()
        anilist_client = self.app.extensions["library_service"].anilist

        with patch.object(
            anilist_client,
            "get_anime_by_id",
            side_effect=AniListNotFoundError("Missing anime"),
        ):
            missing = client.put(
                "/api/library/9999999",
                headers={"X-CSRF-Token": csrf},
                json={"status": "plan_to_watch"},
            )
            self.assertEqual(missing.status_code, 404)
            self.assertEqual(missing.get_json()["error"]["code"], "ANIME_NOT_FOUND")

        with patch.object(
            anilist_client,
            "get_anime_by_id",
            side_effect=AniListRateLimitError("Rate limited"),
        ):
            limited = client.put(
                "/api/library/154587",
                headers={"X-CSRF-Token": csrf},
                json={"status": "watching"},
            )
            self.assertEqual(limited.status_code, 503)
            self.assertEqual(limited.get_json()["error"]["code"], "ANILIST_RATE_LIMITED")

        with patch.object(
            anilist_client,
            "get_anime_by_id",
            side_effect=AniListError("Down"),
        ):
            down = client.put(
                "/api/library/154587",
                headers={"X-CSRF-Token": csrf},
                json={"status": "watching"},
            )
            self.assertEqual(down.status_code, 502)
            self.assertEqual(down.get_json()["error"]["code"], "ANILIST_UNAVAILABLE")

    def test_cross_user_isolation_and_delete(self) -> None:
        client_a, _, csrf_a = self._register_user(
            email="frieren@example.com",
            username="frieren_mage",
            display_name="Frieren",
        )
        client_b, _, csrf_b = self._register_user(
            email="fern@example.com",
            username="fern_mage",
            display_name="Fern",
        )
        anilist_client = self.app.extensions["library_service"].anilist

        with patch.object(anilist_client, "get_anime_by_id", side_effect=_mock_get_anime_by_id):
            resp = client_a.put(
                "/api/library/154587",
                headers={"X-CSRF-Token": csrf_a},
                json={"status": "watching", "score": 9, "progress": 6},
            )
            self.assertEqual(resp.status_code, 201)

        # User B cannot see or mutate User A's entry
        list_b = client_b.get("/api/library")
        self.assertEqual(list_b.status_code, 200)
        list_b_env = list_b.get_json()
        self.assertTrue(list_b_env["ok"])
        self.assertEqual(list_b_env["data"]["items"], [])

        get_b = client_b.get("/api/library/entry/154587")
        self.assertEqual(get_b.status_code, 404)
        self.assertEqual(get_b.get_json()["error"]["code"], "LIBRARY_ENTRY_NOT_FOUND")

        patch_b = client_b.patch(
            "/api/library/154587",
            headers={"X-CSRF-Token": csrf_b},
            json={"status": "dropped"},
        )
        self.assertEqual(patch_b.status_code, 404)

        delete_b = client_b.delete(
            "/api/library/154587",
            headers={"X-CSRF-Token": csrf_b},
        )
        self.assertEqual(delete_b.status_code, 404)

        # User A still sees and can delete their own entry
        get_a = client_a.get("/api/library/entry/154587")
        self.assertEqual(get_a.status_code, 200)
        get_a_env = get_a.get_json()
        self.assertTrue(get_a_env["ok"])
        self.assertEqual(get_a_env["data"]["entry"]["status"], "watching")

        delete_a = client_a.delete(
            "/api/library/154587",
            headers={"X-CSRF-Token": csrf_a},
        )
        self.assertEqual(delete_a.status_code, 200)
        self.assertEqual(
            delete_a.get_json(),
            {"ok": True, "data": {"deleted": True, "anilistId": 154587}},
        )

        after_delete = client_a.get("/api/library/entry/154587")
        self.assertEqual(after_delete.status_code, 404)

    def test_list_filtering_sorting_pagination_and_stats(self) -> None:
        client, _, csrf = self._register_user()
        anilist_client = self.app.extensions["library_service"].anilist

        with patch.object(anilist_client, "get_anime_by_id", side_effect=_mock_get_anime_by_id):
            client.put(
                "/api/library/154587",
                headers={"X-CSRF-Token": csrf},
                json={"status": "watching", "score": 9, "progress": 12},
            )
            client.put(
                "/api/library/11061",
                headers={"X-CSRF-Token": csrf},
                json={"status": "completed", "score": 10, "progress": 148},
            )
            client.put(
                "/api/library/9253",
                headers={"X-CSRF-Token": csrf},
                json={"status": "plan_to_watch", "progress": 0},
            )

        all_resp = client.get("/api/library?sort=score")
        self.assertEqual(all_resp.status_code, 200)
        all_envelope = all_resp.get_json()
        self.assertTrue(all_envelope["ok"])
        payload = all_envelope["data"]
        self.assertEqual([item["anilistId"] for item in payload["items"]], [11061, 154587, 9253])
        self.assertEqual(payload["stats"]["totalEntries"], 3)
        self.assertEqual(payload["stats"]["totalEpisodesWatched"], 160)
        self.assertEqual(payload["stats"]["ratedCount"], 2)
        self.assertEqual(payload["stats"]["meanScore"], 9.5)
        self.assertEqual(
            payload["stats"]["byStatus"],
            {status: (1 if status in {"watching", "completed", "plan_to_watch"} else 0) for status in VALID_LIBRARY_STATUSES},
        )

        # Filtering keeps stats scoped to full library while items + pagination reflect filter
        filtered = client.get("/api/library?status=watching")
        self.assertEqual(filtered.status_code, 200)
        f_envelope = filtered.get_json()
        self.assertTrue(f_envelope["ok"])
        f_body = f_envelope["data"]
        self.assertEqual([item["anilistId"] for item in f_body["items"]], [154587])
        self.assertEqual(f_body["pagination"]["total"], 1)
        self.assertEqual(f_body["stats"]["totalEntries"], 3)

        paged = client.get("/api/library?sort=title&page=2&limit=2")
        self.assertEqual(paged.status_code, 200)
        p_envelope = paged.get_json()
        self.assertTrue(p_envelope["ok"])
        p_body = p_envelope["data"]
        self.assertEqual([item["anilistId"] for item in p_body["items"]], [9253])
        self.assertEqual(p_body["pagination"]["totalPages"], 2)
        self.assertFalse(p_body["pagination"]["hasNextPage"])
        self.assertTrue(p_body["pagination"]["hasPreviousPage"])

        bad_filter = client.get("/api/library?status=invalid_status")
        self.assertEqual(bad_filter.status_code, 400)

    def test_schema_reinit_preserves_data_and_user_delete_cascades(self) -> None:
        client, user, csrf = self._register_user()
        anilist_client = self.app.extensions["library_service"].anilist

        with patch.object(anilist_client, "get_anime_by_id", side_effect=_mock_get_anime_by_id):
            resp = client.put(
                "/api/library/9253",
                headers={"X-CSRF-Token": csrf},
                json={"status": "completed", "score": 10, "progress": 24},
            )
            self.assertEqual(resp.status_code, 201)

        # Re-running schema initialization must preserve existing data
        init_db(self.db_path)
        after_init = client.get("/api/library/entry/9253")
        self.assertEqual(after_init.status_code, 200)
        self.assertTrue(after_init.get_json()["ok"])

        with closing(get_connection(self.db_path)) as conn:
            with conn:
                conn.execute("DELETE FROM users WHERE id = ?;", (user["id"],))
            remaining = conn.execute(
                "SELECT COUNT(*) AS c FROM library_entries WHERE user_id = ?;",
                (user["id"],),
            ).fetchone()
            self.assertEqual(remaining["c"], 0)

    def test_write_rate_limiting_enforced(self) -> None:
        limited_app = create_app(_make_library_test_config(self.db_path, write_rate_limit=2))
        client = limited_app.test_client()
        csrf = client.get("/api/auth/csrf").get_json()["data"]["csrfToken"]
        reg = client.post(
            "/api/auth/register",
            headers={"X-CSRF-Token": csrf},
            json={
                "email": "stark@example.com",
                "password": "StrongPassword123!",
                "username": "stark_warrior",
                "displayName": "Stark",
            },
        )
        self.assertEqual(reg.status_code, 201)
        csrf = reg.get_json()["data"]["csrfToken"]
        anilist_client = limited_app.extensions["library_service"].anilist

        with patch.object(anilist_client, "get_anime_by_id", side_effect=_mock_get_anime_by_id):
            r1 = client.put(
                "/api/library/154587",
                headers={"X-CSRF-Token": csrf},
                json={"status": "watching"},
            )
            r2 = client.patch(
                "/api/library/154587",
                headers={"X-CSRF-Token": csrf},
                json={"progress": 2},
            )
            r3 = client.patch(
                "/api/library/154587",
                headers={"X-CSRF-Token": csrf},
                json={"progress": 3},
            )
            self.assertEqual(r1.status_code, 201)
            self.assertEqual(r2.status_code, 200)
            self.assertEqual(r3.status_code, 429)

    def test_stale_session_user_deleted_returns_401_and_clears_session(self) -> None:
        # Read route with stale session
        client_get, user_get, _ = self._register_user(
            email="himmel@example.com",
            username="himmel_hero",
            display_name="Himmel",
        )
        with closing(get_connection(self.db_path)) as conn:
            with conn:
                conn.execute("DELETE FROM users WHERE id = ?;", (user_get["id"],))

        get_resp = client_get.get("/api/library")
        self.assertEqual(get_resp.status_code, 401)
        self.assertEqual(get_resp.get_json()["error"]["code"], "UNAUTHENTICATED")
        with client_get.session_transaction() as sess:
            self.assertNotIn("user_id", sess)
            self.assertNotIn("_csrf_token", sess)

        # Write route with stale session (fresh deleted user so session still holds user_id + CSRF)
        client_put, user_put, csrf_put = self._register_user(
            email="eisen@example.com",
            username="eisen_dwarf",
            display_name="Eisen",
        )
        with closing(get_connection(self.db_path)) as conn:
            with conn:
                conn.execute("DELETE FROM users WHERE id = ?;", (user_put["id"],))

        put_resp = client_put.put(
            "/api/library/154587",
            headers={"X-CSRF-Token": csrf_put},
            json={"status": "watching"},
        )
        self.assertEqual(put_resp.status_code, 401)
        self.assertEqual(put_resp.get_json()["error"]["code"], "UNAUTHENTICATED")
        with client_put.session_transaction() as sess:
            self.assertNotIn("user_id", sess)
            self.assertNotIn("_csrf_token", sess)

    def test_unicode_digits_and_invalid_query_and_json_return_400_never_500(self) -> None:
        client, user, csrf = self._register_user()
        service = self.app.extensions["library_service"]

        for query in (
            "/api/library?page=%C2%B2",
            "/api/library?limit=%C2%B2",
            "/api/library?page=0",
            "/api/library?limit=0",
            "/api/library?limit=51",
            "/api/library?page=abc",
            "/api/library?page=-1",
            "/api/library?sort=invalid",
        ):
            resp = client.get(query)
            self.assertEqual(resp.status_code, 400, msg=query)
            self.assertEqual(resp.get_json()["error"]["code"], "VALIDATION_ERROR")

        malformed = client.put(
            "/api/library/154587",
            headers={"X-CSRF-Token": csrf},
            data="{invalid json",
            content_type="application/json",
        )
        self.assertEqual(malformed.status_code, 400)
        self.assertEqual(malformed.get_json()["error"]["code"], "INVALID_JSON")

        with self.assertRaises(Exception) as ctx:
            service.get_entry(user["id"], "\u00b2")
        self.assertEqual(getattr(ctx.exception, "status_code", None), 400)

        with self.assertRaises(Exception) as ctx2:
            service.upsert_entry(user["id"], "\u00b2", {"status": "watching"})
        self.assertEqual(getattr(ctx2.exception, "status_code", None), 400)

    def test_put_validation_fails_before_anilist_lookup(self) -> None:
        client, _, csrf = self._register_user()
        anilist_client = self.app.extensions["library_service"].anilist

        with patch.object(anilist_client, "get_anime_by_id", side_effect=_mock_get_anime_by_id) as mock_lookup:
            for invalid_payload in (
                {"status": "favorite"},
                {"status": "watching", "score": 99},
                {"status": "watching", "progress": -1},
                {"status": "watching", "notes": "a" * 501},
                {"status": "watching", "userId": 999},
                {"progress": 2},
            ):
                resp = client.put(
                    "/api/library/154587",
                    headers={"X-CSRF-Token": csrf},
                    json=invalid_payload,
                )
                self.assertEqual(resp.status_code, 400, msg=f"Payload: {invalid_payload}")

            mock_lookup.assert_not_called()


if __name__ == "__main__":
    unittest.main()
