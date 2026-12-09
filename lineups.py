"""Read published lineup guides and match them to the reported board."""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field

from .catalogue import WEBSITE, Season, clean
from .catalogue_entries import (
    NameKey,
    Record,
    champion_name_and_form,
    champion_traits,
    equipment_recipe,
    matching_forms,
    name_key_for,
    normalize,
)
from .pool import catalogue_roster
from .season_rules import rules_for


@dataclass(frozen=True)
class LineupRecord(Record):
    roster: dict[str, str] = field(kw_only=True)
    carry_loadouts: dict[str, dict] = field(kw_only=True)


BOARD_ROWS = 4
BOARD_COLUMNS = 7
POSITION_FIELDS = ("location", "position", "hero_position", "pos")


def _position_numbers(value) -> tuple[int, int] | None:
    if isinstance(value, dict):
        row, column = value.get("row", value.get("y")), value.get("col", value.get("x"))
    elif isinstance(value, (list, tuple)) and len(value) == 2:
        row, column = value
    elif isinstance(value, str) and (parts := re.findall(r"\d+", value)) and len(parts) == 2:
        row, column = parts
    else:
        return None
    try:
        return int(row), int(column)
    except (TypeError, ValueError):
        return None


def board_positions(units: list[tuple[dict, dict]]) -> list[dict]:
    """Place guide units on the 4x7 board when the guide gives coordinates.

    The official guide does not document its coordinate base, so a guide whose
    coordinates never use 0 is read as 1-based. Guides with unreadable or
    out-of-range coordinates get no grid rather than a wrong one.
    """
    found = []
    for raw, unit in units:
        position = next((pos for field in POSITION_FIELDS if (pos := _position_numbers(raw.get(field)))), None)
        if position is None:
            return []
        found.append((position, unit))
    if not found:
        return []
    rows = [row for (row, _), _ in found]
    columns = [column for (_, column), _ in found]
    one_based = min(rows) >= 1 and min(columns) >= 1
    offset = 1 if one_based else 0
    board, taken = [], set()
    for (row, column), unit in found:
        row, column = row - offset, column - offset
        if not (0 <= row < BOARD_ROWS and 0 <= column < BOARD_COLUMNS) or (row, column) in taken:
            return []
        taken.add((row, column))
        board.append({**unit, "row": row, "col": column})
    return board


def lineup_detail(row: dict) -> dict:
    detail = row.get("detail")
    if isinstance(detail, str):
        try:
            detail = json.loads(detail)
        except json.JSONDecodeError:
            return {}
    return detail if isinstance(detail, dict) else {}


def lineup_records(
    rows: dict, heroes: dict, equipment: dict, season: Season, *, affiliations: dict | None = None,
) -> list[LineupRecord]:
    records = []
    aliases = rules_for(season).aliases
    roster = catalogue_roster(heroes)
    name_key = name_key_for(season)
    traits = champion_traits(roster, affiliations or {})
    names = [champion_name_and_form(row["name"])[0] for row in roster.values()]
    name_counts = Counter(map(name_key, names))
    forms = {
        hero_id: form
        for name in dict.fromkeys(names) if name_counts[name_key(name)] > 1
        for hero_id, form in matching_forms(name, "", roster, traits, name_key).items()
        if form
    }
    for lineup_id, row in rows.items():
        detail = lineup_detail(row)
        if not (name := clean(detail.get("line_name"))):
            continue
        positions = detail.get("hero_location")
        lineup_units: dict[str, str] = {}
        carries: dict[str, dict] = {}
        placed: list[tuple[dict, dict]] = []
        for unit in positions if isinstance(positions, list) else []:
            if not isinstance(unit, dict):
                continue
            hero_id = clean(unit.get("hero_id"))
            hero_name, suffix = champion_name_and_form(heroes.get(hero_id, {}).get("name"))
            if not hero_name:
                continue
            form = forms.get(hero_id, suffix)
            label = f"{form} {hero_name}" if form else hero_name
            if len(lineup_units) < 12:
                lineup_units[hero_id] = label
            unit_items = [
                clean(equipment[item_id]["name"])
                for part in clean(unit.get("equipment_id")).split(",")
                if (item_id := part.strip()) in equipment and equipment[item_id].get("name")
            ][:3]
            if len(placed) < 12:
                placed.append((unit, {
                    "hero": label, "carry": unit.get("is_carry_hero") is True, "items": unit_items,
                }))
            if unit.get("is_carry_hero") is True and hero_id not in carries and len(carries) < 5:
                items = [
                    clean(equipment[item_id]["name"])
                    for part in clean(unit.get("equipment_id")).split(",")
                    if (item_id := part.strip()) in equipment and equipment[item_id].get("name")
                ]
                carries[hero_id] = {"hero": hero_name, "items": items}
                if form:
                    carries[hero_id]["form"] = form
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
        carry_names = []
        for carry in carries.values():
            hero = carry["hero"]
            if form := carry.get("form"):
                carry_names.append(f"{form} {hero}")
            carry_names.extend((hero, *aliases.get(hero, ())))
        records.append(LineupRecord("lineup", name, season.urls["lineup"], {
            "reference_url": WEBSITE + "#/lineup",
            "published": clean(row.get("rel_time")),
            "author": clean(author.get("name")) if isinstance(author, dict) else "",
            "lineup_id": lineup_id,
            "units": list(dict.fromkeys(lineup_units.values())),
            "carries": list(carries.values()),
            "board": board_positions(placed),
            **strategy,
        }, tuple(dict.fromkeys(carry_names)), roster=lineup_units, carry_loadouts=carries))
    return records


def owned_lineup_units(board: dict, roster: dict, traits: dict, name_key: NameKey) -> dict[str, list[dict]]:
    owned: dict[str, list[dict]] = defaultdict(list)
    for location in ("board", "bench"):
        for member in board.get(location, ()):
            matches = matching_forms(member["name"], member.get("form", ""), roster, traits, name_key)
            if len(matches) == 1:
                owned[next(iter(matches))].append({**member, "location": location})
    for name in (*board.get("units", ()), *board.get("pairs", ())):
        matches = matching_forms(name, "", roster, traits, name_key)
        if len(matches) == 1:
            owned.setdefault(next(iter(matches)), [{}])
    targets = board.get("targets", ())
    if len(targets) == 1 and board.get("carry_items"):
        matches = matching_forms(targets[0], "", roster, traits, name_key)
        if len(matches) == 1:
            hero_id = next(iter(matches))
            members = owned.setdefault(hero_id, [{}])
            if len(members) == 1 and "equipment" not in members[0]:
                owned[hero_id] = [{**members[0], "equipment": board["carry_items"]}]
    return owned


def fit_carry_items(
    needed: list[str], worn: Iterable[str], items: Counter, components: Counter, recipes: dict, name_key: NameKey,
) -> dict:
    equipped = Counter(name_key(name) for name in worn)
    usable_items = items.copy()
    remaining_components = components.copy()
    fit: dict[str, list] = {"equipped_items": [], "ready_items": [], "craftable_items": [], "unconfirmed_items": []}
    for item in needed:
        key = name_key(item)
        if equipped[key] > 0:
            equipped[key] -= 1
            fit["equipped_items"].append(item)
        elif usable_items[key] > 0:
            usable_items[key] -= 1
            fit["ready_items"].append(item)
        else:
            recipe = recipes.get(key)
            required = Counter(name_key(part) for part in recipe or ())
            if required and required <= remaining_components:
                remaining_components.subtract(required)
                fit["craftable_items"].append({"item": item, "recipe": recipe})
            else:
                fit["unconfirmed_items"].append(item)
    return fit


def fit_lineups(
    records: list[LineupRecord], equipment: dict, board: dict, *, heroes: dict, affiliations: dict, name_key: NameKey,
) -> list[dict]:
    """Find published guides with concrete matches to the reported board."""
    roster = catalogue_roster(heroes)
    traits = champion_traits(roster, affiliations)
    owned = owned_lineup_units(board, roster, traits, name_key)
    items = Counter(name_key(name) for name in board.get("items", ()))
    components = Counter(name_key(name) for name in board.get("components", ()))
    target_ids = set()
    guide_queries = []
    for name in board.get("targets", ()):
        if matches := matching_forms(name, "", roster, traits, name_key):
            target_ids.update(matches)
        elif query := normalize(name):
            guide_queries.append(query)
    recipes = {
        name_key(row["name"]): recipe
        for row in equipment.values()
        if isinstance(row.get("name"), str) and (recipe := equipment_recipe(row, equipment))
    }
    ranked = []
    for record in records:
        matched_units = [label for hero_id, label in record.roster.items() if hero_id in owned]
        title = normalize(record.name)
        requested = bool(record.carry_loadouts.keys() & target_ids) or any(
            query == title or (len(query) > 1 and query in title) or (len(title) > 1 and title in query)
            for query in guide_queries
        )
        best_score = -1
        best_fit = None
        for hero_id, carry in record.carry_loadouts.items():
            carry_present = hero_id in owned
            members = owned.get(hero_id, [{}])
            # Use a fielded copy when there is one. Copies never pool their equipped items.
            fielded = [member for member in members if member.get("location") == "board"]
            for member in fielded or members:
                fit = fit_carry_items(carry["items"], member.get("equipment", ()), items, components, recipes, name_key)
                score = (
                    6 * carry_present + 4 * len(fit["equipped_items"])
                    + 3 * len(fit["ready_items"]) + 2 * len(fit["craftable_items"])
                )
                if score > best_score:
                    best_score = score
                    best_fit = {"carry": carry["hero"], "carry_in_hand": carry_present, **fit}
                    if "form" in carry:
                        best_fit["carry_form"] = carry["form"]
        score = max(0, best_score) + min(len(matched_units), 4) + 5 * requested
        if score:
            ranked.append((score, {
                **record.result(),
                "fit": {
                    "matching_units": matched_units,
                    "missing_units": [label for hero_id, label in record.roster.items() if hero_id not in owned],
                    "requested_lineup": requested,
                    **(best_fit or {}),
                },
            }))
    ranked.sort(key=lambda scored: scored[0], reverse=True)
    return [entry for _, entry in ranked[:2]]
