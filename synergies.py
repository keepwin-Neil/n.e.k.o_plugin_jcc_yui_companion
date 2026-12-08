"""Calculate trait breakpoints from the official roster and the known board."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

from .catalogue_entries import (
    NameKey,
    catalogue_cost,
    champion_name_and_form,
    champion_traits,
    matching_forms,
    name_key_for,
    reported_champion,
)
from .knowledge import WEBSITE, Season, clean, normalize, trait_details, trait_effect_index
from .pool import catalogue_roster
from .season_rules import UNVERIFIED_RULES, SeasonRules, rules_for

TABLES = ("herourl", "raceurl", "joburl")
MEMBER_LIMITS = {"board": 16, "bench": 12}
MEMBER_SCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": "string", "maxLength": 36},
        "stars": {"type": "integer", "minimum": 1, "maximum": 4},
        "form": {"type": "string", "description": "已确认的形态或客串羁绊，例如 K/DA 阿卡丽填 K/DA。"},
        "emblems": {
            "type": "array", "items": {"type": "string", "maxLength": 36}, "maxItems": 3,
            "description": "这名弈子已装备的纹章，未知时省略。",
        },
        "equipment": {
            "type": "array", "items": {"type": "string", "maxLength": 36}, "maxItems": 3,
            "description": "这名弈子已穿的成装、散件或纹章。每件写一次，重复装备分别填写。",
        },
        "equipment_complete": {
            "type": "boolean",
            "description": "确认已列出该弈子所有装备时填 true。确认是空装时同时填 equipment=[]。",
        },
    },
    "required": ["name"],
    "additionalProperties": False,
}


def clean_members(value: object, limit: int) -> tuple[dict, ...]:
    members = []
    for entry in value[:limit] if isinstance(value, list) else []:
        if isinstance(entry, str):
            entry = {"name": entry}
        if not isinstance(entry, dict):
            continue
        identity = reported_champion(clean(entry.get("name"))[:36], clean(entry.get("form"))[:36])
        if identity is None:
            continue
        name, form = identity
        if not normalize(name):
            continue
        member = {"name": name}
        stars = entry.get("stars")
        if type(stars) is int and 1 <= stars <= 4:
            member["stars"] = stars
        if form:
            member["form"] = form
        if isinstance(entry.get("emblems"), list):
            member["emblems"] = [name for value in entry["emblems"][:3] if (name := clean(value)[:36])]
        worn = entry.get("equipment")
        if isinstance(worn, list):
            member["equipment"] = [name for value in worn[:3] if (name := clean(value)[:36])]
            if len(worn) == len(member["equipment"]) and entry.get("equipment_complete") is True:
                member["equipment_complete"] = True
        members.append(member)
    return tuple(members)


def is_emblem(name: str) -> bool:
    return normalize(name).endswith("纹章")


def member_emblems(member: dict) -> dict[str, str]:
    names = [
        *member.get("emblems", ()),
        *(name for name in member.get("equipment", ()) if is_emblem(name)),
    ]
    return {normalize(name).removesuffix("纹章"): name for name in names}


@dataclass(frozen=True)
class Trait:
    name: str
    tiers: tuple[int, ...]
    by_stars: bool
    unique: bool
    effects: dict[int, str]

    def active_tier(self, count: int) -> int:
        return max((tier for tier in self.tiers if tier <= count), default=0)


@dataclass
class Unit:
    name: str
    stars: int | None
    low_traits: set[str]
    possible_traits: set[str]
    multi_slot: bool = False
    form: str = ""

    @property
    def label(self) -> str:
        return f"{self.form} {self.name}" if self.form else self.name


def hero_trait_ids(hero: dict, definitions: dict) -> set[str]:
    return set(re.findall(r"\d+", f"{hero.get('species', '')}|{hero.get('class', '')}")) & definitions.keys()


def resolve_unit(
    member: dict, roster: dict, forms: dict, traits: dict[str, Trait], emblems: dict, notes: list[str],
    *, name_key: NameKey, patch: SeasonRules,
) -> Unit | None:
    raw_name = member["name"]
    identity = reported_champion(raw_name, member.get("form", ""))
    if identity is None:
        notes.append(f"{raw_name}的名称和形态有冲突，请确认游戏内显示。")
        return None
    reported_name, reported_form = identity
    matches = matching_forms(reported_name, reported_form, roster, forms, name_key)
    if not matches:
        notes.append(f"官网弈子表暂未匹配到{raw_name}及所报形态。")
        return None
    first_id, first_form = next(iter(matches.items()))
    name, _ = champion_name_and_form(roster[first_id]["name"])
    form = normalize(reported_form)
    trait_sets = [hero_trait_ids(roster[hero_id], traits) for hero_id in matches]
    certain = set.intersection(*trait_sets)
    possible = set.union(*trait_sets)
    if certain != possible:
        notes.append(f"{name}的形态影响羁绊，请确认是哪一种。")

    if any(traits[key].name == patch.guest_trait for key in certain):
        guests = {key for key, trait in traits.items() if trait.name in patch.guest_traits}
        selected = {key for key in guests if normalize(traits[key].name) == form}
        if selected:
            certain.update(selected)
            possible.update(selected)
        else:
            possible.update(guests)
            notes.append(f"{name}的客串乐队需要确认。")

    for emblem_name, emblem in member_emblems(member).items():
        key = emblems.get(emblem_name)
        if key:
            certain.add(key)
            possible.add(key)
        else:
            notes.append(f"{name}的「{emblem}」纹章需要以游戏界面为准。")
    return Unit(
        name=name, stars=member.get("stars"), low_traits=certain, possible_traits=possible,
        multi_slot=any(traits[key].name in patch.multi_slot_traits for key in certain),
        form=first_form if len(matches) == 1 else "",
    )


def count_board(units: list[Unit], traits: dict[str, Trait]) -> tuple[Counter, Counter]:
    floor = Counter()
    ceiling = Counter()
    for unit in units:
        for key in unit.low_traits:
            floor[key] += (unit.stars or 1) if traits[key].by_stars else 1
        for key in unit.possible_traits:
            ceiling[key] += (unit.stars or 4) if traits[key].by_stars else 1
    return floor, ceiling


def tier_changes(before: Counter, after: Counter, traits: dict[str, Trait]) -> tuple[list[dict], list[dict]]:
    gains, losses = [], []
    for key in sorted(before.keys() | after.keys()):
        trait = traits[key]
        old_tier, new_tier = trait.active_tier(before[key]), trait.active_tier(after[key])
        if old_tier != new_tier:
            item = {"name": trait.name, "from": old_tier, "to": new_tier, "unique": trait.unique}
            if new_tier in trait.effects:
                item["new_effect"] = trait.effects[new_tier]
            if old_tier in trait.effects:
                item["previous_effect"] = trait.effects[old_tier]
            (gains if new_tier > old_tier else losses).append(item)
    return gains, losses


def suggest_changes(
    board: list[Unit], bench: list[Unit], floor: Counter, traits: dict[str, Trait],
    targets: set[str], open_slots: int | None, can_swap: bool,
) -> list[dict]:
    on_board = {unit.name for unit in board}
    candidates = []
    for incoming in bench:
        if incoming.name in on_board or incoming.multi_slot:
            continue
        outgoing_units = [unit for unit in board if can_swap and not open_slots and not unit.multi_slot]
        if open_slots != 0:
            outgoing_units.append(None)
        for outgoing in outgoing_units:
            preview = [unit for unit in board if unit is not outgoing] + [incoming]
            after, _ = count_board(preview, traits)
            gains, losses = tier_changes(floor, after, traits)
            if not gains:
                continue
            relevant = sum(normalize(item["name"]) in targets for item in gains)
            ordinary = sum(not item["unique"] for item in gains)
            # Prefer options that keep active tiers and existing upgraded units.
            rank = (
                not losses, relevant, ordinary, outgoing is None,
                -(outgoing.stars or 2) if outgoing else 0, len(gains) - len(losses),
            )
            candidates.append((rank, {
                "add": incoming.label, "remove": outgoing.label if outgoing else None,
                "add_stars": incoming.stars,
                "remove_stars": outgoing.stars if outgoing else None,
                "requires_open_slot": outgoing is None, "gains": gains, "losses": losses,
            }))
    candidates.sort(key=lambda candidate: candidate[0], reverse=True)
    options = []
    seen = set()
    for _, option in candidates:
        key = (option["add"], option["requires_open_slot"])
        if key not in seen:
            options.append(option)
            seen.add(key)
        if len(options) == 4:
            break
    return options


def analyze(season: Season, data: dict[str, dict], facts: dict) -> dict:
    patch = rules_for(season)
    name_key = name_key_for(season)
    definitions = data["raceurl"] | data["joburl"]
    effects = trait_effect_index(data.get("traiturl", {}))
    traits = {}
    for key, row in definitions.items():
        name = clean(row.get("name"))
        chunks = clean(row.get("numList")).split("|")
        tiers = tuple(sorted({int(value) for value in chunks if re.fullmatch(r"[1-9]\d?", value.strip())}))
        if name and tiers:
            details = trait_details(row, effects.get(key, {}))
            traits[key] = Trait(
                name, tiers, name in patch.star_count_traits and "总星级" in clean(row.get("prefix")), tiers == (1,),
                {entry["tier"]: entry["effect"] for entry in details["tier_effects"]},
            )
    roster = catalogue_roster(data["herourl"], require_cost=False)
    forms = champion_traits(roster, definitions)
    emblems = {
        normalize(clean(item.get("name"))).removesuffix("纹章"): str(item.get("fetterID"))
        for item in data.get("equipurl", {}).values()
        if str(item.get("fetterID")) in traits and clean(item.get("name")).endswith("纹章")
    }

    notes = []
    board_by_name = {}
    for member in facts.get("board", ()):
        if unit := resolve_unit(member, roster, forms, traits, emblems, notes, name_key=name_key, patch=patch):
            previous = board_by_name.get(unit.name)
            if previous is None:
                board_by_name[unit.name] = unit
            else:
                if previous.possible_traits != unit.possible_traits or previous.low_traits != unit.low_traits:
                    notes.append(f"场上有多个{unit.name}，形态或纹章差异需要以游戏羁绊栏为准。")
                    unit.low_traits &= previous.low_traits
                    unit.possible_traits |= previous.possible_traits
                    unit.form = ""
                    # Reuse the highest explicitly reported star level for the shared entry.
                    unit.stars = max(unit.stars or 0, previous.stars or 0) or None
                    board_by_name[unit.name] = unit
                elif (unit.stars or 0) > (previous.stars or 0):
                    board_by_name[unit.name] = unit
                if (previous.stars is None or unit.stars is None) and any(traits[key].by_stars for key in unit.possible_traits):
                    notes.append(f"{unit.name}有同名弈子且星级不全，星级总和请核对游戏羁绊栏。")
    board = list(board_by_name.values())
    board_notes = set(notes)
    bench = [
        unit for member in facts.get("bench", ())
        if (unit := resolve_unit(member, roster, forms, traits, emblems, notes, name_key=name_key, patch=patch))
    ]
    floor, ceiling = count_board(board, traits)
    target_names = {normalize(name).removesuffix("羁绊"): name for name in facts.get("trait_targets", ())}
    targets = set(target_names)
    visible = {
        key for key, trait in traits.items() if key in floor or key in ceiling or normalize(trait.name) in targets
    }
    viewed = []
    has_reported_board = "board" in facts
    for key in sorted(visible, key=lambda key: (
        normalize(traits[key].name) not in targets,
        not traits[key].active_tier(floor[key]), -floor[key], traits[key].name,
    )):
        trait = traits[key]
        target = next((tier for tier in trait.tiers if tier > floor[key]), None)
        entry = {
            "name": trait.name,
            "count": floor[key] if has_reported_board else None,
            "possible_count": ceiling[key] if has_reported_board else None,
            "count_basis": "星级总和" if trait.by_stars else "不同弈子",
            "active_tier": trait.active_tier(floor[key]) if has_reported_board else None,
            "possible_active_tier": trait.active_tier(ceiling[key]) if has_reported_board else None,
            "next_tier": target if has_reported_board else None,
            "missing": target - floor[key] if has_reported_board and target else None,
            "thresholds": list(trait.tiers),
            "active_effect": trait.effects.get(trait.active_tier(floor[key])) if has_reported_board else None,
            "next_effect": trait.effects.get(target) if has_reported_board else None,
        }
        if normalize(trait.name) in targets:
            entry["tier_effects"] = [{"tier": tier, "effect": effect} for tier, effect in trait.effects.items()]
        if normalize(trait.name) in targets or (target and target - floor[key] == 1 and not trait.unique):
            alternatives = {
                hero["name"]: catalogue_cost(hero)
                for hero in roster.values()
                if key in hero_trait_ids(hero, traits) and champion_name_and_form(hero["name"])[0] not in board_by_name
            }
            entry["other_members"] = [
                {"name": name, "cost": str(cost) if cost else ""}
                for name, cost in sorted(alternatives.items(), key=lambda item: (item[1], item[0]))[:10]
            ]
        viewed.append(entry)
    for item in viewed:
        if item["count"] != item["possible_count"] and item["count_basis"] == "星级总和":
            notes.append(f"{item['name']}按总星级计数。请补充未确认的星级或形态。")
    relevant = visible | {key for unit in bench for key in unit.possible_traits}
    unverified_specials = patch is UNVERIFIED_RULES and any(
        re.search(r"基于其总星级|占用[2-9二三四五]个弈子栏位|选择.{0,12}客串", clean(definitions[key].get("prefix")))
        for key in relevant
    )
    if unverified_specials:
        notes.append("这个版本的特殊羁绊计数还待核对，请以游戏羁绊栏为准。")
    full_board = facts.get("board_complete") is True
    exact_board = full_board and not board_notes and not unverified_specials and floor == ceiling
    options = []
    if has_reported_board and not unverified_specials:
        options = suggest_changes(board, bench, floor, traits, targets, facts.get("open_slots"), exact_board)
    level_options = []
    if exact_board and facts.get("open_slots") == 0 and facts.get("level_up_cost") and not notes:
        level_options = suggest_changes(board, bench, floor, traits, targets, 1, False)
    found_targets = {normalize(traits[key].name) for key in visible}
    return {
        "status": "ok" if viewed or options else "not_found",
        "source_url": WEBSITE + "#/synergy",
        "season": season.name, "version": season.version,
        "scope": "已报的上场阵容" if full_board else "已确认的上场弈子" if has_reported_board else "赛季羁绊资料",
        "has_uncertainty": (has_reported_board and not exact_board) or bool(notes),
        "unmatched_targets": [name for key, name in target_names.items() if key not in found_targets],
        "traits": viewed[:16], "bench_options": options, "level_options": level_options,
        "notes": list(dict.fromkeys(notes)),
    }
