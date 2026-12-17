"""Unit tests for CommunityService, SQLite community schema, and mocked AniList integration."""

from __future__ import annotations

import ast
from contextlib import closing
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.database import DatabaseManager, get_connection  # noqa: E402
from backend.services import (  # noqa: E402
    AniListNotFoundError,
    AniListUpstreamError,
    AuthService,
    CommunityConflictError,
    CommunityForbiddenError,
    CommunityNotFoundError,
    CommunityService,
    CommunityUpstreamError,
    CommunityValidationError,
)


def make_mock_anilist() -> MagicMock:
    client = MagicMock()

    def _get_by_id(anime_id: int):
        catalog = {
            154587: {
                "anime": {
                    "id": 154587,
                    "title": "Frieren: Beyond Journey's End",
                    "posterUrl": "https://s4.anilist.co/file/anilistcdn/media/anime/cover/large/bx154587.jpg",
                },
                "cached": False,
            },
            21: {
                "anime": {
                    "id": 21,
                    "title": "ONE PIECE",
                    "posterUrl": "https://s4.anilist.co/file/anilistcdn/media/anime/cover/large/bx21.jpg",
                },
                "cached": False,
            },
        }
        if anime_id in catalog:
            return catalog[anime_id]
        raise AniListNotFoundError(f"Anime with id {anime_id} was not found.")

    client.get_anime_by_id.side_effect = _get_by_id
    return client


class CommunityServiceTests(unittest.TestCase):
    """Verify CommunityService logic, constraints, transactions, and AniList snapshots."""

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "community_service_test.db"
        self.db_manager = DatabaseManager(self.db_path)
        self.auth_service = AuthService(self.db_manager)
        self.anilist = make_mock_anilist()
        self.community = CommunityService(self.db_manager, self.anilist)

        self.user_a = self.auth_service.register_user(
            email="frieren@example.com",
            password="Password123!",
            username="frieren_mage",
            display_name="Frieren",
        )
        self.user_b = self.auth_service.register_user(
            email="fern@example.com",
            password="Password123!",
            username="fern_apprentice",
            display_name="Fern",
        )

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def test_post_crud_anilist_snapshot_and_ownership(self):
        # General post (no AniList ID)
        general_post = self.community.create_post(
            self.user_a["id"],
            title="Welcome to ANIMATRIX Community",
            body="Let us discuss our favorite moments.",
            category="general",
            anilist_id=None,
            spoiler=False,
        )
        self.assertIsNone(general_post["anilistId"])
        self.assertIsNone(general_post["anime"])
        self.assertIs(general_post["spoiler"], False)
        self.assertEqual(general_post["author"]["username"], "frieren_mage")

        # Anime-linked post stores AniList snapshot and does not re-fetch on reads
        anime_post = self.community.create_post(
            self.user_a["id"],
            title="Episode 28 Reflection",
            body="What a serene finale.",
            category="discussion",
            anilist_id=154587,
            spoiler=True,
        )
        self.assertEqual(self.anilist.get_anime_by_id.call_count, 1)
        self.assertEqual(anime_post["anilistId"], 154587)
        self.assertEqual(anime_post["anime"]["title"], "Frieren: Beyond Journey's End")
        self.assertTrue(anime_post["anime"]["posterUrl"].startswith("https://"))
        self.assertIs(anime_post["spoiler"], True)

        # Listing and getting posts must not invoke AniList again
        listed = self.community.list_posts(anilist_id=154587)
        self.assertEqual(len(listed["items"]), 1)
        self.assertEqual(listed["items"][0]["id"], anime_post["id"])
        fetched = self.community.get_post(anime_post["id"])
        self.assertEqual(fetched["anime"]["title"], "Frieren: Beyond Journey's End")
        self.assertEqual(self.anilist.get_anime_by_id.call_count, 1)

        # Other user cannot edit or delete
        with self.assertRaises(CommunityForbiddenError):
            self.community.update_post(anime_post["id"], self.user_b["id"], updates={"title": "Hijacked"})
        with self.assertRaises(CommunityForbiddenError):
            self.community.delete_post(anime_post["id"], self.user_b["id"])

        # Owner edit succeeds
        updated = self.community.update_post(
            anime_post["id"],
            self.user_a["id"],
            updates={"title": "Episode 28 Deep Dive", "spoiler": False},
        )
        self.assertEqual(updated["title"], "Episode 28 Deep Dive")
        self.assertIs(updated["spoiler"], False)

        # Add comment & reaction, then delete post and verify cascade cleanup
        self.community.create_comment(
            self.user_b["id"],
            target_type="post",
            target_id=anime_post["id"],
            body="Great analysis!",
        )
        self.community.toggle_reaction(
            self.user_b["id"],
            target_type="post",
            target_id=anime_post["id"],
            reaction_type="sakura",
        )
        self.community.delete_post(anime_post["id"], self.user_a["id"])

        with self.assertRaises(CommunityNotFoundError):
            self.community.get_post(anime_post["id"])

        with closing(get_connection(self.db_path)) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM comments;").fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM reactions;").fetchone()[0], 0)

    def test_anilist_invalid_and_upstream_errors_rejected(self):
        with self.assertRaises(CommunityNotFoundError):
            self.community.create_post(
                self.user_a["id"],
                title="Unknown Anime",
                body="Does not exist.",
                anilist_id=99999999,
            )

        with self.assertRaises(CommunityValidationError):
            self.community.create_post(
                self.user_a["id"],
                title="Negative ID",
                body="Invalid.",
                anilist_id=-5,
            )

        self.anilist.get_anime_by_id.side_effect = AniListUpstreamError("AniList unreachable")
        with self.assertRaises(CommunityUpstreamError):
            self.community.create_review(
                self.user_a["id"],
                anilist_id=154587,
                rating=9,
                title="Blocked",
                body="Upstream failed.",
            )

    def test_reviews_rating_uniqueness_and_crud(self):
        for bad_rating in (0, 11, True, "10", 8.5):
            with self.assertRaises(CommunityValidationError):
                self.community.create_review(
                    self.user_a["id"],
                    anilist_id=154587,
                    rating=bad_rating,
                    title="Invalid rating",
                    body="Should fail.",
                )

        review = self.community.create_review(
            self.user_a["id"],
            anilist_id=154587,
            rating=10,
            title="Masterpiece of Fantasy Storytelling",
            body="Quiet emotional resonance throughout.",
            spoiler=False,
        )
        self.assertEqual(review["rating"], 10)
        self.assertEqual(review["anime"]["title"], "Frieren: Beyond Journey's End")

        # Duplicate review by same user on same anime rejected
        with self.assertRaises(CommunityConflictError):
            self.community.create_review(
                self.user_a["id"],
                anilist_id=154587,
                rating=9,
                title="Second Review",
                body="Not allowed.",
            )

        # Different user can review the same anime
        review_b = self.community.create_review(
            self.user_b["id"],
            anilist_id=154587,
            rating=9,
            title="Wonderful Pacing",
            body="Loved every arc.",
        )
        self.assertEqual(review_b["author"]["username"], "fern_apprentice")

        with self.assertRaises(CommunityForbiddenError):
            self.community.update_review(review["id"], self.user_b["id"], updates={"rating": 5})

        edited = self.community.update_review(
            review["id"],
            self.user_a["id"],
            updates={"rating": 9, "body": "Still incredible on rewatch.", "spoiler": True},
        )
        self.assertEqual(edited["rating"], 9)
        self.assertIs(edited["spoiler"], True)

        self.community.delete_review(review["id"], self.user_a["id"])
        listed = self.community.list_reviews(anilist_id=154587)
        self.assertEqual(len(listed["items"]), 1)

    def test_comments_one_level_reply_and_target_validation(self):
        post = self.community.create_post(
            self.user_a["id"],
            title="Post One",
            body="Body One",
            category="discussion",
        )
        other_post = self.community.create_post(
            self.user_a["id"],
            title="Post Two",
            body="Body Two",
            category="discussion",
        )

        top = self.community.create_comment(
            self.user_a["id"],
            target_type="post",
            target_id=post["id"],
            body="Top-level comment",
        )
        reply = self.community.create_comment(
            self.user_b["id"],
            target_type="post",
            target_id=post["id"],
            body="First-level reply",
            parent_id=top["id"],
        )
        self.assertEqual(reply["parentId"], top["id"])

        # Reply to a reply must fail
        with self.assertRaises(CommunityValidationError) as depth_ctx:
            self.community.create_comment(
                self.user_a["id"],
                target_type="post",
                target_id=post["id"],
                body="Second-level reply",
                parent_id=reply["id"],
            )
        self.assertEqual(depth_ctx.exception.code, "MAX_REPLY_DEPTH_EXCEEDED")

        # Reply on a different target than parent must fail
        with self.assertRaises(CommunityValidationError) as mismatch_ctx:
            self.community.create_comment(
                self.user_b["id"],
                target_type="post",
                target_id=other_post["id"],
                body="Wrong target reply",
                parent_id=top["id"],
            )
        self.assertEqual(mismatch_ctx.exception.code, "COMMENT_TARGET_MISMATCH")

        # Ownership & edit/delete
        with self.assertRaises(CommunityForbiddenError):
            self.community.update_comment(top["id"], self.user_b["id"], body="Not mine")
        with self.assertRaises(CommunityForbiddenError):
            self.community.delete_comment(top["id"], self.user_b["id"])

        updated = self.community.update_comment(top["id"], self.user_a["id"], body="Edited top comment")
        self.assertEqual(updated["body"], "Edited top comment")

        comments_tree = self.community.list_comments("post", post["id"])
        self.assertEqual(comments_tree["totalComments"], 2)
        self.assertEqual(len(comments_tree["items"]), 1)
        self.assertEqual(comments_tree["items"][0]["replies"][0]["id"], reply["id"])

        # Deleting parent cascades child reply
        self.community.delete_comment(top["id"], self.user_a["id"])
        after_delete = self.community.list_comments("post", post["id"])
        self.assertEqual(after_delete["totalComments"], 0)

    def test_reactions_toggle_uniqueness_and_validation(self):
        post = self.community.create_post(
            self.user_a["id"],
            title="Reaction Test",
            body="React to this!",
        )

        # Toggle on
        res1 = self.community.toggle_reaction(
            self.user_b["id"],
            target_type="post",
            target_id=post["id"],
            reaction_type="like",
        )
        self.assertTrue(res1["active"])
        self.assertEqual(res1["reactionCounts"], {"like": 1, "helpful": 0, "sakura": 0, "total": 1})
        self.assertEqual(res1["viewerReactions"], ["like"])

        # Second distinct reaction type by same user works
        res2 = self.community.toggle_reaction(
            self.user_b["id"],
            target_type="post",
            target_id=post["id"],
            reaction_type="sakura",
        )
        self.assertTrue(res2["active"])
        self.assertEqual(res2["reactionCounts"]["total"], 2)
        self.assertEqual(set(res2["viewerReactions"]), {"like", "sakura"})

        # Toggle 'like' off
        res3 = self.community.toggle_reaction(
            self.user_b["id"],
            target_type="post",
            target_id=post["id"],
            reaction_type="like",
        )
        self.assertFalse(res3["active"])
        self.assertEqual(res3["reactionCounts"], {"like": 0, "helpful": 0, "sakura": 1, "total": 1})
        self.assertEqual(res3["viewerReactions"], ["sakura"])

        # Direct DB duplicate reaction blocked by UNIQUE constraint
        with closing(get_connection(self.db_path)) as conn:
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    """
                    INSERT INTO reactions (user_id, target_type, target_id, reaction_type)
                    VALUES (?, 'post', ?, 'sakura');
                    """,
                    (self.user_b["id"], post["id"]),
                )

        # Invalid reaction type & nonexistent targets fail
        with self.assertRaises(CommunityValidationError):
            self.community.toggle_reaction(
                self.user_a["id"],
                target_type="post",
                target_id=post["id"],
                reaction_type="heart",
            )
        with self.assertRaises(CommunityNotFoundError):
            self.community.toggle_reaction(
                self.user_a["id"],
                target_type="post",
                target_id=999999,
                reaction_type="like",
            )

    def test_sql_queries_in_community_service_are_parameterized(self):
        # Verify static safety: no execute() calls use string formatting with user input
        source_path = PROJECT_ROOT / "backend" / "services" / "community_service.py"
        tree = ast.parse(source_path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                if node.func.attr == "execute":
                    sql_arg = node.args[0]
                    if isinstance(sql_arg, ast.JoinedStr):
                        # Any f-string SQL must only interpolate safe static clause builders
                        # (where_sql, order_sql, set_clauses, placeholders), never external inputs.
                        interpolated_names = {
                            value.value.id if isinstance(value.value, ast.Name) else ""
                            for value in sql_arg.values
                            if isinstance(value, ast.FormattedValue)
                        }
                        # Ensure a second parameters argument is supplied when interpolating clauses.
                        self.assertGreaterEqual(len(node.args), 2, msg=f"Missing params for SQL: {ast.dump(sql_arg)}")
                        for name in interpolated_names:
                            self.assertIn(name, {"where_sql", "order_sql", "placeholders", ""})

        # Runtime check: SQL injection payload is treated strictly as literal text.
        malicious_title = "Great!'; DROP TABLE posts; --"
        created = self.community.create_post(
            self.user_a["id"],
            title=malicious_title,
            body="<script>alert(1)</script>",
            category="discussion",
        )
        self.assertEqual(created["title"], malicious_title)
        self.assertEqual(created["body"], "<script>alert(1)</script>")
        all_posts = self.community.list_posts()
        self.assertEqual(all_posts["pagination"]["total"], 1)


if __name__ == "__main__":
    unittest.main()
