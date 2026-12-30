import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import discord
from PIL import Image

import config
import database as db
from cogs.member_announcements import MemberAnnouncements
from utils.ryukai_card import member_event_card


class MemberAnnouncementTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        setting = patch.object(config, "DATABASE_PATH", str(Path(tmp.name) / "bot.db"))
        setting.start()
        self.addCleanup(setting.stop)
        await db.init_db()
        self.cog = MemberAnnouncements(MagicMock())
        self.guild = MagicMock(id=42, member_count=128)
        self.guild.name = "RYUKAI"
        self.channel = MagicMock(spec=discord.TextChannel)
        self.channel.send = AsyncMock()
        self.guild.get_channel.return_value = self.channel
        self.cog.bot.get_guild.return_value = self.guild
        self.member = MagicMock(id=9, display_name="Akira", mention="<@9>", guild=self.guild)
        avatar = io.BytesIO()
        Image.new("RGB", (64, 64), "teal").save(avatar, format="PNG")
        self.member.display_avatar.replace.return_value.read = AsyncMock(return_value=avatar.getvalue())

    async def test_join_message_and_personalised_image(self):
        await self.cog.on_member_join(self.member)
        self.channel.send.assert_not_awaited()
        await db.set_member_announcement(42, "join", 10, "{membre} rejoint {serveur} · {total}")
        await self.cog.on_member_join(self.member)
        content, options = self.channel.send.await_args
        self.assertEqual(content, ("<@9> rejoint RYUKAI · 128",))
        self.assertEqual(options["allowed_mentions"].users, [self.member])
        self.assertEqual(options["file"].filename, "ryukai-join.png")
        with Image.open(options["file"].fp) as img:
            self.assertEqual(img.size, (1200, 460))
            self.assertEqual(img.getpixel((110, 273)), (0, 128, 128))

    async def test_uncached_departure_fallback_and_independent_configuration(self):
        await db.set_member_announcement(42, "join", 10, None)
        await db.set_member_announcement(42, "leave", 11, None)
        await db.set_member_announcement(42, "join", None)
        await db.init_db()
        self.assertIsNone(await db.get_member_announcement(42, "join"))
        self.assertIsNone(await db.get_member_announcement(43, "leave"))
        self.member.display_avatar.replace.return_value.read.side_effect = OSError("avatar indisponible")
        await self.cog.on_raw_member_remove(MagicMock(guild_id=42, user=self.member))
        self.guild.get_channel.assert_called_once_with(11)
        text, args = self.channel.send.await_args
        self.assertIn("Akira", text[0])
        self.assertFalse(args["allowed_mentions"].users)
        self.assertEqual(args["file"].filename, "ryukai-leave.png")
        with Image.open(args["file"].fp) as img:
            self.assertEqual(img.format, "PNG")

    def test_event_name_and_count_change_image(self):
        def pixels(**changes):
            data = dict(avatar_bytes=None, name="Akira", server="RYUKAI", count=128, joined=True)
            with Image.open(member_event_card(**(data | changes))) as img:
                return img.tobytes()
        welcome = pixels()
        for change in (dict(name="Mei"), dict(count=127), dict(joined=False), dict(server="Marine")):
            self.assertNotEqual(welcome, pixels(**change))

    async def test_channel_missing_attach_permission(self):
        self.channel.permissions_for.return_value.attach_files = False
        interaction = MagicMock(guild_id=42, guild=self.guild, response=AsyncMock())
        await self.cog.config.callback(self.cog, interaction, "arrivée", self.channel)
        self.assertIsNone(await db.get_member_announcement(42, "join"))
        self.assertTrue(interaction.response.send_message.await_args.kwargs["ephemeral"])

    async def test_private_join_preview_before_configuration(self):
        interaction = MagicMock(guild=self.guild, user=self.member, response=AsyncMock(), edit_original_response=AsyncMock())
        await self.cog.preview.callback(self.cog, interaction, "arrivée")
        interaction.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
        reply = interaction.edit_original_response.await_args.kwargs
        self.assertIn("Bienvenue <@9>", reply["content"])
        self.assertEqual(reply["attachments"][0].filename, "ryukai-join.png")
        self.assertEqual(reply["allowed_mentions"].to_dict(), discord.AllowedMentions.none().to_dict())
        self.channel.send.assert_not_awaited()
        self.assertIsNone(await db.get_member_announcement(42, "join"))

    async def test_departure_preview_matches_real_card_for_selected_member(self):
        await db.set_member_announcement(42, "leave", 11, "Bon vent {membre} · {serveur} · {total}")
        interaction = MagicMock(guild=self.guild, response=AsyncMock(), edit_original_response=AsyncMock())
        await self.cog.preview.callback(self.cog, interaction, "départ", self.member)
        self.channel.send.assert_not_awaited()
        await self.cog.announce(self.guild, self.member, "leave")
        actual_text, actual_options = self.channel.send.await_args
        reply = interaction.edit_original_response.await_args.kwargs
        self.assertEqual(reply["content"], actual_text[0])
        self.assertEqual(actual_text[0], "Bon vent Akira · RYUKAI · 128")
        self.assertEqual(reply["attachments"][0].filename, "ryukai-leave.png")
        self.assertEqual(reply["attachments"][0].fp.getvalue(), actual_options["file"].fp.getvalue())
