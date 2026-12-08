"""Read published lineup guides and match them to the reported board."""

from __future__ import annotations

import json
from collections import Counter

from .catalogue import WEBSITE, Season, clean
from .catalogue_entries import NameKey, Record, canonical_name, equipment_recipe, normalize
from .season_rules import rules_for


def lineup_detail(row: dict) -> dict:
    detail = row.get("detail")
    if isinstance(detail, str):
        try:
            detail = json.loads(detail)
        except json.JSONDecodeError:
            return {}
    return detail if isinstance(detail, dict) else {}


def lineup_records(rows: dict, heroes: dict, equipment: dict, season: Season) -> list[Record]:
    records = []
    aliases = rules_for(season).aliases
    for lineup_id, row in rows.items():
        detail = lineup_detail(row)
        if not (name := clean(detail.get("line_name"))):
            continue
        roster = detail.get("hero_location")
        lineup_units = []
        carries = []
        for unit in roster if isinstance(roster, list) else []:
            if not isinstance(unit, dict):
                continue
            hero = heroes.get(str(unit.get("hero_id")), {})
            if not (hero_name := clean(hero.get("name"))):
                continue
            lineup_units.append(hero_name)
            if unit.get("is_carry_hero") is True:
                items = [
                    clean(equipment[item_id]["name"])
                    for item_id in clean(unit.get("equipment_id")).split(",")
                    if item_id in equipment and equipment[item_id].get("name")
                ]
                carries.append({"hero": hero_name, "items": items})
        author = row.get("lineupauthor_data")
        strategy = {
            label: clean(detail.get(field))[:240]
            for label, field in (
                ("early_game", "early_info"),
                ("leveling", "d_time"),
                ("positioning", "location_info"),
                ("augments", "hex_info"),
            )
            if detail.get(field)
        }
        records.append(Record("lineup", name, season.urls["lineup"], {
            "reference_url": WEBSITE + "#/lineup",
            "published": clean(row.get("rel_time")),
            "author": clean(author.get("name")) if isinstance(author, dict) else "",
            "lineup_id": lineup_id,
            "units": list(dict.fromkeys(lineup_units))[:12],
            "carries": carries[:5],
            **strategy,
        }, tuple(carry["hero"] for carry in carries) + tuple(
            alias for carry in carries for alias in aliases.get(carry["hero"], ())
        )))
    return records


def fit_lineups(records: list[Record], equipment: dict, board: dict, *, name_key: NameKey = canonical_name) -> list[dict]:
    """Find published guides with concrete matches to the reported board."""
    units = {name_key(name) for name in board.get("units", ())}
    units.update(name_key(name) for name in board.get("pairs", ()))
    for location in ("board", "bench"):
        units.update(name_key(member["name"]) for member in board.get(location, ()))
    items = Counter(name_key(name) for name in board.get("items", ()))
    components = Counter(name_key(name) for name in board.get("components", ()))
    targets = [normalize(name) for name in board.get("targets", ())]
    recipes = {
        name_key(row["name"]): recipe
        for row in equipment.values()
        if isinstance(row.get("name"), str) and (recipe := equipment_recipe(row, equipment))
    }
    ranked = []
    for record in records:
        matched_units = [name for name in record.facts["units"] if name_key(name) in units]
        requested = any(record.score(target) for target in targets)
        best_score = -1
        best_fit = None
        for carry in record.facts["carries"]:
            name = carry["hero"]
            carry_present = name_key(name) in units
            usable_items = items.copy()
            remaining_components = components.copy()
            ready = []
            craftable = []
            unconfirmed = []
            for item in carry["items"]:
                key = name_key(item)
                if usable_items[key] > 0:
                    usable_items[key] -= 1
                    ready.append(item)
                    continue
                recipe = recipes.get(key)
                required = Counter(name_key(part) for part in recipe or ())
                if required and all(remaining_components[part] >= count for part, count in required.items()):
                    remaining_components.subtract(required)
                    craftable.append({"item": item, "recipe": recipe})
                else:
                    unconfirmed.append(item)
            score = 6 * carry_present + 3 * len(ready) + 2 * len(craftable)
            if score > best_score:
                best_score = score
                best_fit = {
                    "carry": name,
                    "carry_in_hand": carry_present,
                    "ready_items": ready,
                    "craftable_items": craftable,
                    "unconfirmed_items": unconfirmed,
                }
        score = max(0, best_score) + min(len(matched_units), 4) + 5 * requested
        if score:
            ranked.append((score, {
                **record.result(),
                "fit": {
                    "matching_units": matched_units,
                    "requested_lineup": requested,
                    **(best_fit or {}),
                },
            }))
    ranked.sort(key=lambda scored: scored[0], reverse=True)
    return [entry for _, entry in ranked[:2]]
