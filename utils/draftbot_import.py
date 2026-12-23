"""Validation des exports d'XP importés depuis DraftBot.

DraftBot ne propose pas d'API publique dont ce bot puisse dépendre. Ce module
traite donc uniquement les fichiers fournis par un administrateur : CSV ou JSON.
Le format canonique est ``discord_id,xp,level``. Un fichier de correspondance
``draftbot_id,discord_id`` permet d'importer un export utilisant un identifiant
interne DraftBot.
"""

from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Any
from decimal import Decimal

from utils.level_curve import MAX_XP, level_from_xp


class DraftBotImportError(ValueError):
    """Le fichier ne peut pas être importé sans risque."""


@dataclass(frozen=True)
class XPRecord:
    user_id: int
    xp: int
    level: int


@dataclass(frozen=True)
class ImportPreview:
    records: list[XPRecord]
    source_rows: int
    duplicates: int
    mapped_rows: int


def _draftbot_number(value: str) -> int:
    """Convertit les nombres français rendus par la page publique (ex. 303,3 k)."""
    normalised = "".join(value.split()).lower().replace(",", ".")
    multiplier = 1
    if normalised.endswith("k"):
        normalised, multiplier = normalised[:-1], 1_000
    elif normalised.endswith("m"):
        normalised, multiplier = normalised[:-1], 1_000_000
    try:
        number = int(Decimal(normalised) * multiplier)
        if number > MAX_XP:
            raise DraftBotImportError("Le total XP dépasse la limite de stockage.")
        return number
    except ValueError as error:
        raise DraftBotImportError("Une valeur XP de la page DraftBot est invalide.") from error


class _DraftBotLevelsParser(HTMLParser):
    """Extrait les blocs de membre du HTML public, sans API DraftBot non documentée."""

    def __init__(self):
        super().__init__()
        self.stack: list[dict[str, Any]] = []
        self.members: list[tuple[int, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]):
        if tag in {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}:
            return
        identifier = next((value for _, value in attrs if value and re.fullmatch(r"\d{15,22}", value)), None)
        node = {"tag": tag, "id": int(identifier) if identifier else None, "text": []}
        self.stack.append(node)

    def handle_data(self, data: str):
        for node in self.stack:
            node["text"].append(data)

    def handle_endtag(self, tag: str):
        if not self.stack or self.stack[-1]["tag"] != tag:
            return
        node = self.stack.pop()
        if node["id"] is not None:
            self.members.append((node["id"], "|".join(t.strip() for t in node["text"] if t.strip())))


def parse_draftbot_levels_page(html: str) -> ImportPreview:
    """Transforme une page publique ``draftbot.fr/levels/<guild_id>`` en profils XP."""
    parser = _DraftBotLevelsParser()
    parser.feed(html)
    records: dict[int, XPRecord] = {}
    # Le bloc rendu contient notamment « niveau », « XP total », « XP actuel »
    # et « prochain ». On ne retient que le niveau et le total, scellés dans le
    # même élément que l'ID Discord public.
    # Garder les frontières HTML : le rang, le niveau et le total peuvent être
    # trois nombres adjacents. Les espaces internes au total séparent les milliers.
    number = r"\d+(?:[ \u00a0\u202f]\d{3})*(?:[.,]\d+)?(?:\s*[kKmM])?"
    pattern = re.compile(rf"(?:^|\|)(\d{{1,4}})\|({number})(?:\s+|\|)Total\b", re.I)
    inline = re.compile(r"(?:^|[\s|])(\d{1,4})\s+(\d+(?:[.,]\d+)?(?:\s*[kKmM])?)\s+Total\b", re.I)
    for user_id, text in parser.members:
        match = pattern.search(text) or inline.search(text)
        if not match:
            continue
        records[user_id] = XPRecord(user_id, _draftbot_number(match.group(2)), int(match.group(1)))
    if not records:
        raise DraftBotImportError("La page ne contient aucun profil DraftBot lisible. Son format a peut-être changé.")
    return ImportPreview(list(records.values()), len(records), 0, 0)


def _normalise_keys(row: dict[str, Any]) -> dict[str, Any]:
    return {str(key).strip().lower(): value for key, value in row.items() if key is not None}


def _read_rows(text: str, filename: str) -> list[dict[str, Any]]:
    if filename.lower().endswith(".json") or text.lstrip().startswith(("[", "{")):
        try:
            data = json.loads(text)
        except json.JSONDecodeError as error:
            raise DraftBotImportError(f"JSON invalide : {error.msg}.") from error
        if isinstance(data, dict):
            for key in ("members", "users", "data", "results"):
                if isinstance(data.get(key), list):
                    data = data[key]
                    break
        if not isinstance(data, list) or not all(isinstance(row, dict) for row in data):
            raise DraftBotImportError("Le JSON doit être une liste d'objets (ou contenir members, users, data ou results).")
        return [_normalise_keys(row) for row in data]
    try:
        rows = list(csv.DictReader(io.StringIO(text)))
    except csv.Error as error:
        raise DraftBotImportError("CSV invalide.") from error
    if not rows or not rows[0]:
        raise DraftBotImportError("Le CSV est vide ou ne possède pas d'en-têtes.")
    return [_normalise_keys(row) for row in rows]


def _as_id(value: Any, label: str) -> int:
    try:
        parsed = int(str(value).strip())
    except (TypeError, ValueError) as error:
        raise DraftBotImportError(f"{label} doit être un identifiant Discord numérique.") from error
    if not 15 <= len(str(parsed)) <= 22:
        raise DraftBotImportError(f"{label} n'est pas un identifiant Discord valide.")
    return parsed


def _as_non_negative(value: Any, label: str, row_number: int) -> int:
    if value in (None, ""):
        return 0
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError) as error:
        raise DraftBotImportError(f"Ligne {row_number} : {label} doit être un entier.") from error
    if number > MAX_XP:
        raise DraftBotImportError(f"Ligne {row_number} : {label} dépasse la limite de stockage.")
    if number < 0:
        raise DraftBotImportError(f"Ligne {row_number} : {label} ne peut pas être négatif.")
    return number


def parse_mapping(text: str, filename: str) -> dict[str, int]:
    """Lit une correspondance externe -> Discord, en refusant les ambiguïtés."""
    mapping: dict[str, int] = {}
    for index, row in enumerate(_read_rows(text, filename), 2):
        external_id = row.get("draftbot_id") or row.get("source_id") or row.get("id")
        discord_id = row.get("discord_id") or row.get("discord_user_id")
        if external_id in (None, "") or discord_id in (None, ""):
            raise DraftBotImportError(f"Ligne {index} du mapping : colonnes draftbot_id et discord_id requises.")
        key = str(external_id).strip()
        resolved = _as_id(discord_id, f"Ligne {index} du mapping : discord_id")
        if key in mapping and mapping[key] != resolved:
            raise DraftBotImportError(f"Ligne {index} du mapping : une même source pointe vers deux membres.")
        mapping[key] = resolved
    return mapping


def parse_xp_import(text: str, filename: str, mapping: dict[str, int] | None = None) -> ImportPreview:
    rows = _read_rows(text, filename)
    if not rows:
        raise DraftBotImportError("Le fichier ne contient aucune ligne.")
    if len(rows) > 10_000:
        raise DraftBotImportError("Le fichier dépasse la limite de 10 000 lignes.")
    merged: dict[int, XPRecord] = {}
    explicit_levels: dict[int, int] = {}
    mapped_rows = duplicates = 0
    for index, row in enumerate(rows, 2):
        discord_value = row.get("discord_id") or row.get("discord_user_id")
        external_id = row.get("draftbot_id") or row.get("source_id")
        if discord_value not in (None, ""):
            user_id = _as_id(discord_value, f"Ligne {index} : discord_id")
        elif external_id not in (None, "") and mapping and str(external_id).strip() in mapping:
            user_id = mapping[str(external_id).strip()]
            mapped_rows += 1
        else:
            raise DraftBotImportError(
                f"Ligne {index} : discord_id absent. Fournis un fichier de mapping draftbot_id,discord_id."
            )
        xp = _as_non_negative(row.get("xp", row.get("experience")), "xp", index)
        source_level = row.get("level", row.get("niveau"))
        if source_level not in (None, ""):
            level = _as_non_negative(source_level, "level", index)
            explicit_levels[user_id] = max(level, explicit_levels.get(user_id, 0))
        if "xp" not in row and "experience" not in row and "level" not in row and "niveau" not in row:
            raise DraftBotImportError(f"Ligne {index} : colonne xp/experience ou level/niveau requise.")
        current = merged.get(user_id)
        if current:
            duplicates += 1
            # Un export répété ne doit jamais faire régresser un profil.
            xp = max(current.xp, xp)
        merged[user_id] = XPRecord(user_id, xp, explicit_levels.get(user_id, level_from_xp(xp)))
    return ImportPreview(list(merged.values()), len(rows), duplicates, mapped_rows)
