"""Commandes RYUKAI : profils compétitifs et enregistrement des wars."""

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


MATCH_TYPES = [
    app_commands.Choice(name="War", value="war"),
    app_commands.Choice(name="Pub War", value="pub_war"),
    app_commands.Choice(name="1v1", value="duel"),
]
MATCH_LABELS = {"war": "War", "pub_war": "Pub War", "duel": "1v1"}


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
        button.disabled = True
        for child in self.children:
            if isinstance(child, discord.ui.Button) and child is not button:
                child.disabled = True
        await interaction.response.edit_message(
            content=f"✅ Import terminé : **{count}** profil(s) RYUKAI mis à jour.", view=self
        )

    @discord.ui.button(label="Annuler", style=discord.ButtonStyle.secondary, emoji="✖️")
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        for child in self.children:
            child.disabled = True
        await interaction.response.edit_message(content="Import annulé : aucune donnée n'a été modifiée.", view=self)


def member_ids_from_mentions(raw: str) -> list[int]:
    """Extrait les mentions ou IDs Discord séparés par des espaces/virgules."""
    return list(dict.fromkeys(int(value) for value in re.findall(r"\d{15,22}", raw)))


class WarProfiles(commands.Cog):
    """Regroupe les commandes RYUKAI sous /wars afin de garder les racines propres."""

    wars = app_commands.Group(
        name="wars",
        description="Profils RYUKAI et enregistrement des résultats de war.",
        guild_only=True,
    )

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @wars.command(name="profile", description="Affiche la carte RYUKAI d'un membre.")
    @app_commands.describe(membre="Membre dont tu veux voir la carte (optionnel)")
    async def profile(self, interaction: discord.Interaction, membre: discord.Member | None = None):
        target = membre or interaction.user
        profile = await db.get_ryukai_profile(target.id, interaction.guild_id)
        await interaction.response.defer()
        avatar_bytes = await target.display_avatar.replace(size=256, format="png").read()
        card = generate_ryukai_card_sync(avatar_bytes, target.display_name, profile)
        await interaction.followup.send(file=discord.File(card, filename="ryukai_profile.png"))

    @wars.command(name="config", description="[Staff] Configure les informations RYUKAI d'un membre.")
    @app_commands.describe(
        membre="Membre dont la carte doit être configurée",
        team="Ex. S, Alpha, RYUKAI",
        rank="Ex. Fighter, Leader",
        platform="Ex. PC / Console",
        region="Ex. FR, EU, NA",
    )
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.default_permissions(manage_guild=True)
    async def config(
        self,
        interaction: discord.Interaction,
        membre: discord.Member,
        team: str,
        rank: str,
        platform: str,
        region: str,
    ):
        values = (team, rank, platform, region)
        if any(not value.strip() or len(value) > 32 for value in values):
            await interaction.response.send_message(
                "Chaque champ doit contenir entre 1 et 32 caractères.", ephemeral=True
            )
            return
        await db.set_ryukai_profile(
            membre.id, interaction.guild_id,
            team.strip(), rank.strip(), platform.strip(), region.strip(),
        )
        await interaction.response.send_message(
            f"Carte RYUKAI de {membre.mention} mise à jour : "
            f"**{team.strip()} · {rank.strip()} · {platform.strip()} · {region.strip()}**.",
            ephemeral=True,
        )

    @wars.command(name="import-xp", description="[Staff] Prévisualise puis importe un export XP/niveaux DraftBot.")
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
                import_text = (await fichier.read()).decode("utf-8-sig")
                id_mapping = None
                if mapping:
                    id_mapping = parse_mapping((await mapping.read()).decode("utf-8-sig"), mapping.filename)
                preview = parse_xp_import(import_text, fichier.filename, id_mapping)
        except aiohttp.ClientError:
            await interaction.response.send_message("Impossible de joindre la page DraftBot. Réessaie plus tard ou utilise un export CSV/JSON.", ephemeral=True)
            return
        except UnicodeDecodeError:
            await interaction.response.send_message("Les fichiers doivent être encodés en UTF-8.", ephemeral=True)
            return
        except DraftBotImportError as error:
            await interaction.response.send_message(f"Import refusé : {error}", ephemeral=True)
            return
        examples = "\n".join(
            f"<@{record.user_id}> — niveau **{record.level}**, **{record.xp} XP**" for record in preview.records[:10]
        )
        summary = f"{preview.source_rows} ligne(s) lues → **{len(preview.records)}** profil(s) à enregistrer."
        if preview.duplicates:
            summary += f" {preview.duplicates} doublon(s) fusionné(s) avec les valeurs les plus élevées."
        if preview.mapped_rows:
            summary += f" {preview.mapped_rows} ligne(s) résolue(s) via le mapping."
        source = "page publique DraftBot" if url else "fichier importé"
        embed = discord.Embed(title="Prévisualisation import DraftBot", description=f"Source : {source}\n{summary}", color=0xE952B9)
        embed.add_field(name="Aperçu (10 premiers)", value=examples or "Aucun profil", inline=False)
        embed.set_footer(text="Aucune donnée n'est écrite avant la confirmation.")
        await interaction.response.send_message(embed=embed, view=ImportXPView(interaction.user.id, interaction.guild_id, preview), ephemeral=True)

    @wars.command(name="result", description="[Staff] Enregistre un résultat et crédite chaque participant.")
    @app_commands.describe(
        type="Catégorie du match",
        gagnants="Mentions ou IDs des gagnants, séparés par des espaces ou virgules",
        perdants="Mentions ou IDs des perdants, séparés par des espaces ou virgules",
        note="Contexte facultatif (adversaire, score, etc.)",
    )
    @app_commands.choices(type=MATCH_TYPES)
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.default_permissions(manage_guild=True)
    async def result(
        self,
        interaction: discord.Interaction,
        type: app_commands.Choice[str],
        gagnants: str,
        perdants: str,
        note: str = "",
    ):
        winner_ids = member_ids_from_mentions(gagnants)
        loser_ids = member_ids_from_mentions(perdants)
        if not winner_ids or not loser_ids:
            await interaction.response.send_message(
                "Indique au moins un gagnant et un perdant avec leurs mentions ou IDs Discord.",
                ephemeral=True,
            )
            return
        if set(winner_ids) & set(loser_ids):
            await interaction.response.send_message(
                "Un membre ne peut pas être à la fois gagnant et perdant.", ephemeral=True
            )
            return
        if type.value == "duel" and (len(winner_ids) != 1 or len(loser_ids) != 1):
            await interaction.response.send_message(
                "Un résultat **1v1** doit contenir exactement un gagnant et un perdant.", ephemeral=True
            )
            return

        guild = interaction.guild
        if guild is None:
            return
        unknown_ids = [member_id for member_id in winner_ids + loser_ids if guild.get_member(member_id) is None]
        if unknown_ids:
            listed = ", ".join(str(member_id) for member_id in unknown_ids)
            await interaction.response.send_message(
                f"Membre introuvable sur ce serveur : `{listed}`.", ephemeral=True
            )
            return

        result_id = await db.record_ryukai_result(
            guild.id, type.value, winner_ids, loser_ids, interaction.user.id, note.strip()[:300]
        )
        winner_mentions = " ".join(f"<@{member_id}>" for member_id in winner_ids)
        loser_mentions = " ".join(f"<@{member_id}>" for member_id in loser_ids)
        description = f"🏆 **Gagnants :** {winner_mentions}\n💢 **Défaites :** {loser_mentions}"
        if note.strip():
            description += f"\n📝 {note.strip()[:300]}"
        embed = discord.Embed(
            title=f"RYUKAI — {MATCH_LABELS[type.value]} enregistré",
            description=description,
            color=0xE952B9,
        )
        embed.set_footer(text=f"Résultat #{result_id} · enregistré par {interaction.user.display_name}")
        await interaction.response.send_message(embed=embed)

    async def cog_app_command_error(
        self, interaction: discord.Interaction, error: app_commands.AppCommandError
    ):
        if isinstance(error, app_commands.MissingPermissions):
            message = "Permission **Gérer le serveur** requise."
        else:
            message = "Impossible d'enregistrer ce résultat. Réessaie ou contacte un administrateur."
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(WarProfiles(bot))
