"""Persistance des tirages avec réclamation individuelle et ticket."""
import random
import time

import aiosqlite

import config
import database as db
from utils.helpers import parse_duration, format_duration


def duration(value):
    seconds = parse_duration(value)
    if seconds is None or not 1 <= seconds <= 30 * 86400:
        raise ValueError("Le délai de réclamation doit être compris entre 1s et 30d.")
    return seconds


async def configure(guild_id, category, seconds):
    async with aiosqlite.connect(config.DATABASE_PATH) as conn:
        await conn.execute("INSERT INTO giveaway_claim_config VALUES (?,?,?) ON CONFLICT(guild_id) "
                           "DO UPDATE SET category=excluded.category, seconds=excluded.seconds",
                           (guild_id, category, seconds))
        await conn.commit()


async def settings(guild_id):
    async with aiosqlite.connect(config.DATABASE_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        return await (await conn.execute("SELECT * FROM giveaway_claim_config WHERE guild_id=?", (guild_id,))).fetchone()


async def resolve_delay(guild_id, override):
    setup = await settings(guild_id)
    if not setup and not override:
        return 0
    if not setup or not await db.get_ticket_category(guild_id, setup["category"]):
        raise ValueError("Configure d’abord la catégorie des tickets avec /giveaways claim-config.")
    return duration(override) if override else setup["seconds"]


def add_fields(embed, conditions, seconds, *, required_role_id=None, bypass_role_id=None,
               account_age=0, membership=0):
    rules = []
    if required_role_id:
        rules.append(f"Rôle requis : <@&{required_role_id}>")
    if account_age:
        rules.append(f"Âge minimal du compte : {format_duration(account_age)}")
    if membership:
        rules.append(f"Ancienneté minimale : {format_duration(membership)}")
    if bypass_role_id:
        rules.append(f"Rôle dispensé des conditions automatiques : <@&{bypass_role_id}>")
    if conditions:
        rules.append(conditions)
    value = "\n".join(rules)
    if 0 < len(value) <= 1024:
        embed.add_field(name="Conditions de participation", value=value, inline=False)
    elif len(value) > 1024:
        embed.add_field(name="Conditions de participation", value="\n".join(rules[:-1]), inline=False)
        embed.add_field(name="Conditions complémentaires", value=conditions, inline=False)
    if seconds:
        embed.add_field(name="Délai pour réclamer le lot", value=format_duration(seconds), inline=False)


async def due_ids(now):
    async with aiosqlite.connect(config.DATABASE_PATH) as conn:
        rows = await (await conn.execute(
            "SELECT message_id FROM giveaways WHERE claim_dirty=1 UNION SELECT message_id FROM giveaway_claims "
            "WHERE state='opening' OR (state='pending' AND deadline<=?)", (now,)
        )).fetchall()
        return [r[0] for r in rows]


async def draw(message_id, eligible, *, initial=False, manual=0):
    """Réserve les nouveaux gagnants et retire uniquement les places à remplacer."""
    async with aiosqlite.connect(config.DATABASE_PATH) as conn:
        await conn.execute("BEGIN IMMEDIATE")
        row = await (await conn.execute("SELECT ended,winner_count,claim_seconds FROM giveaways WHERE message_id=?",
                                        (message_id,))).fetchone()
        if not row or not row[2] or (initial and row[0]) or (not initial and not row[0]):
            return False
        previous = await (await conn.execute(
            "SELECT user_id,state,deadline FROM giveaway_claims WHERE message_id=? ORDER BY deadline,user_id",
            (message_id,))).fetchall()
        used = {u for u, _, _ in previous}
        pool = sorted(set(eligible) - used)
        now = int(time.time())
        if initial:
            count = row[1]
            await conn.execute("UPDATE giveaways SET ended=1 WHERE message_id=?", (message_id,))
        else:
            replace = [u for u, state, deadline in previous if state == "pending" and (manual or deadline <= now)]
            if manual:
                replace = replace[:min(manual, len(pool))]
            if not replace:
                return False
            count = len(replace)
            await conn.executemany("UPDATE giveaway_claims SET state='expired' WHERE message_id=? AND user_id=?",
                                   [(message_id, u) for u in replace])
        winners = random.sample(pool, min(count, len(pool)))
        await conn.executemany("INSERT INTO giveaway_claims(message_id,user_id,state) VALUES (?,?,'new')",
                               [(message_id, u) for u in winners])
        await conn.execute("UPDATE giveaways SET claim_dirty=1 WHERE message_id=?", (message_id,))
        await conn.commit()
        return True


async def current(message_id):
    async with aiosqlite.connect(config.DATABASE_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        return await (await conn.execute("SELECT * FROM giveaway_claims WHERE message_id=? AND state!='expired' "
                                         "ORDER BY user_id", (message_id,))).fetchall()


async def published(message_id, deadline, *, refresh=False):
    async with aiosqlite.connect(config.DATABASE_PATH) as conn:
        await conn.execute("UPDATE giveaway_claims SET state='pending',deadline=? WHERE message_id=? AND state='new'",
                           (deadline, message_id))
        await conn.execute("UPDATE giveaways SET claim_dirty=? WHERE message_id=?", (int(refresh), message_id))
        await conn.commit()


async def reserve(message_id, user_id):
    async with aiosqlite.connect(config.DATABASE_PATH) as conn:
        await conn.execute("UPDATE giveaway_claims SET state='opening' WHERE message_id=? AND user_id=? "
                           "AND state='pending' AND deadline>?", (message_id, user_id, int(time.time())))
        row = await (await conn.execute("SELECT state,ticket_id FROM giveaway_claims WHERE message_id=? AND user_id=?",
                                        (message_id, user_id))).fetchone()
        await conn.commit()
        return row


async def ticket_opened(message_id, user_id, channel_id):
    async with aiosqlite.connect(config.DATABASE_PATH) as conn:
        await conn.execute("UPDATE giveaway_claims SET state='claimed',ticket_id=? WHERE message_id=? "
                           "AND user_id=? AND state='opening'", (channel_id, message_id, user_id))
        await conn.execute("UPDATE giveaways SET claim_dirty=1 WHERE message_id=?", (message_id,))
        await conn.commit()


async def due_winner_dms(now):
    async with aiosqlite.connect(config.DATABASE_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        return await (await conn.execute(
            "SELECT c.user_id,c.deadline,g.guild_id,g.channel_id,g.message_id,g.prize "
            "FROM giveaway_claims c JOIN giveaways g USING(message_id) "
            "WHERE c.state='pending' AND c.dm_retry_at<=? AND c.deadline>? "
            "ORDER BY c.deadline,c.message_id,c.user_id LIMIT 10", (now, now)
        )).fetchall()


async def begin_winner_dm(message_id, user_id, now):
    """Réserve un envoi actif. Un envoi interrompu sera repris après le délai."""
    async with aiosqlite.connect(config.DATABASE_PATH) as conn:
        cursor = await conn.execute(
            "UPDATE giveaway_claims SET dm_retry_at=? WHERE message_id=? AND user_id=? "
            "AND state='pending' AND dm_retry_at<=? AND deadline>?",
            (now + 30, message_id, user_id, now, now))
        await conn.commit()
        return cursor.rowcount == 1


async def finish_winner_dm(message_id, user_id):
    async with aiosqlite.connect(config.DATABASE_PATH) as conn:
        await conn.execute("UPDATE giveaway_claims SET dm_retry_at=NULL WHERE message_id=? AND user_id=?",
                           (message_id, user_id))
        await conn.commit()
