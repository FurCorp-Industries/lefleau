import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from cogs.community_tools import CommunityTools
from cogs.moderation import Moderation
from utils import sanctions


class SanctionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.bot = MagicMock()
        self.cog = Moderation(self.bot)
        self.guild = MagicMock(id=42, icon=None, owner_id=20)
        self.guild.name = "RYUKAI"
        self.guild.me.top_role = 8
        self.member = MagicMock(id=10, top_role=1, bot=False)
        self.member.send = AsyncMock()
        self.member.ban = AsyncMock()
        self.interaction = MagicMock(guild=self.guild, user=MagicMock(id=20, top_role=4))
        self.interaction.response = AsyncMock()
        self.interaction.edit_original_response = AsyncMock()

    async def test_ban_attempts_dm_before_action_then_logs_even_with_closed_dms(self):
        order = []

        async def closed(**kwargs):
            order.append("MP")
            embed = kwargs["embed"]
            self.assertIn("Bannissement", embed.title)
            self.assertTrue(any(f.value == "spam" for f in embed.fields))
            raise discord.Forbidden(SimpleNamespace(status=403, reason="Forbidden"), "DM")

        async def ban(**kwargs):
            order.append("ban")

        async def record(*args, notice):
            self.assertIn("Refusé", notice)
            order.append("log")

        self.member.send.side_effect = closed
        self.member.ban.side_effect = ban
        with patch("cogs.moderation.record_sanction", side_effect=record):
            await self.cog.ban.callback(self.cog, self.interaction, self.member, "spam")
        self.assertEqual(order, ["MP", "ban", "log"])

    async def test_refused_action_does_not_create_sanction(self):
        self.member.ban.side_effect = discord.Forbidden(SimpleNamespace(status=403, reason="Forbidden"), "ban")
        with patch("cogs.moderation.record_sanction", new_callable=AsyncMock) as record:
            await self.cog.ban.callback(self.cog, self.interaction, self.member, "raison")
            self.member.send.assert_awaited_once()
            record.assert_not_awaited()

    async def test_local_and_central_same_channel_receive_one_log(self):
        channel = MagicMock(send=AsyncMock())
        self.guild.get_channel.return_value = channel
        self.bot.get_guild.return_value = self.guild
        with patch.object(sanctions.db, "add_sanction_record", AsyncMock(return_value=4)) as save, \
             patch.object(sanctions.db, "get_log_channel", AsyncMock(return_value=5)), \
             patch.object(sanctions.db, "get_sanction_log", AsyncMock(return_value={
                 "destination_guild_id": 42, "destination_channel_id": 5})):
            await sanctions.record_sanction(self.bot, self.guild, self.member, "warn", None, "spam", notice="Envoyé")
        save.assert_awaited_once()
        channel.send.assert_awaited_once()

    async def test_native_ban_is_logged_without_duplicate_for_own_bot(self):
        cog = SimpleNamespace(bot=self.bot)
        entry = SimpleNamespace(user_id=99, action=discord.AuditLogAction.ban, guild=self.guild,
                                user=None, target=self.member, reason="spam")
        with patch("cogs.community_tools.record_sanction", new_callable=AsyncMock) as record:
            await CommunityTools.on_audit_log_entry_create(cog, entry)
            self.assertEqual(record.await_args.args[3], "ban")
            self.assertEqual(record.await_args.args[4].id, 99)
            entry.user_id = self.bot.user.id
            await CommunityTools.on_audit_log_entry_create(cog, entry)
            record.assert_awaited_once()
