import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
from weakref import WeakValueDictionary

import discord

import config
import database as db
from cogs.community_tools import CommunityTools, GiveawayView, add_saved_giveaway_fields


class EntryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        setting = patch.object(config, "DATABASE_PATH", str(Path(tmp.name) / "bot.db"))
        setting.start()
        self.addCleanup(setting.stop)
        await db.init_db()
        await db.create_giveaway(dict(message_id=7, guild_id=1, channel_id=2, prize="Lot", winner_count=1,
                                      ends_at="2099-01-01", min_account_age_seconds=0, min_membership_seconds=0,
                                      host_id=10, required_role_id=42, bypass_role_id=55, conditions_text="Texte libre"))
        self.giveaway = await db.get_giveaway(7)
        self.cog = CommunityTools.__new__(CommunityTools)
        self.cog.claim_locks = WeakValueDictionary()
        self.cog.bot = MagicMock()
        self.message = MagicMock(id=7, edit=AsyncMock())
        self.cog.bot.get_channel.return_value.get_partial_message.return_value = self.message

    def interaction(self, uid, roles):
        user = MagicMock(id=uid, roles=[discord.Object(id=r) for r in roles],
                         created_at=discord.utils.utcnow(), joined_at=None)
        interaction = MagicMock(message=self.message, user=user, edit_original_response=AsyncMock())
        interaction.response = AsyncMock()
        interaction.client.get_cog.return_value = self.cog
        return interaction

    async def test_button_and_role_condition(self):
        view = GiveawayView()
        self.assertEqual(view.enter.label, "Participer · 0")
        self.assertTrue(view.is_persistent())
        denied = self.interaction(10, [])
        await view.enter.callback(denied)
        denied.response.send_message.assert_awaited_once()
        self.message.edit.assert_not_awaited()
        allowed = self.interaction(11, [42])
        await view.enter.callback(allowed)
        await view.enter.callback(allowed)
        allowed.response.defer.assert_awaited_with(ephemeral=True, thinking=True)
        self.assertEqual(self.message.edit.await_args.kwargs["view"].enter.label, "Participer · 1")
        self.assertEqual(self.message.edit.await_count, 1)
        bypass = self.interaction(12, [55])
        await view.enter.callback(bypass)
        self.assertEqual(self.message.edit.await_args.kwargs["view"].enter.label, "Participer · 2")
        self.assertEqual(sorted(await db.get_giveaway_entries(7)), [11, 12])
        allowed.user.roles = []
        guild = MagicMock(chunked=True)
        guild.get_member.side_effect = {11: allowed.user, 12: bypass.user}.get
        self.assertEqual(await self.cog.eligible(guild, self.giveaway), [12])
        embed = discord.Embed()
        add_saved_giveaway_fields(embed, self.giveaway)
        self.assertIn("<@&42>", embed.fields[0].value)
        self.assertIn("Texte libre", embed.fields[0].value)

    async def test_updates_during_edit_survive_restart_and_close(self):
        await db.enter_giveaway(7, 11)
        async def late_entry(**kwargs):
            await db.enter_giveaway(7, 12)
        self.message.edit.side_effect = late_entry
        await self.cog.refresh_entry_count(self.giveaway, self.message)
        await db.init_db()
        self.assertEqual(await db.pending_entry_count(7), 2)
        self.message.edit.side_effect = None
        await self.cog.refresh_entry_count(self.giveaway)
        self.assertEqual(self.message.edit.await_args.kwargs["view"].enter.label, "Participer · 2")
        self.assertIsNone(await db.pending_entry_count(7))
        self.assertEqual(sum(await asyncio.gather(*(db.enter_giveaway(7, 13) for _ in range(2)))), 1)
        await db.end_giveaway(7)
        self.message.edit.reset_mock()
        await self.cog.refresh_entry_count(self.giveaway)
        self.message.edit.assert_not_awaited()
