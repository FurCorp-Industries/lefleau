import asyncio
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, call, patch
from weakref import WeakValueDictionary

import discord

import config
import database as db
from cogs.community_tools import CommunityTools
from utils import giveaway_claims as claims


class ClaimTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        setting = patch.object(config, "DATABASE_PATH", str(Path(tmp.name) / "bot.db"))
        setting.start()
        self.addCleanup(setting.stop)
        await db.init_db()
        self.data = dict(message_id=7, guild_id=1, channel_id=2, prize="Lot", winner_count=2,
                         ends_at="2026-01-01", min_account_age_seconds=0, min_membership_seconds=0,
                         host_id=10, claim_seconds=60, conditions_text="Condition libre")
        await db.create_giveaway(self.data)

    async def test_each_winner_has_one_chance_and_own_ticket(self):
        pool = [10, 11, 12]
        self.assertTrue(await claims.draw(7, pool, initial=True))
        self.assertFalse(await claims.draw(7, pool, initial=True))
        first, second = [row["user_id"] for row in await claims.current(7)]
        other = (set(pool) - {first, second}).pop()
        await claims.published(7, 160)
        with patch.object(claims.time, "time", return_value=140):
            self.assertIsNone(await claims.reserve(7, other))
            self.assertEqual(await claims.reserve(7, first), ("opening", None))
        await db.init_db()
        self.assertIn(7, await claims.due_ids(141))
        await claims.ticket_opened(7, first, 112)
        with patch.object(claims.time, "time", return_value=160):
            self.assertEqual((await claims.reserve(7, second))[0], "pending")
            self.assertTrue(await claims.draw(7, pool))
            self.assertEqual([(r["user_id"], r["state"]) for r in await claims.current(7)],
                             sorted([(first, "claimed"), (other, "new")]))
            await claims.published(7, 220)
        with patch.object(claims.time, "time", return_value=221):
            self.assertTrue(await claims.draw(7, pool))
            await claims.published(7, 281)
            self.assertEqual(await claims.reserve(7, first), ("claimed", 112))
            self.assertNotIn(7, await claims.due_ids(300))

    async def test_nonwinner_receives_private_refusal_and_winner_can_still_claim(self):
        await claims.draw(7, [20], initial=True)
        await claims.published(7, 2**40)
        cog = CommunityTools.__new__(CommunityTools)
        cog.claim_locks = WeakValueDictionary()
        cog.open_prize_ticket = AsyncMock()
        message = MagicMock(id=7, edit=AsyncMock())
        click = MagicMock(message=message, guild_id=1, user=MagicMock(id=99))
        click.response = AsyncMock()
        click.edit_original_response = AsyncMock()

        await cog.claim_prize(click)

        click.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
        click.edit_original_response.assert_awaited_once_with(
            content="Tu ne disposes pas d’un lot à réclamer dans le délai de ce tirage.")
        message.edit.assert_not_awaited()
        cog.open_prize_ticket.assert_not_awaited()
        self.assertEqual(await claims.reserve(7, 20), ("opening", None))

    async def test_two_button_clicks_open_one_ticket(self):
        await claims.draw(7, [20], initial=True)
        await claims.published(7, 2**40)
        await claims.configure(1, "lots", 60)
        cog = CommunityTools.__new__(CommunityTools)
        cog.winner_dm_ready = asyncio.Event()
        cog.claim_locks = WeakValueDictionary()
        cog.bot = MagicMock()
        tickets = cog.bot.get_cog.return_value
        tickets.open_category_ticket = AsyncMock(return_value=MagicMock(id=42, mention="<#42>"))
        click = MagicMock(message=MagicMock(id=7), guild=MagicMock(id=1), guild_id=1, user=MagicMock(id=20))
        click.response = AsyncMock()
        click.edit_original_response = AsyncMock()
        with patch.object(db, "get_ticket_category", AsyncMock(return_value={"name":"lots"})):
            await asyncio.gather(cog.claim_prize(click), cog.claim_prize(click))
        self.assertEqual(click.response.defer.await_args_list, [
            call(ephemeral=True, thinking=True), call(ephemeral=True, thinking=True)])
        self.assertEqual(click.edit_original_response.await_args_list, [
            call(content="Ton lot est réclamé. Ton ticket : <#42>"),
            call(content="Tu as déjà réclamé ce lot. Ticket : <#42>")])
        click.message.edit.assert_not_called()
        tickets.open_category_ticket.assert_awaited_once()
        self.assertEqual(await claims.reserve(7, 20), ("claimed", 42))

    async def test_proposal_preserves_settings(self):
        pid = await db.create_giveaway_proposal(dict(guild_id=1, ticket_channel_id=12, proposer_id=9,
                                                     prize_name="A", prize_points=1, duration_seconds=60,
                                                     target_channel_id=2, conditions_text="Règle", claim_seconds=30))
        proposal = await db.get_giveaway_proposal(pid)
        self.assertEqual((proposal["conditions_text"], proposal["claim_seconds"]), ("Règle", 30))
        data = {**self.data, "claim_seconds": 30, "conditions_text": "Règle"}
        self.assertTrue(await db.approve_published_giveaway_proposal(pid, 1, 9, 8, data))
        self.assertEqual((await db.get_giveaway(8))["conditions_text"], "Règle")

    async def test_result_message_and_restart_repair(self):
        for uid in (12, 13, 14):
            await db.enter_giveaway(7, uid)
        cog = CommunityTools.__new__(CommunityTools)
        cog.winner_dm_ready = asyncio.Event()
        cog.bot = MagicMock()
        guild = cog.bot.get_guild.return_value
        guild.chunked = True
        channel = guild.get_channel.return_value
        message = MagicMock(edit=AsyncMock(), jump_url="https://discord.com/channels/1/2/7")
        channel.fetch_message = AsyncMock(return_value=message)
        channel.send = AsyncMock(side_effect=RuntimeError("envoi interrompu"))
        with self.assertRaises(RuntimeError):
            await cog.service_claims(await db.get_giveaway(7), initial=True)
        self.assertIn(7, await claims.due_ids(0))
        first = [r["user_id"] for r in await claims.current(7)]
        channel.send = AsyncMock()
        await cog.service_claims(await db.get_giveaway(7))
        rows = await claims.current(7)
        self.assertEqual([r["user_id"] for r in rows], first)
        self.assertTrue(all(r["state"] == "pending" for r in rows))
        self.assertIsNone(message.edit.await_args.kwargs["content"])
        self.assertTrue(message.edit.await_args.kwargs["view"].is_persistent())
        self.assertIn("Condition libre", [f.value for f in message.edit.await_args.kwargs["embed"].fields])
        self.assertFalse(await db.enter_giveaway(7, 99))

    async def test_winner_dms_initial_manual_and_automatic_reroll(self):
        members = {uid: MagicMock(id=uid, send=AsyncMock()) for uid in range(10, 14)}
        for uid in members:
            await db.enter_giveaway(7, uid)
        cog = CommunityTools.__new__(CommunityTools)
        cog.bot = MagicMock()
        cog.winner_dm_ready = asyncio.Event()
        cog.bot.get_user.side_effect = members.get
        guild = cog.bot.get_guild.return_value
        guild.chunked = True
        guild.get_member.side_effect = members.get
        channel = guild.get_channel.return_value
        channel.send = AsyncMock()
        channel.fetch_message = AsyncMock(return_value=MagicMock(edit=AsyncMock(), jump_url="https://discord.com/channels/1/2/7"))

        async def service(now, **options):
            with patch.object(time, "time", return_value=now):
                await cog.service_claims(await db.get_giveaway(7), **options)
                self.assertTrue(cog.winner_dm_ready.is_set())
                await cog.winner_dm_worker.coro(cog)
                self.assertEqual(await claims.due_winner_dms(now), [])
                return {r["user_id"]: r for r in await claims.current(7)}

        first = await service(100, initial=True)
        for uid in first:
            sent = members[uid].send.await_args.kwargs
            self.assertEqual(sent["embed"].fields[0].value, "Lot")
            self.assertIn("<t:160:R>", sent["embed"].fields[1].value)
            self.assertEqual(sent["view"].children[0].url, "https://discord.com/channels/1/2/7")
        kept = next(iter(first))
        with patch.object(time, "time", return_value=110):
            await claims.reserve(7, kept)
            await claims.ticket_opened(7, kept, 99)
        manual = await service(115, manual=1)
        manual_uid, = set(manual) - set(first)
        self.assertIn("<t:175:R>", members[manual_uid].send.await_args.kwargs["embed"].fields[1].value)
        auto = await service(176)
        auto_uid, = set(auto) - set(manual)
        self.assertIn("<t:236:R>", members[auto_uid].send.await_args.kwargs["embed"].fields[1].value)
        for member in members.values():
            member.send.assert_awaited_once()

    async def test_blocked_dm_and_retry_through_restart(self):
        await claims.draw(7, [10, 11], initial=True)
        await claims.published(7, 1000)
        cog = CommunityTools.__new__(CommunityTools)
        cog.bot = MagicMock()
        denied = discord.Forbidden(MagicMock(status=403), "MP fermés")
        recipients = {10: MagicMock(id=10, send=AsyncMock(side_effect=denied)),
                      11: MagicMock(id=11, send=AsyncMock(side_effect=[OSError(), None]))}
        cog.bot.get_user.side_effect = recipients.get
        with patch.object(time, "time", return_value=100):
            for row in await claims.due_winner_dms(100):
                await cog.deliver_claim_dm(row)
        await db.init_db()
        self.assertFalse(await claims.due_winner_dms(110))
        retry, = await claims.due_winner_dms(131)
        self.assertEqual(retry["user_id"], 11)
        with patch.object(time, "time", return_value=131):
            await cog.deliver_claim_dm(retry)
        self.assertFalse(await claims.due_winner_dms(132))
        self.assertTrue(all(r["state"] == "pending" for r in await claims.current(7)))
        self.assertEqual(recipients[11].send.await_args_list[0].kwargs["nonce"],
                         recipients[11].send.await_args_list[1].kwargs["nonce"])

    async def test_classic_winner_gets_link_without_claim_deadline(self):
        guild = MagicMock()
        winner = guild.get_member.return_value
        winner.send = AsyncMock()
        cog = CommunityTools.__new__(CommunityTools)
        await cog.notify_classic_winners(guild, self.data, [10])
        sent = winner.send.await_args.kwargs
        self.assertEqual(sent["embed"].fields[0].value, "Lot")
        self.assertEqual(len(sent["embed"].fields), 1)
        self.assertEqual(sent["view"].children[0].url, "https://discord.com/channels/1/2/7")
