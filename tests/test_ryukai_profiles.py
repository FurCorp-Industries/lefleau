from contextlib import closing
import os
import sqlite3
import tempfile
import unittest

import config
import database as db


class RyukaiDatabaseTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        handle, self.path = tempfile.mkstemp(suffix=".db")
        os.close(handle)
        self.previous_path = config.DATABASE_PATH
        config.DATABASE_PATH = self.path
        await db.init_db()

    async def asyncTearDown(self):
        config.DATABASE_PATH = self.previous_path
        os.unlink(self.path)

    async def test_profile_defaults_and_configuration_are_persisted(self):
        profile = await db.get_ryukai_profile(10, 20)
        self.assertEqual(profile["team"], "—")
        self.assertEqual(profile["war_wins"], 0)

        await db.set_ryukai_profile(10, 20, "S", "Fighter", "PC / Console", "EU")
        profile = await db.get_ryukai_profile(10, 20)
        self.assertEqual(profile["team"], "S")
        self.assertEqual(profile["rank_name"], "Fighter")
        self.assertEqual(profile["region"], "EU")

    async def test_war_result_updates_every_participant_and_keeps_categories_separate(self):
        result_id = await db.record_ryukai_result(20, "war", [10, 11], [12], 99, "2-1")
        self.assertGreater(result_id, 0)
        await db.record_ryukai_result(20, "pub_war", [12], [10], 99)
        await db.record_ryukai_result(20, "duel", [10], [12], 99)

        first = await db.get_ryukai_profile(10, 20)
        teammate = await db.get_ryukai_profile(11, 20)
        opponent = await db.get_ryukai_profile(12, 20)
        self.assertEqual((first["war_wins"], first["war_losses"]), (1, 0))
        self.assertEqual((teammate["war_wins"], teammate["war_losses"]), (1, 0))
        self.assertEqual((first["pub_war_wins"], first["pub_war_losses"]), (0, 1))
        self.assertEqual((first["duel_wins"], first["duel_losses"]), (1, 0))
        self.assertEqual((opponent["war_wins"], opponent["war_losses"]), (0, 1))
        self.assertEqual((opponent["pub_war_wins"], opponent["pub_war_losses"]), (1, 0))
        self.assertEqual((opponent["duel_wins"], opponent["duel_losses"]), (0, 1))

    async def test_result_rejects_a_member_on_both_sides(self):
        with self.assertRaises(ValueError):
            await db.record_ryukai_result(20, "war", [10], [10], 99)

    async def test_access_roles_are_unique_and_can_be_removed(self):
        self.assertTrue(await db.add_ryukai_access_role(20, 500, 99))
        self.assertFalse(await db.add_ryukai_access_role(20, 500, 99))
        self.assertTrue(await db.add_ryukai_access_role(20, 501, 99))
        self.assertEqual(await db.list_ryukai_access_roles(20), [500, 501])
        self.assertTrue(await db.remove_ryukai_access_role(20, 500))
        self.assertFalse(await db.remove_ryukai_access_role(20, 500))
        self.assertEqual(await db.list_ryukai_access_roles(20), [501])

    async def test_imported_xp_is_scoped_to_the_guild_and_visible_on_profile(self):
        await db.import_ryukai_xp(20, [(10, 4_200, 8)])
        profile = await db.get_ryukai_profile(10, 20)
        other_guild = await db.get_ryukai_profile(10, 21)
        self.assertEqual((profile["xp"], profile["level"]), (4_200, 8))
        self.assertEqual((other_guild["xp"], other_guild["level"]), (0, 0))

    async def test_message_xp_respects_cooldown_and_reports_level_up(self):
        gained = await db.grant_message_xp(20, 10, 100, 60)
        self.assertTrue(gained["leveled_up"])
        self.assertEqual((gained["xp"], gained["level"]), (100, 1))
        self.assertIsNone(await db.grant_message_xp(20, 10, 10, 60))


    async def test_boosted_message_awards(self):
        await db.set_level_role_boost(20, 1, 25)
        await db.set_level_role_boost(20, 2, 50)
        first = await db.grant_message_xp(20, 10, 3, 0, [1, 2])
        self.assertEqual(first["xp"], 4)
        self.assertIsNone(await db.grant_message_xp(20, 10, 3, 60, [1, 2]))
        second = await db.grant_message_xp(20, 10, 3, 0, [1, 2])
        self.assertEqual(second["xp"], 9)
        await db.set_level_role_boost(20, 2, 0)
        third = await db.grant_message_xp(20, 10, 4, 0, [1, 2])
        self.assertEqual(third["xp"], 14)
        other = await db.grant_message_xp(21, 10, 4, 0, [1, 2])
        self.assertEqual(other["xp"], 4)

    async def test_imported_level_progresses_at_its_own_cost(self):
        await db.import_ryukai_xp(20, [(10, 303_300, 8)])
        result = await db.grant_message_xp(20, 10, 1, 0)
        self.assertEqual((result["level"], result["xp"], result["leveled_up"]), (8, 303_301, False))
        from utils.level_curve import THRESHOLDS
        result = await db.grant_message_xp(20, 10, THRESHOLDS[9] - THRESHOLDS[8] - 1, 0)
        self.assertEqual((result["level"], result["leveled_up"]), (9, True))

    async def test_migration_of_legacy_totals_and_imported_levels(self):
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("DROP TABLE ryukai_xp")
            conn.execute(db.CREATE_RYUKAI_XP_TABLE)
            conn.execute("ALTER TABLE ryukai_xp ADD COLUMN last_xp_at TEXT")
            conn.executemany("INSERT INTO ryukai_xp VALUES (20, ?, 303300, ?, 'old', ?)",
                             [(1, 3033, 'old'), (2, 0, None), (3, 48, None)])
        await db.init_db()
        await db.init_db()
        rows = await db.get_leveling_leaderboard(20)
        self.assertEqual([(r["user_id"], r["xp"], r["level"]) for r in rows],
                         [(1, 303300, 52), (2, 303300, 52), (3, 303300, 48)])

    async def test_xp_removal_respects_import_and_guild(self):
        await db.import_ryukai_xp(20, [(10, 303_300, 8)])
        await db.grant_message_xp(20, 10, 10, 60)
        self.assertEqual(await db.remove_level_xp(20, 10, 10), (10, 303_300, 8))
        self.assertEqual(await db.remove_level_xp(20, 10, 1), (1, 303_299, 7))
        self.assertEqual(await db.remove_level_xp(21, 10, 50), (0, 0, 0))
        self.assertIsNone(await db.grant_message_xp(20, 10, 1, 60))
        self.assertEqual(await db.remove_level_xp(20, 10, 400_000), (303_299, 0, 0))
        with self.assertRaises(ValueError):
            await db.remove_level_xp(20, 10, -5)

    async def test_manual_xp_exact_award_without_message_cooldown(self):
        result = await db.add_level_xp(20, 10, 212)
        self.assertEqual((result["added"], result["level"]), (212, 2))
        await db.set_level_role_boost(20, 1, 100)
        self.assertIsNotNone(await db.grant_message_xp(20, 10, 10, 60, [1]))
        self.assertEqual((await db.add_level_xp(20, 10, 5))["xp"], 237)
        self.assertIsNone(await db.grant_message_xp(20, 10, 10, 60, [1]))
