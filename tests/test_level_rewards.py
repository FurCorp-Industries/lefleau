import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import config
import database as db
from cogs.levels import Levels


class LevelRewardTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        setting = patch.object(config, "DATABASE_PATH", str(Path(tmp.name) / "levels.db"))
        setting.start()
        self.addCleanup(setting.stop)
        await db.init_db()
        self.cog = Levels(MagicMock())
        self.guild = MagicMock(id=42, owner_id=101)
        self.guild.me.top_role = 100
        self.guild.me.guild_permissions.manage_roles = True
        self.member = MagicMock(bot=False, roles=[], guild=self.guild, id=1)
        self.roles = {}
        self.guild.get_role.side_effect = self.roles.get
        for rid in (10, 20, 30):
            role = MagicMock(id=rid, managed=False)
            role.is_default.return_value = False
            role.__ge__.side_effect = lambda other, pos=rid: pos >= other
            self.roles[rid] = role
        self.member.add_roles = AsyncMock(side_effect=lambda role, **kw: self.member.roles.append(role))

    async def test_import_claim_retry_and_isolation(self):
        for role, level in [(10, 1), (20, 3), (30, 4)]:
            await db.set_level_reward(42, role, level)
        await db.set_level_reward(22, 99, 1)
        self.assertEqual(await self.cog.grant_rewards(self.member), (0, 0))
        await db.import_ryukai_xp(42, [(1, 9800, 3)])
        self.roles[20].managed = True
        self.assertEqual(await self.cog.grant_rewards(self.member), (1, 1))
        self.roles[20].managed = False
        self.assertEqual(await self.cog.grant_rewards(self.member), (1, 0))
        self.assertEqual(await self.cog.grant_rewards(self.member), (0, 0))
        self.assertEqual(self.member.roles, [self.roles[10], self.roles[20]])

    async def test_update_remove_and_restart(self):
        await db.set_level_reward(42, 10, 3)
        await db.set_level_reward(42, 10, 7)
        await db.set_level_reward(42, 20, 7)
        await db.init_db()
        self.assertEqual(await db.get_level_rewards(42), [(7, 10), (7, 20)])
        await db.set_level_reward(42, 10, 0)
        self.assertEqual(await db.get_level_rewards(42), [(7, 20)])

    async def test_automatic_awards_with_announcements_disabled(self):
        await db.set_level_reward(42, 10, 1)
        await db.set_leveling_settings(42, enabled=True, announce_enabled=False, xp_per_message=100)
        await self.cog.on_message(MagicMock(author=self.member, guild=self.guild))
        self.assertEqual(self.member.roles, [self.roles[10]])
        await db.set_level_reward(42, 20, 2)
        await db.set_level_reward(42, 30, 3)
        interaction = MagicMock(guild=self.guild, guild_id=42, response=AsyncMock(), edit_original_response=AsyncMock())
        await self.cog.ajouter_xp.callback(self.cog, interaction, self.member, 300)
        self.assertEqual(self.member.roles, list(self.roles.values()))
        self.guild.get_channel.assert_not_called()

    async def test_cannot_configure_role_above_moderator(self):
        self.member.top_role = 15
        interaction = MagicMock(guild=self.guild, guild_id=42, user=self.member, response=AsyncMock())
        await self.cog.role_palier.callback(self.cog, interaction, self.roles[20], 3)
        self.assertEqual(await db.get_level_rewards(42), [])
        await self.cog.role_palier.callback(self.cog, interaction, self.roles[10], 2)
        self.assertEqual(await db.get_level_rewards(42), [(2, 10)])
