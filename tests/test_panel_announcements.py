import io
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from aiohttp import web
from PIL import Image

from cogs import web_panel as wp
from cogs.member_announcements import MemberAnnouncements


class PanelAnnouncementTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.panel = wp.WebPanel(MagicMock())
        self.member = MagicMock(display_name="Akira", mention="<@9>")
        self.member.guild_permissions.manage_guild = True
        self.member.display_avatar.replace.return_value.read = AsyncMock(side_effect=OSError())
        self.channel = MagicMock(id=42)
        self.channel.name = "bienvenue"
        self.guild = SimpleNamespace(id=1, name="Ryukai", text_channels=[self.channel],
                                     member_count=12, me=self.member)
        self.session = {"name": "Akira", "csrf": "test"}
        self.panel._access = AsyncMock(return_value=(self.session, self.guild, self.member, False))
        self.req = SimpleNamespace(match_info={"event": "join"}, query={}, post=AsyncMock())

    async def test_saved_settings_independent_and_html_escaped(self):
        get = AsyncMock(side_effect=[{"channel_id": 42, "message": "<b>{total}</b>"}, None])
        with patch.object(wp.db, "get_member_announcement", get):
            page = (await self.panel.announcements_page(self.req)).text
        self.assertIn('value="42" selected', page)
        self.assertEqual(page.count('value="" selected'), 1)
        self.assertIn("&lt;b&gt;12&lt;/b&gt;", page)
        for event in ("join", "leave"):
            self.assertIn(f"/accueil/{event}/carte.png", page)

    async def test_save_disable_and_invalid_submissions(self):
        with patch.object(wp.db, "set_member_announcement", new_callable=AsyncMock) as save:
            for value, expected in (("42", 42), ("", None)):
                self.req.post.return_value = {"csrf": "test", "channel": value, "message": " Bon vent "}
                with self.assertRaises(web.HTTPSeeOther):
                    await self.panel.save_announcement(self.req)
                save.assert_awaited_with(1, "join", expected, "Bon vent")
            save.reset_mock()
            for changes, error in (({"csrf": "wrong"}, web.HTTPForbidden),
                                   ({"channel": "333"}, web.HTTPBadRequest),
                                   ({"message": "x" * 1001}, web.HTTPBadRequest)):
                self.req.post.return_value = {"csrf": "test", "channel": "42", **changes}
                with self.assertRaises(error):
                    await self.panel.save_announcement(self.req)
            self.channel.permissions_for.return_value.attach_files = False
            self.req.post.return_value = {"csrf": "test", "channel": "42"}
            with self.assertRaises(web.HTTPBadRequest):
                await self.panel.save_announcement(self.req)
            save.assert_not_awaited()

    async def test_card_uses_real_renderer_without_publishing(self):
        self.panel.bot.get_cog.return_value = MemberAnnouncements(self.panel.bot)
        for event in ("join", "leave"):
            self.req.match_info["event"] = event
            response = await self.panel.announcement_card(self.req)
            self.assertEqual(response.content_type, "image/png")
            with Image.open(io.BytesIO(response.body)) as image:
                self.assertEqual(image.size, (1200, 460))
        self.channel.send.assert_not_called()

    async def test_permission_required_for_page_preview_and_save(self):
        self.member.guild_permissions.manage_guild = False
        for handler in (self.panel.announcements_page, self.panel.announcement_card, self.panel.save_announcement):
            with self.assertRaises(web.HTTPForbidden):
                await handler(self.req)
