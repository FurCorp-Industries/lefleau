"""Avis privés et registre des décisions de modération de LeFléau."""
import asyncio
import logging

import discord

import config
import database as db
from utils.helpers import format_duration

logger = logging.getLogger("onepiece-bot.sanctions")
LABELS = {
    "warn": "Avertissement", "kick": "Expulsion", "ban": "Bannissement",
    "timeout": "Mise en sourdine", "antiraid": "Bannissement anti-raid",
    "blacklist": "Bannissement sur liste noire",
}


def display(user):
    if user is None:
        return "Automatique"
    if isinstance(user, discord.Object):
        return str(user.id)
    return str(user)


async def notify_sanction(guild, member, kind, reason, duration=None) -> str:
    now = discord.utils.utcnow()
    embed = discord.Embed(title=f"⚓ Avis de la Marine · {LABELS[kind]}",
                          description="La Marine te notifie la décision suivante avant son application.",
                          color=config.COLOR_MARINE, timestamp=now)
    embed.set_author(name="RYUKAI • Bureau de la modération")
    if guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    embed.add_field(name="Serveur", value=f"{guild.name} (`{guild.id}`)", inline=False)
    embed.add_field(name="Motif", value=(reason or "Aucun motif précisé")[:1024], inline=False)
    if duration:
        embed.add_field(name="Durée", value=format_duration(duration))
    embed.add_field(name="Date de décision", value=discord.utils.format_dt(now, "F"), inline=False)
    embed.set_footer(text="LeFléau • Registre de la Marine")
    try:
        await member.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
        return "Envoyé"
    except discord.Forbidden:
        return "Refusé par Discord"
    except (discord.HTTPException, asyncio.TimeoutError):
        return "Envoi non confirmé"


async def record_sanction(bot, guild, member, kind, moderator, reason, duration=None, *, notice):
    name = display(member)
    record_id = await db.add_sanction_record(
        guild.id, member.id, name, getattr(member, "display_name", name), kind,
        moderator.id if moderator else None, display(moderator) if moderator else None, reason, duration,
    )
    logger.info("Sanction #%s : %s guild=%s member=%s MP=%s", record_id, kind, guild.id, member.id, notice)
    local_id = await db.get_log_channel(guild.id, "sanctions")
    channels = {local_id: guild.get_channel(local_id)} if local_id else {}
    central = await db.get_sanction_log(guild.id)
    if central:
        target = bot.get_guild(central["destination_guild_id"])
        channel_id = central["destination_channel_id"]
        if target:
            channels[channel_id] = target.get_channel(channel_id)
    embed = discord.Embed(title=f"⚓ {LABELS[kind]}", color=config.COLOR_MARINE, timestamp=discord.utils.utcnow())
    embed.add_field(name="Membre", value=f"{name} (`{member.id}`)", inline=False)
    embed.add_field(name="Serveur d’origine", value=f"{guild.name} (`{guild.id}`)", inline=False)
    embed.add_field(name="Modérateur", value=display(moderator))
    if duration:
        embed.add_field(name="Durée", value=format_duration(duration))
    embed.add_field(name="Motif", value=(reason or "Aucun motif précisé")[:1024], inline=False)
    embed.add_field(name="MP au membre", value=notice)
    embed.set_footer(text=f"Registre de la Marine • Sanction #{record_id}")
    for channel_id, channel in channels.items():
        if channel is None:
            logger.warning("Salon %s introuvable pour la sanction #%s", channel_id, record_id)
            continue
        try:
            await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            logger.exception("Échec du journal Discord %s pour la sanction #%s", channel_id, record_id)
