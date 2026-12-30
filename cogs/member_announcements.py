"""Annonces publiques d’arrivée et de départ, avec cartes RYUKAI."""
import asyncio
import logging
import re
from typing import Literal

import discord
from discord import app_commands
from discord.ext import commands

import database as db
from utils.ryukai_card import member_event_card

logger = logging.getLogger("onepiece-bot.accueil")
Event = Literal["arrivée", "départ"]
EVENT_KEYS = {"arrivée": "join", "départ": "leave"}
DEFAULT_MESSAGES = {
    "join": "Bienvenue {membre} sur **{serveur}** !",
    "leave": "**{membre}** a quitté **{serveur}**. Bon vent !",
}
TOKENS = re.compile(r"[{](membre|serveur|total)[}]")


def announcement_text(guild, user, event, count, template):
    joined = event == "join"
    values = {
        "membre": user.mention if joined else discord.utils.escape_markdown(user.display_name),
        "serveur": discord.utils.escape_markdown(guild.name),
        "total": str(count) if count is not None else "—",
    }
    return TOKENS.sub(lambda match: values[match[1]], template or DEFAULT_MESSAGES[event])[:2000]


class MemberAnnouncements(commands.Cog):
    accueil = app_commands.Group(name="accueil", description="Messages d’arrivée et de départ RYUKAI",
                                 guild_only=True, default_permissions=discord.Permissions(manage_guild=True))

    def __init__(self, bot):
        self.bot = bot
        self.render_slots = asyncio.Semaphore(2)

    @accueil.command(name="config", description="Choisit le salon et le texte de la carte d’arrivée ou de départ.")
    @app_commands.describe(evenement="Annonce à configurer", salon="Salon où publier la carte",
                           message="Texte facultatif : {membre}, {serveur}, {total}. Vide pour le texte par défaut.")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def config(self, interaction: discord.Interaction, evenement: Event, salon: discord.TextChannel,
                     message: app_commands.Range[str, 1, 1000] | None = None):
        perms = salon.permissions_for(interaction.guild.me)
        if not (perms.view_channel and perms.send_messages and perms.attach_files):
            await interaction.response.send_message(
                "Le bot doit pouvoir voir ce salon, envoyer des messages et joindre des fichiers.", ephemeral=True)
            return
        await db.set_member_announcement(interaction.guild_id, EVENT_KEYS[evenement], salon.id,
                                         message.strip() if message else None)
        await interaction.response.send_message(f"Les annonces « {evenement} » seront publiées dans {salon.mention}.",
                                                ephemeral=True)

    @accueil.command(name="test", description="Prévisualise en privé la carte d’arrivée ou de départ.")
    @app_commands.describe(evenement="Carte à prévisualiser", membre="Membre à afficher (toi par défaut)")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def preview(self, interaction: discord.Interaction, evenement: Event, membre: discord.Member | None = None):
        await interaction.response.defer(ephemeral=True, thinking=True)
        guild = interaction.guild
        user = membre or interaction.user
        event = EVENT_KEYS[evenement]
        count = guild.member_count
        settings = await db.get_member_announcement(guild.id, event)
        text = announcement_text(guild, user, event, count, settings["message"] if settings else None)
        attachment = await self.render_card(guild, user, event, count)
        if attachment is None:
            await interaction.edit_original_response(content="Impossible de générer la carte pour cet aperçu.")
            return
        try:
            await interaction.edit_original_response(content=text, attachments=[attachment],
                                                     allowed_mentions=discord.AllowedMentions.none())
        finally:
            attachment.close()

    @accueil.command(name="desactiver", description="Arrête les annonces d’arrivée ou de départ sur ce serveur.")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def disable(self, interaction: discord.Interaction, evenement: Event):
        await db.set_member_announcement(interaction.guild_id, EVENT_KEYS[evenement], None)
        await interaction.response.send_message(f"Annonce désactivée pour l’événement « {evenement} ».", ephemeral=True)

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        await self.announce(member.guild, member, "join")

    @commands.Cog.listener()
    async def on_raw_member_remove(self, payload: discord.RawMemberRemoveEvent):
        guild = self.bot.get_guild(payload.guild_id)
        if guild:
            await self.announce(guild, payload.user, "leave")

    async def render_card(self, guild, user, event, count):
        joined = event == "join"
        async with self.render_slots:
            try:
                avatar = await user.display_avatar.replace(size=256, format="png").read()
            except (discord.HTTPException, OSError, asyncio.TimeoutError):
                avatar = None
            try:
                image = await asyncio.to_thread(member_event_card, avatar, user.display_name, guild.name, count, joined)
                return discord.File(image, filename=f"ryukai-{event}.png",
                                    description=f"{'Bienvenue' if joined else 'Au revoir'} {user.display_name} · {guild.name}")
            except (OSError, ValueError):
                logger.exception("Carte %s indisponible sur le serveur %s", event, guild.id)
        return None

    async def announce(self, guild, user, event):
        count = guild.member_count
        settings = await db.get_member_announcement(guild.id, event)
        if not settings:
            return
        channel = guild.get_channel(settings["channel_id"])
        if not isinstance(channel, discord.TextChannel) or guild.me is None:
            return
        perms = channel.permissions_for(guild.me)
        if not (perms.view_channel and perms.send_messages):
            return
        text = announcement_text(guild, user, event, count, settings["message"])
        mentions = discord.AllowedMentions(everyone=False, roles=False, users=[user] if event == "join" else False)
        attachment = await self.render_card(guild, user, event, count) if perms.attach_files else None
        try:
            if attachment:
                await channel.send(text, file=attachment, allowed_mentions=mentions)
            else:
                await channel.send(text, allowed_mentions=mentions)
        except discord.HTTPException:
            logger.warning("Annonce %s non publiée sur le serveur %s, salon %s", event, guild.id, channel.id, exc_info=True)
        finally:
            if attachment:
                attachment.close()

    async def cog_app_command_error(self, interaction, error):
        if isinstance(error, app_commands.MissingPermissions):
            await interaction.response.send_message("La permission Gérer le serveur est requise.", ephemeral=True)
        else:
            raise error


async def setup(bot):
    await bot.add_cog(MemberAnnouncements(bot))
