"""Catalogue entry names, ranking, and shared item recipes."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from typing import Any

from .catalogue import Season, clean
from .season_rules import rules_for

CATEGORY_LABELS = {
    "hero": "弈子",
    "trait": "羁绊",
    "equipment": "装备",
    "augment": "强化符文",
    "lineup": "阵容攻略",
}
NameKey = Callable[[str], str]
CHAMPION_FORM_SUFFIX = re.compile(r"^(.+?)\s*[（(]([^()（）]+)[)）]$")


def normalize(value: str) -> str:
    text = unicodedata.normalize("NFKC", value).casefold().replace("潘朵拉", "潘多拉")
    return re.sub(r"[^a-z0-9\u3400-\u9fff]+", "", text)


def canonical_name(value: str, *, aliases: dict[str, str] | None = None) -> str:
    name = normalize(value)
    return aliases.get(name, name) if aliases else name


def name_key_for(season: Season | None) -> NameKey:
    aliases = {
        normalize(alias): normalize(name)
        for name, names in rules_for(season).aliases.items()
        for alias in names
    }
    return partial(canonical_name, aliases=aliases) if aliases else canonical_name


def champion_traits(roster: dict, affiliations: dict) -> dict[str, list[str]]:
    return {
        hero_id: [
            name for trait_id in f"{row.get('species', '')}|{row.get('class', '')}".split("|")
            if (name := clean(affiliations.get(trait_id, {}).get("name")))
        ]
        for hero_id, row in roster.items()
    }


def champion_name_and_form(value: object) -> tuple[str, str]:
    name = clean(value)
    if match := CHAMPION_FORM_SUFFIX.fullmatch(name):
        return match[1].strip(), match[2].strip()
    return name, ""


def reported_champion(value: object, form: object = "") -> tuple[str, str] | None:
    name, suffix = champion_name_and_form(value)
    form = clean(form)
    if not name or (suffix and form and normalize(suffix) != normalize(form)):
        return None
    return name, form or suffix


def matching_forms(name: str, form: str, roster: dict, traits: dict, name_key: NameKey) -> dict[str, str]:
    key_name = name_key(name)
    requested_form = normalize(form)
    names = {key: champion_name_and_form(row["name"]) for key, row in roster.items()}
    keys = [key for key, (base, _) in names.items() if name_key(base) == key_name]
    if len(keys) == 1:
        key = keys[0]
        suffix = names[key][1]
        return {key: suffix} if not (suffix and requested_form and normalize(suffix) != requested_form) else {}
    if keys:
        shared = set.intersection(*(set(traits[key]) for key in keys))
        matches = {}
        for key in keys:
            distinguishing_traits = [trait for trait in traits[key] if trait not in shared]
            suffix = names[key][1]
            labels = ([suffix] if suffix else []) + distinguishing_traits
            if not requested_form or any(normalize(label) == requested_form for label in labels):
                matches[key] = labels[0] if labels else ""
        return matches
    return {
        key: suffix or label
        for key, (base, suffix) in names.items()
        for label in ([suffix] if suffix else []) + traits[key]
        if key_name in (normalize(label + base), normalize(base + label))
        and (not requested_form or requested_form == normalize(label))
    }


def catalogue_cost(row: dict) -> int:
    """Read the catalogue's cost tier from a one-star row."""
    # S20 19.19.1 lists 娑娜, 洛, 纳什男爵 and 史密奇 with sellPrice=7 and price=5.
    # Use the catalogue tier here. A player's observed shop price is handled separately.
    for field in ("sellPrice", "price"):
        value = clean(row.get(field))
        if value.isdecimal() and 1 <= int(value) <= 10:
            return int(value)
    return 0


AUGMENT_RARITY = {"1": "银色", "2": "金色", "3": "棱彩"}
SPOKEN_AUGMENT_TIERS = {"1": "i", "一": "i", "2": "ii", "二": "ii", "3": "iii", "三": "iii"}


def augment_name_key(value: str) -> str:
    name = unicodedata.normalize("NFKC", value).casefold().strip()
    suffix = re.search(r"(?:\s*(?:\+|加号))+$", name)
    plus = "+" * (suffix[0].count("+") + suffix[0].count("加号")) if suffix else ""
    base = normalize(name[:suffix.start()] if suffix else name)
    if base and base[-1] in SPOKEN_AUGMENT_TIERS:
        base = base[:-1] + SPOKEN_AUGMENT_TIERS[base[-1]]
    return base + plus


@dataclass(frozen=True)
class Record:
    category: str
    name: str
    source_url: str
    facts: dict[str, Any]
    aliases: tuple[str, ...] = ()

    def score(self, query: str) -> int:
        name = normalize(self.name)
        aliases = [normalize(alias) for alias in self.aliases]
        if query == name:
            return 4
        if query in aliases:
            return 3
        if any(len(term) > 1 and term in query for term in (name, *aliases)):
            return 2
        if len(query) > 1 and any(query in term for term in (name, *aliases)):
            return 1
        return 0

    def result(self) -> dict:
        return {
            "type": CATEGORY_LABELS[self.category],
            "name": self.name,
            "source_url": self.source_url,
            **self.facts,
        }


def match_augments(name: str, records: list[Record], rarity: str | None = None) -> list[Record]:
    query = augment_name_key(name)
    if not query:
        return []
    available = [(augment_name_key(row.name), row) for row in records if not rarity or row.facts.get("rarity") == rarity]
    exact = [row for key, row in available if key == query]
    if exact or query.endswith("+") or re.search(r"[\u3400-\u9fff]i{1,3}$", query):
        return exact
    variants = [row for key, row in available if key.rstrip("+") == query]
    return variants or [row for key, row in available if len(query) > 1 and query in key]


def equipment_recipe(item: dict, rows: dict) -> list[str]:
    parts = [
        clean(rows[item_id]["name"])
        for item_id in (str(item.get("synthesis1")), str(item.get("synthesis2")))
        if item_id in rows and rows[item_id].get("name")
    ]
    return parts if len(parts) == 2 else []
