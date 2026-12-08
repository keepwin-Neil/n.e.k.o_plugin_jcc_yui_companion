"""Search and present champions, traits, equipment, augments, and lineups."""

from __future__ import annotations

import re
from collections.abc import Sequence

from .catalogue import WEBSITE, OfficialCatalogue, Season, clean
from .catalogue_entries import (
    AUGMENT_RARITY,
    CATEGORY_LABELS,
    Record,
    catalogue_cost,
    equipment_recipe,
    match_augments,
    name_key_for,
    normalize,
)
from .catalogue_entries import augment_name_key as augment_name_key
from .catalogue_entries import canonical_name as canonical_name
from .lineups import LineupRecord, fit_lineups, lineup_records
from .season_rules import rules_for

CATEGORY_RESOURCES = {
    "hero": ("herourl", "raceurl", "joburl"),
    "trait": ("raceurl", "joburl"),
    "equipment": ("equipurl",),
    "augment": ("hexurl",),
    "lineup": ("lineup", "herourl", "equipurl"),
}
TOOL_PARAMETERS = {
    "type": "object",
    "properties": {
        "category": {
            "type": "string",
            "enum": ["auto", "season", *CATEGORY_RESOURCES],
            "description": (
                "season 查当前常规赛季和版本。hero 查弈子，trait 查羁绊，equipment 查装备，"
                "augment 查强化符文，lineup 查官网阵容攻略和出装参考。名称可能同时属于几类时用 auto。"
            ),
        },
        "names": {
            "type": "array",
            "items": {"type": "string", "maxLength": 60},
            "maxItems": 4,
            "description": "每项填一个要查的名字，可填常用简称。查当前版本或浏览推荐阵容时可省略。",
        },
        "stars": {
            "type": "integer",
            "minimum": 1,
            "maximum": 4,
            "description": "查弈子时可指定星级，默认返回一星。",
        },
        "tier": {
            "type": "integer",
            "minimum": 1,
            "maximum": 99,
            "description": "查羁绊时可指定要看的档位，例如 3 心之钢填 3。",
        },
    },
    "additionalProperties": False,
}


def hero_records(rows: dict, affiliations: dict, season: Season, stars: int | None) -> list[Record]:
    records = []
    aliases = rules_for(season).aliases
    stars = stars or 1
    identification = f"{season.mode},{season.season_id},{season.version}"
    for hero_id, hero in rows.items():
        if not re.fullmatch(r"[1-4]\d+", hero_id):
            continue
        if hero_id[0] != str(stars) or str(hero.get("showHeroTag")) != "1" or str(hero.get("heroType")) != "0":
            continue
        if not (name := clean(hero.get("name"))):
            continue
        traits = [
            clean(affiliations[item_id]["name"])
            for item_id in f"{hero.get('species', '')}|{hero.get('class', '')}".split("|")
            if item_id in affiliations and affiliations[item_id].get("name")
        ]
        records.append(Record("hero", name, season.urls["herourl"], {
            "reference_url": f"{WEBSITE}#/heroDetail/{identification}/{hero_id[1:]}",
            "stars": stars,
            "cost": catalogue_cost(rows.get("1" + hero_id[1:], {})) or hero.get("price"),
            "traits": traits,
            "ability": clean(hero.get("skillName")),
            "effect": clean(hero.get("skillDesc"))[:550],
            "health": hero.get("initHP"),
            "starting_mana": hero.get("initMP"),
            "max_mana": hero.get("maxMP"),
        }, aliases.get(name, ())))
    return records


def trait_effect_index(rows: dict) -> dict[str, dict[int, str]]:
    effects: dict[str, dict[int, str]] = {}
    for row in rows.values():
        trait_id = clean(row.get("checkId"))
        tier = clean(row.get("num"))
        description = clean(row.get("realDesc"))
        if trait_id and tier.isdecimal() and description:
            effects.setdefault(trait_id, {})[int(tier)] = description
    return effects


TIER_MARKER = re.compile(r"(?<![【(（])[(（]([1-9]\d?)[)）]")


def split_tier_effects(description: str) -> dict[int, str]:
    starts = list(TIER_MARKER.finditer(description))
    effects = {}
    for index, marker in enumerate(starts):
        tier = int(marker[1])
        end = starts[index + 1].start() if index + 1 < len(starts) else len(description)
        if effect := description[marker.end():end].strip(" |"):
            effects.setdefault(tier, effect)
    return effects


def trait_details(row: dict, per_tier: dict[int, str]) -> dict:
    thresholds = [int(part) for part in clean(row.get("numList")).split("|") if part.isdecimal()]
    description = clean(row.get("prefix"))
    levels = clean(row.get("desc2"))
    parsed = split_tier_effects(description) | split_tier_effects(levels)
    entries = []
    for tier in thresholds:
        specific = per_tier.get(tier, "")
        marked = split_tier_effects(specific)
        if tier in marked and len(marked) == 1:
            effect = marked[tier]
        elif specific and not marked:
            effect = specific
        else:
            effect = parsed.get(tier, "")
        if not effect and len(thresholds) == 1:
            effect = levels or description
        if effect:
            entries.append({"tier": tier, "effect": effect[:520]})
    summary = TIER_MARKER.split(description, maxsplit=1)[0].strip(" |") if description else ""
    full = description if description == levels else f"{description} {levels}".strip()
    result = {
        "thresholds": " / ".join(str(tier) for tier in thresholds),
        "summary": summary[:500],
        "effect": full.replace("|", " / ")[:650],
        "tier_effects": entries,
    }
    if extra := [
        {"tier": tier, "effect": effect[:520]}
        for tier, effect in sorted(parsed.items()) if tier not in thresholds
    ]:
        result["additional_effects_in_description"] = extra
    return result


def reference_records(category: str, data: dict[str, dict], season: Season, stars: int | None,
                      requested_tier: int | None = None) -> Sequence[Record]:
    if category == "hero":
        return hero_records(data["herourl"], data["raceurl"] | data["joburl"], season, stars)
    if category == "lineup":
        affiliations = data.get("raceurl", {}) | data.get("joburl", {})
        return lineup_records(data["lineup"], data["herourl"], data["equipurl"], season, affiliations=affiliations)

    records = []
    aliases = rules_for(season).aliases if category == "equipment" else {}
    trait_index = trait_effect_index(data.get("traiturl", {})) if category == "trait" else {}
    website_section = {"trait": "synergy", "equipment": "quipment", "augment": "hex"}[category]
    for resource in CATEGORY_RESOURCES[category]:
        rows = data[resource]
        for row_id, row in rows.items():
            if not (name := clean(row.get("name"))):
                continue
            if category == "trait":
                facts = trait_details(row, trait_index.get(row_id, {}))
                if row_id in trait_index:
                    facts["tier_source_url"] = season.urls["traiturl"]
                if requested_tier is not None:
                    facts["requested_tier"] = requested_tier
                    tier_effects = facts["tier_effects"]
                    extra_effects = facts.get("additional_effects_in_description", [])
                    match = next((item for item in [*tier_effects, *extra_effects] if item["tier"] == requested_tier), None)
                    facts["requested_effect"] = match["effect"] if match else None
                    if match in extra_effects:
                        facts["requested_tier_note"] = "此效果列在官网说明，常规羁绊档位表未单列。"
            elif category == "equipment":
                facts = {
                    "equipment_type": clean(row.get("type")),
                    "stats": clean(row.get("basicDesc")),
                    "effect": clean(row.get("desc"))[:550],
                    "recipe": equipment_recipe(row, rows),
                }
            else:
                facts = {"rarity": AUGMENT_RARITY.get(str(row.get("level"))), "effect": clean(row.get("desc"))[:550]}
            records.append(Record(category, name, season.urls[resource], {
                "reference_url": WEBSITE + "#/" + website_section,
                **facts,
            }, aliases.get(name, ())))
    return records


class OfficialKnowledge(OfficialCatalogue):
    async def lookup(self, category: str, names: list[str], stars: int | None = None,
                     *, board: dict | None = None, tier: int | None = None) -> dict:
        if category == "season" or (category == "auto" and not names):
            _, _, result = await self.tables(())
            return result
        categories = tuple(CATEGORY_RESOURCES) if category == "auto" else (category,)
        resources = [resource for group in categories for resource in CATEGORY_RESOURCES[group]]
        if "trait" in categories:
            resources.append("traiturl")
        if "lineup" in categories:
            resources.extend(("raceurl", "joburl"))
        season, data, result = await self.tables(resources)
        if season is None:
            return result
        available = [
            group for group in categories
            if all(resource in data for resource in CATEGORY_RESOURCES[group])
        ]
        if not available:
            return {**result, "status": "unavailable", "message": "官网暂时无法提供这类资料。"}
        if len(available) != len(categories):
            result["unavailable_categories"] = [CATEGORY_LABELS[group] for group in categories if group not in available]

        records = [
            record for group in available for record in reference_records(group, data, season, stars, tier)
        ]
        if category == "lineup":
            result["basis"] = "金铲铲官网刊载的阵容攻略"
            if board is not None:
                options = fit_lineups(
                    [record for record in records if isinstance(record, LineupRecord)],
                    data["equipurl"], board, heroes=data["herourl"],
                    affiliations=data.get("raceurl", {}) | data.get("joburl", {}),
                    name_key=name_key_for(season),
                )
                return {**result, "options": options, "status": "ok" if options else "not_found"}
            if not names:
                entries = [record.result() for record in records[:3]]
                result["matches"] = [{"query": "", "entries": entries}]
                if not entries:
                    result["status"] = "not_found"
                return result

        matches = []
        for name in names:
            if category == "augment":
                entries = [record.result() for record in match_augments(name, records)[:3]]
                matches.append({"query": name, "entries": entries})
                continue
            query = normalize(name)
            ranked = sorted(
                ((record.score(query), record) for record in records),
                key=lambda item: item[0],
                reverse=True,
            )
            best = ranked[0][0] if ranked else 0
            selected = [record.result() for score, record in ranked if best and score == best]
            matches.append({"query": name, "entries": selected[:3]})
        result["matches"] = matches
        if not any(match["entries"] for match in matches):
            result["status"] = "not_found"
        return result
