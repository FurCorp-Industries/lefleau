"""Système de niveaux autonome, distinct des commandes de war RYUKAI."""

import asyncio
import logging
import re
from urllib.parse import urlparse

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands

import database as db
from utils.draftbot_import import (
    DraftBotImportError, ImportPreview, parse_draftbot_levels_page, parse_mapping, parse_xp_import,
)
from utils.ryukai_card import generate_ryukai_card_sync
from utils.role_checks import role_assign_problem


RYUKAI_RED = 0x9D2330
logger = logging.getLogger("onepiece-bot.levels")


class ImportXPView(discord.ui.View):
    """Confirmation explicite : aucune donnée n'est écrite pendant la prévisualisation."""

    def __init__(self, owner_id: int, guild_id: int, preview: ImportPreview):
        super().__init__(timeout=15 * 60)
        self.owner_id, self.guild_id, self.preview = owner_id, guild_id, preview

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Seul l'administrateur ayant lancé l'import peut le confirmer.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Importer", style=discord.ButtonStyle.success, emoji="✅")
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        count = await db.import_ryukai_xp(
            self.guild_id, [(record.user_id, record.xp, record.level) for record in self.preview.records]
        )
        for child in self.children:
            child.disabled = True
        await interaction.response.edit_message(
            content=f"✅ Import terminé : **{count}** profil(s) de niveau mis à jour.", view=self
        )

    @discord.ui.button(label="Annuler", style=discord.ButtonStyle.secondary, emoji="✖️")
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        for child in self.children:
            child.disabled = True
        await interaction.response.edit_message(content="Import annulé : aucune donnée n'a été modifiée.", view=self)


class Levels(commands.Cog):
    """Progression XP accessible à tous, séparée du système de wars."""

    levels = app_commands.Group(
        name="levels",
        description="Niveaux, XP et classement du serveur.",
        guild_only=True,
    )

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.guild is None or message.author.bot:
            return
        settings = await db.get_leveling_settings(message.guild.id)
        if not settings["enabled"]:
            return
        result = await db.grant_message_xp(
            message.guild.id,
            message.author.id,
            settings["xp_per_message"],
            settings["cooldown_seconds"],
            role_ids=[role.id for role in message.author.roles],
        )
        if result:
            await self.grant_rewards(message.author)
            await self.announce_level(message.guild, message.author, settings, result)

    async def grant_rewards(self, member: discord.Member) -> tuple[int, int]:
        if member.bot:
            return 0, 0
        owned = {role.id for role in member.roles}
        granted = failed = 0
        for level, role_id in await db.get_level_rewards(member.guild.id, member.id):
            if role_id in owned:
                continue
            role = member.guild.get_role(role_id)
            if role is None or role_assign_problem(member.guild, role):
                failed += 1
                continue
            try:
                await member.add_roles(role, reason=f"RYUKAI · Récompense de niveau {level}")
                granted += 1
            except discord.HTTPException:
                failed += 1
                logger.warning("Récompense de niveau %s non attribuée au membre %s (rôle %s, serveur %s)",
                               level, member.id, role_id, member.guild.id, exc_info=True)
        return granted, failed

    @commands.Cog.listener()
    async def on_guild_role_delete(self, role: discord.Role):
        await db.set_level_reward(role.guild.id, role.id, 0)

    @levels.command(name="role-palier", description="Configure le niveau requis pour obtenir un rôle de récompense.")
    @app_commands.describe(role="Rôle à attribuer", niveau="Niveau à atteindre, ou 0 pour supprimer la récompense")
    @app_commands.checks.has_permissions(manage_guild=True, manage_roles=True)
    async def role_palier(self, interaction: discord.Interaction, role: discord.Role,
                          niveau: app_commands.Range[int, 0, 9007199254740991]):
        member = interaction.user
        if not member.guild_permissions.manage_roles:
            raise app_commands.MissingPermissions(["manage_roles"])
        if niveau:
            problem = role_assign_problem(interaction.guild, role, member, privileged=member.id == interaction.guild.owner_id)
            if problem:
                await interaction.response.send_message(problem, ephemeral=True)
                return
        await db.set_level_reward(interaction.guild_id, role.id, niveau)
        text = (f"{role.mention} sera attribué à partir du **niveau {niveau}**. Les membres déjà éligibles "
                "peuvent utiliser `/levels recuperer`." if niveau else f"Récompense supprimée pour {role.mention}.")
        await interaction.response.send_message(text, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    @levels.command(name="recompenses", description="Affiche les rôles à gagner par niveau sur ce serveur.")
    async def recompenses(self, interaction: discord.Interaction, page: app_commands.Range[int, 1, 1000] = 1):
        rewards = await db.get_level_rewards(interaction.guild_id)
        last_page = max(1, (len(rewards) + 19) // 20)
        page = min(page, last_page)
        lines = [f"Niveau **{level}** · <@&{role_id}>" for level, role_id in rewards[(page - 1) * 20:page * 20]]
        embed = discord.Embed(title="RYUKAI · Récompenses de niveau", color=RYUKAI_RED,
                              description="\n".join(lines) or "Aucune récompense configurée.")
        embed.set_footer(text=f"Page {page}/{last_page}")
        await interaction.response.send_message(embed=embed, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    @levels.command(name="recuperer", description="Récupère les rôles débloqués par ton niveau actuel.")
    async def recuperer(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        granted, failed = await self.grant_rewards(interaction.user)
        text = f"Rôles reçus : **{granted}**." if granted else "Aucun nouveau rôle à récupérer."
        if failed:
            text += f" Attribution impossible pour {failed} récompense(s). Demande au staff de vérifier les rôles du bot."
        await interaction.edit_original_response(content=text)

    async def announce_level(self, guild, member, settings, result):
        if not result or not result["leveled_up"]:
            return
        if not settings["announce_enabled"] or not settings["announce_channel_id"]:
            return
        channel = guild.get_channel(settings["announce_channel_id"])
        if not isinstance(channel, discord.TextChannel):
            return
        embed = discord.Embed(
            title="RYUKAI // LEVEL ASCENSION",
            description=(
                f"{member.mention} atteint le **niveau {result['level']}**.\n"
                f"Archive actuelle : **{result['xp']} XP**"
            ),
            color=RYUKAI_RED,
        )
        embed.set_thumbnail(url=member.display_avatar.url)
        embed.set_footer(text="Dragon dossier · progression certifiée")
        try:
            await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions(users=True, roles=False, everyone=False))
        except discord.HTTPException:
            pass

    @levels.command(name="profile", description="Affiche ta carte de niveau RYUKAI.")
    @app_commands.describe(membre="Membre dont tu veux voir la progression (optionnel)")
    async def profile(self, interaction: discord.Interaction, membre: discord.Member | None = None):
        target = membre or interaction.user
        profile = await db.get_ryukai_profile(target.id, interaction.guild_id)
        await interaction.response.defer()
        avatar_bytes = await target.display_avatar.replace(size=256, format="png").read()
        card = generate_ryukai_card_sync(avatar_bytes, target.display_name, profile)
        await interaction.followup.send(file=discord.File(card, filename="ryukai_levels.png"))

    @levels.command(name="classement", description="Affiche le classement XP du serveur.")
    async def leaderboard(self, interaction: discord.Interaction):
        rows = await db.get_leveling_leaderboard(interaction.guild_id, limit=10)
        lines = []
        for index, row in enumerate(rows, 1):
            member = interaction.guild.get_member(row["user_id"])
            name = member.display_name if member else f"Utilisateur {row['user_id']}"
            lines.append(f"**{index}.** {name} — niveau **{row['level']}** · {row['xp']} XP")
        embed = discord.Embed(
            title="RYUKAI // HALL OF ASCENSION",
            description="\n".join(lines) or "Aucune progression enregistrée pour le moment.",
            color=RYUKAI_RED,
        )
        embed.set_footer(text="Classement XP du serveur")
        await interaction.response.send_message(embed=embed)

    @levels.command(name="status", description="Affiche l'état du système de niveaux.")
    async def status(self, interaction: discord.Interaction):
        settings = await db.get_leveling_settings(interaction.guild_id)
        channel = interaction.guild.get_channel(settings["announce_channel_id"]) if settings["announce_channel_id"] else None
        text = (
            f"Système : **{'activé' if settings['enabled'] else 'désactivé'}**\n"
            f"XP : **{settings['xp_per_message']}** par message, cooldown **{settings['cooldown_seconds']} s**\n"
            f"Annonces : **{'activées' if settings['announce_enabled'] else 'désactivées'}**\n"
            f"Salon : {channel.mention if isinstance(channel, discord.TextChannel) else 'non configuré'}"
        )
        await interaction.response.send_message(embed=discord.Embed(title="RYUKAI // LEVEL SYSTEM", description=text, color=RYUKAI_RED), ephemeral=True)

    @levels.command(name="ajouter-xp", description="[Admin] Donne de l’expérience à un membre du serveur.")
    @app_commands.describe(membre="Membre concerné", montant="Nombre de points d’XP à donner")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def ajouter_xp(self, interaction: discord.Interaction, membre: discord.Member,
                         montant: app_commands.Range[int, 1, 9007199254740991]):
        await interaction.response.defer(ephemeral=True)
        result = await db.add_level_xp(interaction.guild_id, membre.id, montant)
        await self.grant_rewards(membre)
        await interaction.edit_original_response(
            content=f"{membre.mention} · **{result['added']} XP** ajoutés · **{result['xp']} XP** · niveau **{result['level']}**.",
            allowed_mentions=discord.AllowedMentions.none(),
        )
        if result["leveled_up"]:
            await self.announce_level(interaction.guild, membre, await db.get_leveling_settings(interaction.guild_id), result)

    @levels.command(name="retirer-xp", description="[Admin] Retire de l’expérience à un membre du serveur.")
    @app_commands.describe(membre="Membre concerné", montant="Nombre de points d’XP à retirer")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def retirer_xp(self, interaction: discord.Interaction, membre: discord.Member,
                         montant: app_commands.Range[int, 1, 9007199254740991]):
        await interaction.response.defer(ephemeral=True)
        removed, total, level = await db.remove_level_xp(interaction.guild_id, membre.id, montant)
        await interaction.edit_original_response(
            content=f"{membre.mention} · **{removed} XP** retirés · **{total} XP** restants · niveau **{level}**.",
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @levels.command(name="boost-role", description="[Admin] Configure le bonus d’XP par message d’un rôle.")
    @app_commands.describe(role="Rôle concerné", pourcentage="Bonus de 1 à 1000 %. Mets 0 pour le retirer.")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def boost_role(self, interaction: discord.Interaction, role: discord.Role,
                         pourcentage: app_commands.Range[int, 0, 1000]):
        await db.set_level_role_boost(interaction.guild_id, role.id, pourcentage)
        message = (f"{role.mention} reçoit **+{pourcentage} %** d’XP par message. "
                   "Si plusieurs rôles s’appliquent, seul le bonus le plus élevé compte."
                   if pourcentage else f"Bonus d’XP retiré pour {role.mention}.")
        await interaction.response.send_message(message, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    @levels.command(name="config", description="[Admin] Configure l'XP et les annonces de niveau.")
    @app_commands.describe(
        actif="Active ou coupe les gains d'XP",
        annonces="Active ou coupe les messages de passage de niveau",
        salon="Salon dédié aux annonces de niveau",
        retirer_salon="Retire le salon d'annonces configuré",
        xp_par_message="XP gagnée après le cooldown (1 à 100)",
        cooldown_secondes="Délai entre deux gains d'XP (10 à 3600)",
    )
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.default_permissions(manage_guild=True)
    async def config(
        self,
        interaction: discord.Interaction,
        actif: bool | None = None,
        annonces: bool | None = None,
        salon: discord.TextChannel | None = None,
        retirer_salon: bool = False,
        xp_par_message: app_commands.Range[int, 1, 100] | None = None,
        cooldown_secondes: app_commands.Range[int, 10, 3600] | None = None,
    ):
        if salon and retirer_salon:
            await interaction.response.send_message("Choisis un salon ou demande son retrait, pas les deux.", ephemeral=True)
            return
        values = {
            "enabled": actif,
            "announce_enabled": annonces,
            "xp_per_message": xp_par_message,
            "cooldown_seconds": cooldown_secondes,
        }
        if salon:
            values["announce_channel_id"] = salon.id
        elif retirer_salon:
            values["announce_channel_id"] = None
        settings = await db.set_leveling_settings(interaction.guild_id, **values)
        channel = interaction.guild.get_channel(settings["announce_channel_id"]) if settings["announce_channel_id"] else None
        await interaction.response.send_message(
            "✅ Réglages de niveaux enregistrés. "
            f"Annonces : {channel.mention if isinstance(channel, discord.TextChannel) else 'aucun salon' }.",
            ephemeral=True,
        )

    @levels.command(name="import", description="[Admin] Prévisualise puis importe un export XP/niveaux DraftBot.")
    @app_commands.describe(
        fichier="CSV ou JSON : discord_id,xp,level (ou draftbot_id avec un mapping)",
        url="Page publique DraftBot /levels/<ID du serveur>",
        mapping="CSV/JSON facultatif : draftbot_id,discord_id",
    )
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.default_permissions(manage_guild=True)
    async def import_xp(
        self,
        interaction: discord.Interaction,
        fichier: discord.Attachment | None = None,
        url: str | None = None,
        mapping: discord.Attachment | None = None,
    ):
        if bool(fichier) == bool(url):
            await interaction.response.send_message("Choisis soit un fichier CSV/JSON, soit une page DraftBot publique.", ephemeral=True)
            return
        if fichier and (fichier.size > 2_000_000 or (mapping and mapping.size > 2_000_000)):
            await interaction.response.send_message("Les fichiers d'import sont limités à 2 Mo.", ephemeral=True)
            return
        if fichier and (not fichier.filename.lower().endswith((".csv", ".json")) or (mapping and not mapping.filename.lower().endswith((".csv", ".json")))):
            await interaction.response.send_message("Utilise uniquement un fichier CSV ou JSON (et un mapping CSV/JSON).", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        try:
            if url:
                parsed = urlparse(url)
                if parsed.scheme != "https" or parsed.hostname not in {"draftbot.fr", "www.draftbot.fr", "draftbot.gg", "www.draftbot.gg"} or not re.fullmatch(r"/levels/\d{15,22}/?", parsed.path):
                    raise DraftBotImportError("Utilise une URL HTTPS DraftBot de la forme https://www.draftbot.fr/levels/<ID>.")
                if mapping:
                    raise DraftBotImportError("Le mapping n'est pas nécessaire : la page publique contient déjà les IDs Discord.")
                timeout = aiohttp.ClientTimeout(total=15)
                async with aiohttp.ClientSession(timeout=timeout, headers={"User-Agent": "LeFleauBot/3.0 (XP import)"}) as session:
                    async with session.get(url, allow_redirects=False) as response:
                        if response.status != 200:
                            raise DraftBotImportError(f"DraftBot a répondu avec le statut HTTP {response.status}.")
                        preview = parse_draftbot_levels_page(await response.text())
            else:
                assert fichier is not None
                id_mapping = parse_mapping((await mapping.read()).decode("utf-8-sig"), mapping.filename) if mapping else None
                preview = parse_xp_import((await fichier.read()).decode("utf-8-sig"), fichier.filename, id_mapping)
        except (aiohttp.ClientError, asyncio.TimeoutError):
            await interaction.followup.send("Impossible de joindre DraftBot. Réessaie plus tard ou utilise un export CSV/JSON.", ephemeral=True)
            return
        except UnicodeDecodeError:
            await interaction.followup.send("Les fichiers doivent être encodés en UTF-8.", ephemeral=True)
            return
        except DraftBotImportError as error:
            await interaction.followup.send(f"Import refusé : {error}", ephemeral=True)
            return
        examples = "\n".join(
            f"<@{record.user_id}> — niveau **{record.level}**, **{record.xp} XP**" for record in preview.records[:10]
        )
        summary = f"{preview.source_rows} ligne(s) lues → **{len(preview.records)}** profil(s) à enregistrer."
        if preview.duplicates:
            summary += f" {preview.duplicates} doublon(s) fusionné(s)."
        if preview.mapped_rows:
            summary += f" {preview.mapped_rows} ligne(s) résolue(s) via le mapping."
        source = "page publique DraftBot" if url else "fichier importé"
        embed = discord.Embed(title="RYUKAI // PRÉVISUALISATION XP", description=f"Source : {source}\n{summary}", color=RYUKAI_RED)
        embed.add_field(name="Aperçu (10 premiers)", value=examples or "Aucun profil", inline=False)
        embed.set_footer(text="Aucune donnée n'est écrite avant la confirmation.")
        await interaction.followup.send(embed=embed, view=ImportXPView(interaction.user.id, interaction.guild_id, preview), ephemeral=True)

    async def cog_app_command_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError):
        if isinstance(error, app_commands.MissingPermissions):
            message = ("Les permissions **Gérer le serveur** et **Gérer les rôles** sont requises."
                       if interaction.command == self.role_palier else "Permission **Gérer le serveur** requise.")
        else:
            message = "Impossible de gérer les niveaux."
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Levels(bot))
