"""Catalogue browsing and shared advice for the tactics panel and the chat tool.

Every function here reads one season's official tables plus the facts the player has
confirmed. Scores are estimates built from the official effect text, the same-version
official lineup guides and the reported board. They are not win-rate statistics.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

from .augments import EFFECT_TAGS, TEAM_SKILL_CRIT, existing_skill_crit, rate_option, resolve_option
from .catalogue_entries import (
    NameKey,
    champion_name_and_form,
    champion_traits,
    equipment_recipe,
    matching_forms,
    name_key_for,
)
from .equipment_rules import (
    BASIC,
    FRONTLINE,
    NORMAL,
    Champion,
    Item,
    champion_profile,
    equipment_fit,
    find_item,
    gear_items,
    loadouts,
    occupied_slots,
    suggestion,
)
from .knowledge import Season, clean, hero_records, normalize, reference_records
from .lineups import LineupRecord, fit_lineups, lineup_detail, lineup_records
from .pool import catalogue_roster
from .season_rules import rules_for
from .synergies import MEMBER_SCHEMA, clean_members, hero_trait_ids
from .synergies import TABLES as SYNERGY_TABLES
from .synergies import analyze as analyze_synergies

TOPICS = ("library", "craft", "loadout", "strength", "augments", "matchup", "emblems", "needs", "carousel", "stars")
LIBRARY_CATEGORIES = ("hero", "trait", "equipment", "augment")
STRENGTH_KINDS = ("equipment", "augment")
SCORE_BASIS = "按官网图鉴效果、同版本官网阵容攻略和已确认的局面估算，不是对局胜率统计。"
LIBRARY_LIMIT = 240
LIST_LIMIT = 12
OPPONENT_LIMIT = 12

TOPIC_TABLES = {
    "library": {
        "hero": ("herourl", "raceurl", "joburl"),
        "trait": ("raceurl", "joburl", "traiturl"),
        "equipment": ("equipurl",),
        "augment": ("hexurl",),
    },
    "craft": ("herourl", "equipurl", "raceurl", "joburl", "lineup"),
    "loadout": ("herourl", "equipurl", "raceurl", "joburl", "lineup"),
    "strength": ("herourl", "equipurl", "raceurl", "joburl", "lineup", "hexurl"),
    "augments": ("herourl", "equipurl", "raceurl", "joburl", "lineup", "hexurl", "traiturl"),
    "matchup": ("herourl", "equipurl", "raceurl", "joburl", "lineup", "traiturl"),
    "emblems": ("herourl", "equipurl", "raceurl", "joburl", "lineup", "traiturl"),
    "needs": ("herourl", "equipurl", "raceurl", "joburl", "lineup", "traiturl"),
    "carousel": ("herourl", "equipurl", "raceurl", "joburl", "lineup", "traiturl"),
    "stars": ("herourl", "raceurl", "joburl"),
}
REQUIRED_TABLES = {
    "craft": ("herourl", "equipurl"),
    "loadout": ("herourl", "equipurl"),
    "strength": ("equipurl",),
    "augments": ("hexurl",),
    "matchup": ("herourl", "equipurl", "raceurl", "joburl"),
    "emblems": ("herourl", "equipurl", "raceurl", "joburl"),
    "needs": ("herourl", "equipurl", "raceurl", "joburl"),
    "carousel": ("herourl", "equipurl", "raceurl", "joburl"),
    "stars": ("herourl",),
}

SUSTAIN = re.compile(r"【治疗】|治疗[^。]{0,16}生命值|回复[^。]{0,12}生命值|全能吸血|护盾")
OPPONENT_SCHEMA = {
    "type": "array",
    "maxItems": OPPONENT_LIMIT,
    "items": {
        **MEMBER_SCHEMA,
        "properties": {key: MEMBER_SCHEMA["properties"][key] for key in ("name", "stars", "form", "equipment")},
    },
    "description": "matchup 用。已确认属于这名对手的棋子，可带星级和已穿装备。看不清的不要猜。",
}
TOOL_PARAMETERS = {
    "type": "object",
    "properties": {
        "topic": {
            "type": "string",
            "enum": list(TOPICS),
            "description": (
                "library 浏览某类资料的完整清单。craft 按手里散件列出能合什么、合给谁、先合哪件。"
                "loadout 给已穿装备打适配分并指出可换的。strength 给装备或强化打强度分。"
                "augments 看已选强化和候选的搭配。matchup 分析对手阵容并给针对装备。"
                "emblems 看补哪个纹章能开下一档羁绊、该给谁。needs 看阵容当前缺什么。"
                "carousel 按阵容推算选秀该抢哪个弈子和装备。stars 查弈子一到四星的数值，champion 填弈子名。"
            ),
        },
        "category": {
            "type": "string", "enum": list(LIBRARY_CATEGORIES),
            "description": "library 用：hero 弈子、trait 羁绊、equipment 装备、augment 强化。",
        },
        "cost": {"type": "integer", "minimum": 1, "maximum": 10, "description": "library 查弈子时可按费用筛选。"},
        "kind": {
            "type": "string", "enum": list(STRENGTH_KINDS),
            "description": "strength 用：equipment 装备，augment 强化。",
        },
        "names": {
            "type": "array", "items": {"type": "string", "maxLength": 60}, "maxItems": 6,
            "description": "strength 或 augments 要比较的装备或强化名称。augments 填当前三选一的候选。",
        },
        "champion": {
            "type": "string", "maxLength": 36,
            "description": "strength 查装备时按这名弈子的技能算适配分；stars 填要查星级数值的弈子。",
        },
        "opponent": OPPONENT_SCHEMA,
        "carousel": {
            "type": "array", "maxItems": 10,
            "items": {
                "type": "object",
                "properties": {
                    "champion": {"type": "string", "maxLength": 36},
                    "item": {"type": "string", "maxLength": 36},
                },
                "additionalProperties": False,
            },
            "description": "carousel 用。选秀转盘上看清的弈子和它带的装备，每格一项。没看清时省略，只给优先拿什么散件。",
        },
        "use_match": {
            "type": "boolean",
            "description": "默认 true，沿用本局已确认的阵容、装备和散件。独立假设时填 false。",
        },
    },
    "required": ["topic"],
    "additionalProperties": False,
}


def clean_request(raw: object) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    request: dict = {"topic": raw.get("topic") if raw.get("topic") in TOPICS else ""}
    if raw.get("category") in LIBRARY_CATEGORIES:
        request["category"] = raw["category"]
    if type(raw.get("cost")) is int and 1 <= raw["cost"] <= 10:
        request["cost"] = raw["cost"]
    if raw.get("kind") in STRENGTH_KINDS:
        request["kind"] = raw["kind"]
    if isinstance(raw.get("names"), list):
        names = [clean(name)[:60] for name in raw["names"][:6] if isinstance(name, str) and normalize(name)]
        if names:
            request["names"] = list(dict.fromkeys(names))
    if isinstance(raw.get("champion"), str) and normalize(champion := clean(raw["champion"])[:36]):
        request["champion"] = champion
    if isinstance(raw.get("carousel"), list):
        slots = []
        for slot in raw["carousel"][:10]:
            if not isinstance(slot, dict):
                continue
            entry = {key: clean(slot[key])[:36] for key in ("champion", "item")
                     if isinstance(slot.get(key), str) and normalize(slot[key])}
            if entry:
                slots.append(entry)
        if slots:
            request["carousel"] = slots
    if isinstance(raw.get("opponent"), list):
        request["opponent"] = list(clean_members(raw["opponent"], OPPONENT_LIMIT))
    return request


def tables_for(request: dict) -> tuple[str, ...]:
    topic = request["topic"]
    if topic == "library":
        return TOPIC_TABLES["library"][request.get("category", "equipment")]
    return TOPIC_TABLES[topic]


def required_tables(request: dict) -> tuple[str, ...]:
    if request["topic"] == "library":
        return tuple(table for table in tables_for(request) if table != "traiturl")
    return REQUIRED_TABLES[request["topic"]]


def rating(score: int | float) -> int:
    """Map a rule score (roughly -15..+20) onto 0-100."""
    return max(0, min(100, round(50 + 5 * score)))


def grade(value: int) -> str:
    if value >= 80:
        return "很合适"
    if value >= 60:
        return "合适"
    if value >= 40:
        return "一般"
    return "不太合适"


@dataclass(frozen=True)
class Context:
    season: Season
    data: dict
    name_key: NameKey
    items: dict[str, Item]
    names: dict[str, list[Item]]
    roster: dict
    forms: dict
    guides: dict
    mana_items: frozenset[str]

    def item(self, name: str) -> Item | None:
        return find_item(name, self.names, self.name_key)

    def score(self, champion: Champion, item: Item, worn: list[str], inventory: Counter, components: Counter,
              utility: set[str], crit: str) -> tuple[int, dict]:
        return suggestion(
            champion, item, self.names, worn, inventory, components, utility, crit,
            name_key=self.name_key, mana_items=self.mana_items,
        )

    def profile(self, member: dict, location: str) -> Champion | None:
        matches = matching_forms(member["name"], member.get("form", ""), self.roster, self.forms, self.name_key)
        if len(matches) != 1:
            return None
        hero_id, form = next(iter(matches.items()))
        return champion_profile(
            hero_id, self.roster[hero_id], form, location, member, self.guides.get(hero_id, []), "",
            name_key=self.name_key,
        )

    def profiles(self, facts: dict, locations: tuple[str, ...] = ("board", "bench")) -> tuple[list[Champion], list[str]]:
        champions, unmatched = [], []
        for location in locations:
            for member in facts.get(location, ()):
                if champion := self.profile(member, location):
                    champions.append(champion)
                else:
                    unmatched.append(member["name"])
        return champions, unmatched


def build_context(season: Season, data: dict) -> Context:
    name_key = name_key_for(season)
    items, names = gear_items(data.get("equipurl", {}), name_key)
    roster = catalogue_roster(data.get("herourl", {}))
    return Context(
        season, data, name_key, items, names, roster,
        champion_traits(roster, data.get("raceurl", {}) | data.get("joburl", {})),
        loadouts(data.get("lineup", {}), items), rules_for(season).mana_items,
    )


def inventory_of(ctx: Context, facts: dict) -> tuple[Counter, Counter]:
    inventory = Counter(item.name for name in facts.get("items", ()) if (item := ctx.item(name)))
    components = Counter(
        item.name for name in facts.get("components", ()) if (item := ctx.item(name)) and item.kind == BASIC
    )
    return inventory, components


def board_utility(ctx: Context, champions: list[Champion], skip: Champion | None = None) -> set[str]:
    return {
        flag for champion in champions if champion.location == "board" and champion is not skip
        for name in champion.worn if (item := ctx.item(name)) for flag in item.utility
    }


def crit_source(ctx: Context, facts: dict) -> str:
    picks = facts.get("augment_picks", ())
    if not picks or "hexurl" not in ctx.data:
        return ""
    records = reference_records("augment", ctx.data, ctx.season, None)
    return existing_skill_crit([resolve_option({"name": name}, records, False) for name in picks], [], {})


def health_pressure(facts: dict) -> bool:
    health = facts.get("health")
    stage = int(facts["round"].split("-", 1)[0]) if re.fullmatch(r"\d-\d", str(facts.get("round", ""))) else 0
    return health is not None and (health <= 30 or (stage >= 4 and health <= 40))


# ---------------------------------------------------------------- library


def library(season: Season, data: dict, request: dict) -> dict:
    """List every entry of one category for the panel library, without long effect text."""
    category = request.get("category", "equipment")
    entries: list[dict] = []
    if category == "hero":
        for record in hero_records(data["herourl"], data["raceurl"] | data["joburl"], season, 1):
            cost = record.facts.get("cost")
            if request.get("cost") and str(cost) != str(request["cost"]):
                continue
            entries.append({
                "name": record.name, "cost": cost, "traits": record.facts["traits"],
                "ability": record.facts["ability"], "reference_url": record.facts["reference_url"],
            })
        entries.sort(key=lambda entry: (int(entry["cost"]) if str(entry["cost"]).isdecimal() else 99, entry["name"]))
    elif category == "equipment":
        rows = data["equipurl"]
        for row in rows.values():
            if not (name := clean(row.get("name"))):
                continue
            entries.append({
                "name": name, "kind": clean(row.get("type")), "stats": clean(row.get("basicDesc"))[:80],
                "recipe": equipment_recipe(row, rows),
            })
        order = {BASIC: 0, NORMAL: 1}
        entries.sort(key=lambda entry: (order.get(entry["kind"], 2), entry["kind"], entry["name"]))
    else:
        for record in reference_records(category, data, season, None):
            entry = {"name": record.name}
            if category == "trait":
                entry |= {"thresholds": record.facts["thresholds"], "summary": record.facts["summary"][:120]}
            else:
                entry |= {"rarity": record.facts.get("rarity"), "effect": record.facts["effect"][:120]}
            entries.append(entry)
        if category == "augment":
            order = {"银色": 0, "金色": 1, "棱彩": 2}
            entries.sort(key=lambda entry: (order.get(entry["rarity"], 3), entry["name"]))
        else:
            entries.sort(key=lambda entry: entry["name"])
    return {
        "status": "ok" if entries else "not_found",
        "category": category,
        "total": len(entries),
        "entries": entries[:LIBRARY_LIMIT],
        "truncated": len(entries) > LIBRARY_LIMIT,
    }


# ---------------------------------------------------------------- crafting


def craft_timing(champion: Champion, item: Item, pressure: bool) -> str:
    in_guides = any(item.name in guide["items"] for guide in champion.guides)
    if pressure:
        return "血量紧张，适合马上合出来稳血"
    if champion.role == FRONTLINE and item.tags & {"armor", "resist", "health"}:
        return "前排装，马上合就能多扛几轮"
    if in_guides and champion.role != FRONTLINE:
        return "是这名弈子的攻略常见装，可以留给最终主 C"
    return "收益一般，可以先留散件看后续"


def craft(ctx: Context, facts: dict) -> dict:
    """List what the reported components can make, who each fits, and an order that spends each piece once."""
    inventory, components = inventory_of(ctx, facts)
    champions, unmatched = ctx.profiles(facts)
    if not components:
        return {"status": "needs_components", "question": "你手里现在有哪些散件？"}
    pressure = health_pressure(facts)
    crit = crit_source(ctx, facts)
    utility = board_utility(ctx, champions)
    recipes = [item for item in ctx.items.values() if item.kind == NORMAL and item.supported and len(item.recipe) == 2]

    def best_holder(item: Item, budget: Counter, worn_now: dict[int, list[str]]) -> tuple[int, Champion, dict] | None:
        best = None
        for index, champion in enumerate(champions):
            score, option = ctx.score(champion, item, worn_now[index], Counter(), budget, utility, crit)
            if not option["wearable"]:
                continue
            order = (score, champion.location == "board", champion.stars or 0)
            if best is None or order > best[0]:
                best = (order, index, champion, option, score)
        return None if best is None else (best[4], best[2], best[3] | {"_index": best[1]})

    worn_start = {index: list(champion.worn) for index, champion in enumerate(champions)}
    craftable, one_away, uses = [], [], {}
    for item in recipes:
        need = Counter(item.recipe) - components
        held = [part for part in dict.fromkeys(item.recipe) if components[part]]
        for part in held:
            uses.setdefault(part, []).append(item.name)
        if need.total() == 0:
            entry = {"item": item.name, "recipe": item.recipe, "stats": item.stats}
            if holder := best_holder(item, components, worn_start):
                score, champion, option = holder
                entry |= {
                    "champion": champion.name, "form": champion.form, "location": champion.location,
                    "fit": rating(score), "fit_grade": grade(rating(score)), "reasons": option["reasons"][:3],
                    "timing": craft_timing(champion, item, pressure),
                }
            craftable.append(entry)
        elif need.total() == 1 and held:
            one_away.append({"item": item.name, "have": held, "missing": next(iter(need))})
    craftable.sort(key=lambda entry: entry.get("fit", -1), reverse=True)

    plan, budget = [], components.copy()
    worn_now = {index: list(worn) for index, worn in worn_start.items()}
    for _ in range(4):
        best = None
        for item in recipes:
            if Counter(item.recipe) - budget:
                continue
            if (holder := best_holder(item, budget, worn_now)) and holder[0] >= 3:
                if best is None or holder[0] > best[0][0]:
                    best = (holder, item)
        if best is None:
            break
        (score, champion, option), item = best
        budget.subtract(item.recipe)
        worn_now[option["_index"]].append(item.name)
        plan.append({
            "item": item.name, "champion": champion.name, "components_used": item.recipe,
            "fit": rating(score), "timing": craft_timing(champion, item, pressure),
        })
    left = sorted((+budget).elements())
    contested = {part: names for part, names in uses.items() if len(names) > 1}
    result = {
        "status": "ok",
        "components": sorted(components.elements()),
        "ready_items": sorted(inventory.elements()),
        "craftable": craftable[:LIST_LIMIT],
        "one_away": sorted(one_away, key=lambda entry: entry["item"])[:LIST_LIMIT],
        "plan": plan,
        "leftover_components": left,
        "contested_components": {part: names[:6] for part, names in contested.items()},
        "health_pressure": pressure,
    }
    if not champions:
        result["note"] = "还不知道场上有哪些弈子，合给谁要等你报一下阵容。"
    if unmatched:
        result["unmatched_champions"] = unmatched
    if plan:
        first = plan[0]
        result["next"] = f"先用{'和'.join(first['components_used'])}合{first['item']}给{first['champion']}。"
    elif craftable:
        result["next"] = "手里的散件能合，但没有特别适合当前弈子的，可以先留着。"
    else:
        result["next"] = "手里的散件还凑不出完整的成装。"
    return result


# ---------------------------------------------------------------- current loadout


def loadout(ctx: Context, facts: dict) -> dict:
    """Score each worn item for its holder and point out better holders on the board."""
    champions, unmatched = ctx.profiles(facts)
    crit = crit_source(ctx, facts)
    rows, swaps = [], []
    for champion in champions:
        worn = [(name, item) for name in champion.worn if (item := ctx.item(name))]
        gear = [(name, item) for name, item in worn if item.kind != BASIC and not normalize(item.name).endswith("纹章")]
        if not gear:
            continue
        utility = board_utility(ctx, champions, skip=champion)
        scored = []
        for name, item in gear:
            others = [other for other_name, other in worn if other_name != name]
            score, reasons, guides = equipment_fit(champion, item, others, utility, crit, mana_items=ctx.mana_items)
            value = rating(score)
            scored.append({"item": item.name, "fit": value, "fit_grade": grade(value), "reasons": reasons[:3]})
            if value < 50:
                better = None
                for other in champions:
                    if other is champion or other.location != "board":
                        continue
                    other_score, option = ctx.score(other, item, list(other.worn), Counter({item.name: 1}), Counter(),
                                                    board_utility(ctx, champions, skip=other), crit)
                    if option["wearable"] and other_score > score + 2 and (better is None or other_score > better[0]):
                        better = (other_score, other)
                if better:
                    swaps.append({
                        "item": item.name, "from": champion.name, "to": better[1].name,
                        "fit_now": value, "fit_after": rating(better[0]),
                        "note": "成装一般拆不下来，下回合有同款或用拆卸器时再考虑。",
                    })
        overall = round(sum(entry["fit"] for entry in scored) / len(scored))
        missing = []
        if champion.guides:
            guide = max(champion.guides, key=lambda guide: len(guide["items"]))
            have = {ctx.name_key(name) for name, _ in worn}
            missing = [name for name in guide["items"] if ctx.name_key(name) not in have][:3]
        rows.append({
            "champion": champion.name, "form": champion.form, "role": champion.role, "location": champion.location,
            "fit": overall, "fit_grade": grade(overall), "items": scored,
            "free_slots": 3 - occupied_slots(champion.worn, ctx.names, ctx.name_key) if champion.complete else None,
            "guide_items_missing": missing,
        })
    if not rows:
        return {"status": "needs_equipment", "question": "哪些弈子身上已经有装备了？报一下弈子和装备就能打分。"}
    rows.sort(key=lambda row: row["fit"])
    result = {"status": "ok", "champions": rows, "swaps": swaps[:4], "basis": SCORE_BASIS}
    if unmatched:
        result["unmatched_champions"] = unmatched
    worst = rows[0]
    result["next"] = (
        f"{worst['champion']}的装备适配度只有 {worst['fit']}，后面补装时优先照顾。" if worst["fit"] < 50
        else "现有装备整体搭配合理。"
    )
    return result


# ---------------------------------------------------------------- strength scores


def lineup_item_counts(ctx: Context) -> tuple[Counter, Counter]:
    total, carries = Counter(), Counter()
    for guides in ctx.guides.values():
        for guide in guides:
            total.update(guide["items"])
            if guide["role"] == "carry":
                carries.update(guide["items"])
    return total, carries


def augment_mentions(data: dict, records: list) -> Counter:
    """Count how many official lineup guides name each augment in their augment notes."""
    texts = [
        normalize(clean(lineup_detail(row).get("hex_info")))
        for row in data.get("lineup", {}).values()
    ]
    texts = [text for text in texts if text]
    counts = Counter()
    for record in records:
        key = normalize(record.name)
        if len(key) >= 2:
            counts[record.name] = sum(key in text for text in texts)
    return counts


def item_strength(ctx: Context, facts: dict, request: dict) -> dict:
    total, carries = lineup_item_counts(ctx)
    top = max(total.values(), default=0)
    champion = None
    if request.get("champion"):
        champion = ctx.profile({"name": request["champion"]}, "reference")
        if champion is None:
            return {"status": "clarify", "question": f"能确认一下「{request['champion']}」的全名和形态吗？"}
    crit = crit_source(ctx, facts)
    if request.get("names"):
        pool = [item for name in request["names"] if (item := ctx.item(name))]
        unmatched = [name for name in request["names"] if not ctx.item(name)]
    else:
        pool = sorted(
            (item for item in ctx.items.values() if item.kind == NORMAL and item.supported),
            key=lambda item: total[item.name], reverse=True,
        )[:20]
        unmatched = []
    entries = []
    for item in pool:
        popularity = round(100 * total[item.name] / top) if top else None
        entry = {
            "item": item.name, "kind": item.kind, "popularity": popularity,
            "guide_uses": total[item.name], "carry_uses": carries[item.name],
        }
        if champion:
            score, reasons, _ = equipment_fit(champion, item, [], set(), crit, mana_items=ctx.mana_items)
            entry |= {"fit": rating(score), "fit_grade": grade(rating(score)), "reasons": reasons[:3]}
        parts = [value for value in (popularity, entry.get("fit")) if value is not None]
        entry["score"] = round(sum(parts) / len(parts)) if parts else None
        entries.append(entry)
    entries.sort(key=lambda entry: entry["score"] if entry["score"] is not None else -1, reverse=True)
    result = {
        "status": "ok" if entries else "not_found", "kind": "equipment", "entries": entries,
        "basis": SCORE_BASIS, "lineup_guides_counted": bool(top),
    }
    if champion:
        result["champion"] = champion.name
    if unmatched:
        result["unmatched"] = unmatched
    if not top:
        result["note"] = "这次没读到官网阵容攻略，强度只按技能适配估算。"
    return result


def augment_strength(ctx: Context, facts: dict, request: dict, active_traits: list[str]) -> dict:
    records = list(reference_records("augment", ctx.data, ctx.season, None))
    mentions = augment_mentions(ctx.data, records)
    top = max(mentions.values(), default=0)
    skill_crit = crit_source(ctx, facts)
    if request.get("names"):
        resolved = [resolve_option({"name": name}, records, False) for name in request["names"]]
    else:
        ranked = sorted(records, key=lambda record: mentions[record.name], reverse=True)[:20]
        resolved = [record.result() for record in ranked if mentions[record.name]]
    entries, unresolved = [], []
    for entry in resolved:
        if not entry.get("effect"):
            unresolved.append({"name": entry["name"], "variants": [row["name"] for row in entry.get("variants", ())]})
            continue
        fit_score, comparison = rate_option(entry, facts, active_traits, skill_crit) if facts.get("round") else (0, {})
        popularity = round(100 * mentions[entry["name"]] / top) if top else None
        fit = max(0, min(100, 50 + 6 * fit_score)) if facts.get("round") else None
        parts = [value for value in (popularity, fit) if value is not None]
        entries.append({
            "name": entry["name"], "rarity": entry.get("rarity"), "effect": entry["effect"][:200],
            "popularity": popularity, "guide_mentions": mentions[entry["name"]],
            "fit": fit, "tags": comparison.get("tags", []), "notes": comparison.get("notes", [])[:2],
            "score": round(sum(parts) / len(parts)) if parts else None,
        })
    entries.sort(key=lambda entry: entry["score"] if entry["score"] is not None else -1, reverse=True)
    result = {
        "status": "ok" if entries else "not_found", "kind": "augment", "entries": entries,
        "basis": SCORE_BASIS, "lineup_guides_counted": bool(top),
    }
    if unresolved:
        result["unresolved"] = unresolved
    if not facts.get("round"):
        result["note"] = "还不知道本局回合和血量，适配分没算进去。"
    return result


# ---------------------------------------------------------------- augment pairing


def augment_tags(effect: str) -> set[str]:
    return {tag for tag, pattern in EFFECT_TAGS.items() if re.search(pattern, effect)}


def augment_pairing(ctx: Context, facts: dict, request: dict, synergies: dict | None) -> dict:
    records = list(reference_records("augment", ctx.data, ctx.season, None))
    picks = [resolve_option({"name": name}, records, False) for name in facts.get("augment_picks", ())]
    candidates = [resolve_option({"name": name}, records, False) for name in request.get("names", ())]
    if not picks and not candidates:
        return {"status": "clarify", "question": "你已经选了哪些强化，或者这轮在比较哪几个？"}
    active = [
        trait["name"] for trait in (synergies or {}).get("traits", ())
        if trait.get("active_tier") and trait["thresholds"] != [1]
    ]
    wanted = {normalize(name).removesuffix("羁绊") for name in [*active, *facts.get("trait_targets", ())]}
    season_traits = {
        normalize(clean(row.get("name"))) for table in ("raceurl", "joburl") for row in ctx.data.get(table, {}).values()
    } - {""}
    picked_tags = Counter(tag for pick in picks if pick.get("effect") for tag in augment_tags(pick["effect"]))
    team_crit = next((pick["name"] for pick in picks if TEAM_SKILL_CRIT.search(pick.get("effect", ""))), "")
    notes = []
    economy = picked_tags["经济"] + picked_tags["升人口"]
    combat = picked_tags["前排"] + picked_tags["输出"]
    if economy >= 2 and not combat:
        notes.append("已选的强化偏经济和人口，下一个优先补即时战力。")
    if combat >= 2 and not economy and picked_tags["装备"] == 0:
        notes.append("已选的强化都偏战斗，可以考虑拿装备或经济类补资源。")
    pairs = []
    for candidate in candidates:
        if not candidate.get("effect"):
            pairs.append({"name": candidate["name"], "status": "unresolved",
                          "variants": [row["name"] for row in candidate.get("variants", ())][:4]})
            continue
        effect = candidate["effect"]
        tags = augment_tags(effect)
        mentioned = {normalize(name).removesuffix("纹章") for name in re.findall(r"【([^】]+)】", effect)}
        good, bad = [], []
        off_board = sorted((mentioned & season_traits) - wanted)
        if mentioned & wanted:
            good.append("效果点名的羁绊正是你这局在走的")
        elif off_board:
            bad.append(f"点名的{off_board[0]}目前没开，需要额外凑人")
        if team_crit and TEAM_SKILL_CRIT.search(effect):
            bad.append(f"和已选的{team_crit}都给技能暴击，收益重叠")
        for tag in sorted(tags):
            if tag in ("前排", "输出") and economy >= 2 and not combat:
                good.append(f"补上目前缺的{tag}")
            if tag in ("经济", "升人口") and economy >= 2:
                bad.append("经济类已经拿得不少了")
        pairs.append({
            "name": candidate["name"], "rarity": candidate.get("rarity"), "tags": sorted(tags),
            "pairs_well": good, "conflicts": bad, "pairing": len(good) - len(bad),
        })
    pairs.sort(key=lambda entry: entry.get("pairing", -99), reverse=True)

    from_guides = []
    board = {key: facts[key] for key in ("board", "bench", "units", "items", "components", "targets") if facts.get(key)}
    if board.get("board") and "lineup" in ctx.data and "herourl" in ctx.data:
        lineups = [
            record for record in lineup_records(
                ctx.data["lineup"], ctx.data["herourl"], ctx.data["equipurl"], ctx.season,
                affiliations=ctx.data.get("raceurl", {}) | ctx.data.get("joburl", {}),
            ) if isinstance(record, LineupRecord)
        ]
        for option in fit_lineups(
            lineups, ctx.data["equipurl"], board, heroes=ctx.data["herourl"],
            affiliations=ctx.data.get("raceurl", {}) | ctx.data.get("joburl", {}), name_key=ctx.name_key,
        ):
            if option.get("augments"):
                from_guides.append({"lineup": option["name"], "augments": option["augments"],
                                    "source_url": option.get("reference_url")})
    result = {
        "status": "ok",
        "picked": [{"name": pick["name"], "tags": sorted(augment_tags(pick.get("effect", "")))} for pick in picks],
        "candidates": pairs,
        "notes": notes,
        "lineup_augments": from_guides,
    }
    if pairs and pairs[0].get("pairing", 0) > 0:
        result["next"] = f"从搭配看，{pairs[0]['name']}和已选强化更合得来。"
    elif notes:
        result["next"] = notes[0]
    return result


# ---------------------------------------------------------------- matchup


def counter_needs(ctx: Context, enemy: list[Champion], own_damage: str) -> list[tuple[str, str]]:
    carries = [champion for champion in enemy if champion.role != FRONTLINE] or enemy
    damage = Counter(champion.damage for champion in carries if champion.damage)
    needs = []
    if damage["physical"] > damage["magic"]:
        needs.append(("armor", "对面主要打物理伤害"))
    elif damage["magic"] > damage["physical"]:
        needs.append(("resist", "对面主要打魔法伤害"))
    elif damage:
        needs.append(("armor", "对面物理和魔法伤害都有"))
        needs.append(("resist", "对面物理和魔法伤害都有"))
    sustain = [
        champion.name for champion in enemy if SUSTAIN.search(clean(ctx.roster[champion.hero_id].get("skillDesc")))
    ]
    if sustain:
        needs.append(("重伤", f"{'、'.join(sustain[:3])}的技能有治疗或护盾"))
    frontline = sum(champion.role == FRONTLINE for champion in enemy)
    if frontline >= 3:
        shred = "魔抗击碎" if own_damage == "magic" else "护甲击碎"
        needs.append((shred, f"对面有 {frontline} 个前排"))
    return needs


def matchup(ctx: Context, facts: dict, request: dict, enemy_synergies: dict | None) -> dict:
    opponent = request.get("opponent", [])
    if not opponent:
        return {"status": "needs_opponent", "question": "对面场上有哪些弈子？侦察时看到的报给我就行。"}
    enemy, unmatched = [], []
    for member in opponent:
        if champion := ctx.profile(member, "opponent"):
            enemy.append(champion)
        else:
            unmatched.append(member["name"])
    if not enemy:
        return {"status": "clarify", "question": "对面的弈子没有对上官网图鉴，能报一下全名吗？"}
    mine, _ = ctx.profiles(facts)
    own_damage = Counter(champion.damage for champion in mine if champion.role != FRONTLINE and champion.damage)
    own_main = own_damage.most_common(1)[0][0] if own_damage else ""
    needs = counter_needs(ctx, enemy, own_main)
    inventory, components = inventory_of(ctx, facts)
    crit = crit_source(ctx, facts)
    utility = board_utility(ctx, mine)
    suggestions = []
    for need, reason in needs:
        if need in ("armor", "resist"):
            matches = [item for item in ctx.items.values() if item.kind == NORMAL and item.supported and need in item.tags]
        else:
            matches = [item for item in ctx.items.values() if item.kind == NORMAL and item.supported and need in item.utility]
        ranked = []
        for item in matches:
            ready = inventory[item.name] > 0
            craftable = bool(item.recipe) and not (Counter(item.recipe) - components)
            holder, holder_score = None, None
            for champion in mine:
                if champion.location != "board":
                    continue
                score, option = ctx.score(champion, item, list(champion.worn), inventory, components, utility, crit)
                if option["wearable"] and (holder_score is None or score > holder_score):
                    holder, holder_score = champion, score
            ranked.append(((ready or craftable, holder_score if holder_score is not None else -99), {
                "item": item.name, "ready": ready, "craftable_now": craftable, "recipe": item.recipe,
                "champion": holder.name if holder else None,
                "fit": rating(holder_score) if holder_score is not None else None,
            }))
        ranked.sort(key=lambda pair: pair[0], reverse=True)
        suggestions.append({"need": need, "reason": reason, "items": [entry for _, entry in ranked[:3]]})

    mine_keys = {
        ctx.name_key(champion_name_and_form(ctx.roster[champion.hero_id]["name"])[0]) for champion in mine
    } | {ctx.name_key(name) for name in facts.get("targets", ())}
    contested = sorted({champion.name for champion in enemy if ctx.name_key(champion.name) in mine_keys})
    threats = sorted(
        enemy, key=lambda champion: (len(champion.worn), champion.stars or 0, champion.role != FRONTLINE), reverse=True,
    )[:3]
    traits = [
        {"name": trait["name"], "count": trait["count"], "active_tier": trait["active_tier"]}
        for trait in (enemy_synergies or {}).get("traits", ()) if trait.get("active_tier")
    ][:8]
    result = {
        "status": "ok",
        "opponent_units": [champion.name for champion in enemy],
        "threats": [
            {"champion": champion.name, "stars": champion.stars, "role": champion.role, "equipment": champion.worn,
             "damage": {"physical": "物理", "magic": "魔法"}.get(champion.damage, "")}
            for champion in threats
        ],
        "active_traits": traits,
        "counter_items": suggestions,
        "contested": contested,
    }
    if contested:
        result["contested_note"] = f"对面也在用{'、'.join(contested)}，追这几张时牌库会更紧。"
    if unmatched:
        result["unmatched_opponents"] = unmatched
    if suggestions and (first := suggestions[0]["items"]):
        pick = first[0]
        holder = f"给{pick['champion']}" if pick["champion"] else ""
        result["next"] = f"{suggestions[0]['reason']}，可以考虑{pick['item']}{holder}。"
    return result


# ---------------------------------------------------------------- trait emblems


def emblems(ctx: Context, facts: dict, synergies: dict) -> dict:
    """Suggest emblems that open the next trait tier and who could wear them."""
    if not facts.get("board"):
        return {"status": "needs_board", "question": "先报一下场上的弈子，我才能算补哪个纹章最划算。"}
    definitions = ctx.data["raceurl"] | ctx.data["joburl"]
    trait_ids = {clean(row.get("name")): key for key, row in definitions.items() if clean(row.get("name"))}
    emblem_items = {
        str(row.get("fetterID")): (key, clean(row.get("name")))
        for key, row in ctx.data["equipurl"].items()
        if clean(row.get("name")).endswith("纹章") and str(row.get("fetterID")) in definitions
    }
    inventory, components = inventory_of(ctx, facts)
    mine, _ = ctx.profiles(facts, ("board",))
    targets = {normalize(name).removesuffix("羁绊") for name in facts.get("trait_targets", ())}
    options = []
    for trait in synergies.get("traits", ()):
        missing = trait.get("missing")
        if not missing or missing > 2 or trait["thresholds"] == [1]:
            continue
        trait_id = trait_ids.get(trait["name"])
        if trait_id not in emblem_items:
            continue
        item_key, emblem = emblem_items[trait_id]
        row = ctx.data["equipurl"][item_key]
        recipe = equipment_recipe(row, ctx.data["equipurl"])
        holders = []
        for champion in mine:
            if trait_id in hero_trait_ids(ctx.roster[champion.hero_id], definitions):
                continue
            used = occupied_slots(champion.worn, ctx.names, ctx.name_key)
            if used >= 3:
                continue
            holders.append({
                "champion": champion.name, "role": champion.role,
                "free_slots": 3 - used if champion.complete else None,
            })
        # Emblems on the frontline keep the carry's slots for damage items.
        holders.sort(key=lambda holder: (holder["role"] != FRONTLINE, -(holder["free_slots"] or 0)))
        options.append({
            "trait": trait["name"], "emblem": emblem, "from_tier": trait["active_tier"], "to_tier": trait["next_tier"],
            "emblems_needed": missing, "next_effect": trait.get("next_effect"),
            "recipe": recipe, "ready": inventory[emblem] > 0,
            "craftable_now": bool(recipe) and not (Counter(recipe) - components),
            "holders": holders[:4], "is_target": normalize(trait["name"]) in targets,
        })
    options.sort(key=lambda option: (
        option["is_target"], option["ready"] or option["craftable_now"], -option["emblems_needed"], bool(option["holders"]),
    ), reverse=True)
    result = {"status": "ok" if options else "not_found", "options": options[:6]}
    if options:
        first = options[0]
        holder = f"，给{first['holders'][0]['champion']}戴" if first["holders"] else ""
        how = "手里就有" if first["ready"] else "现在就能合" if first["craftable_now"] else "需要找配方"
        result["next"] = (
            f"补{first['emblems_needed']}个{first['emblem']}能把{first['trait']}开到 {first['to_tier']}（{how}）{holder}。"
        )
    else:
        result["next"] = "当前没有差一两个纹章就能升档的羁绊。"
    return result


# ---------------------------------------------------------------- star levels

STAR_FIELDS = {
    "initHP": "health", "initMP": "starting_mana", "maxMP": "max_mana",
    # Shown when the official table carries them; names follow the catalogue's own fields.
    "attack": "attack_damage", "attackSpeed": "attack_speed", "armor": "armor", "spellBlock": "magic_resist",
    "attackRange": "attack_range", "crit": "crit_chance",
}


def star_stats(ctx: Context, request: dict) -> dict:
    """Read each star level's row for one champion straight from the official table."""
    if not request.get("champion"):
        return {"status": "clarify", "question": "想查哪名弈子的星级数值？"}
    matches = matching_forms(request["champion"], "", ctx.roster, ctx.forms, ctx.name_key)
    if len(matches) != 1:
        if matches:
            labels = "、".join(label for label in matches.values() if label) or "几种形态"
            return {"status": "clarify", "question": f"{request['champion']}有{labels}，查哪一个？"}
        return {"status": "not_found", "question": f"官网图鉴里没找到「{request['champion']}」，能说一下全名吗？"}
    hero_id = next(iter(matches))
    rows = ctx.data["herourl"]
    levels = []
    for stars in range(1, 5):
        row = rows.get(f"{stars}{hero_id[1:]}")
        if not row:
            continue
        level = {"stars": stars}
        for field, label in STAR_FIELDS.items():
            value = clean(row.get(field))
            if value:
                level[label] = value
        if effect := clean(row.get("skillDesc")):
            level["ability_effect"] = effect[:550]
        levels.append(level)
    name, _ = champion_name_and_form(ctx.roster[hero_id]["name"])
    return {
        "status": "ok" if levels else "not_found",
        "champion": name,
        "ability": clean(ctx.roster[hero_id].get("skillName")),
        "levels": levels,
        "note": "官网图鉴没有列出的星级不显示，数值以游戏内面板为准。",
    }


# ---------------------------------------------------------------- lineup needs and carousel


def lineup_needs(ctx: Context, facts: dict, synergies: dict) -> dict:
    """Say what the confirmed board lacks: frontline, carry items, near trait tiers, sustain cuts."""
    mine, unmatched = ctx.profiles(facts, ("board",))
    if not mine:
        return {"status": "needs_board", "question": "先报一下场上的弈子，我再看阵容缺什么。"}
    _, components = inventory_of(ctx, facts)
    needs, wanted = [], Counter()
    frontline = [champion for champion in mine if champion.role == FRONTLINE]
    carries = [champion for champion in mine if champion.role != FRONTLINE]
    if len(mine) >= 4 and len(frontline) < 2:
        needs.append({"need": "前排", "detail": f"场上只有 {len(frontline)} 个前排，容易被先打穿。"})
    if frontline and not any(
        (item := ctx.item(name)) and item.tags & {"armor", "resist", "health"}
        for champion in frontline for name in champion.worn
    ):
        needs.append({"need": "前排装", "detail": "前排还没有护甲、魔抗或生命装。"})
        wanted.update({"锁子甲": 1, "负极斗篷": 1, "巨人腰带": 1})
    main = max(
        carries, key=lambda champion: (len(champion.worn), bool(champion.guides), champion.stars or 0), default=None,
    )
    if main:
        guide = max(main.guides, key=lambda guide: len(guide["items"]), default=None)
        have = {ctx.name_key(name) for name in main.worn}
        missing = [name for name in (guide["items"] if guide else []) if ctx.name_key(name) not in have][:3]
        if missing:
            needs.append({"need": "主C装备", "detail": f"{main.name}还差攻略常见的{'、'.join(missing)}。",
                          "champion": main.name, "items": missing})
            for name in missing:
                if (item := ctx.item(name)) and item.recipe:
                    wanted.update(Counter(item.recipe) - components)
    elif len(mine) >= 4:
        needs.append({"need": "输出", "detail": "场上没有明确的后排或近战输出。"})
    for trait in synergies.get("traits", ()):
        if trait.get("missing") == 1 and trait["thresholds"] != [1]:
            needs.append({"need": "羁绊", "detail": f"{trait['name']}再来 1 个就到 {trait['next_tier']}。",
                          "trait": trait["name"], "candidates": [row["name"] for row in trait.get("other_members", [])][:4]})
    utility = board_utility(ctx, mine)
    if "重伤" not in utility and len(mine) >= 6:
        needs.append({"need": "重伤", "detail": "场上还没有重伤装，碰到回血阵容会吃亏。"})
    if health_pressure(facts):
        needs.insert(0, {"need": "稳血", "detail": "血量紧张，先补即时战力。"})
    # Keep only components the season table really has.
    wanted = Counter({
        item.name: count for name, count in wanted.items() if count > 0
        and (item := ctx.item(name)) and item.kind == BASIC
    })
    result = {
        "status": "ok", "needs": needs[:8],
        "wanted_components": [name for name, _ in wanted.most_common(4)],
        "main_carry": main.name if main else None,
        "frontline_count": len(frontline),
    }
    if unmatched:
        result["unmatched_champions"] = unmatched
    result["next"] = needs[0]["detail"] if needs else "阵容结构完整，按主C装备和升星节奏走。"
    return result


def carousel(ctx: Context, facts: dict, request: dict, synergies: dict) -> dict:
    """Rank carousel slots by what the lineup needs; without slots, say which components to look for."""
    needs = lineup_needs(ctx, facts, synergies)
    if needs["status"] != "ok":
        return needs
    wanted = needs["wanted_components"]
    need_names = {need["need"] for need in needs["needs"]}
    mine, _ = ctx.profiles(facts)
    owned = {ctx.name_key(champion.name) for champion in mine}
    targets = {ctx.name_key(name) for name in facts.get("targets", ())}
    near_traits = {need["trait"] for need in needs["needs"] if need["need"] == "羁绊"}
    definitions = ctx.data["raceurl"] | ctx.data["joburl"]
    inventory, components = inventory_of(ctx, facts)
    crit = crit_source(ctx, facts)
    utility = board_utility(ctx, mine)
    slots = request.get("carousel", [])
    if not slots:
        result = {"status": "ok", "wanted_components": wanted, "needs": needs["needs"]}
        result["next"] = (
            f"选秀优先找带{'或'.join(wanted[:2])}的格子。" if wanted
            else "没有特别缺的散件，优先拿能升星或补羁绊的弈子。"
        )
        return result
    ranked = []
    for slot in slots:
        score, reasons = 0, []
        item = ctx.item(slot["item"]) if slot.get("item") else None
        if item and item.kind == BASIC:
            if item.name in wanted:
                score += 4 - wanted.index(item.name)
                reasons.append(f"{item.name}是现在最缺的散件之一")
            completes = [
                other.name for other in ctx.items.values()
                if other.kind == NORMAL and item.name in other.recipe
                and not (Counter(other.recipe) - (components + Counter({item.name: 1})))
            ]
            if completes:
                score += 2
                reasons.append(f"拿到就能合{completes[0]}")
        elif item:
            best = max((
                ctx.score(champion, item, list(champion.worn), inventory + Counter({item.name: 1}), components,
                          utility, crit)[0]
                for champion in mine
            ), default=None)
            if best is not None and best >= 3:
                score += 3 + best // 4
                reasons.append(f"{item.name}现成就能给场上弈子用")
        if name := slot.get("champion"):
            key = ctx.name_key(name)
            if key in owned:
                score += 3
                reasons.append("已有同名弈子，能凑升星")
            if key in targets:
                score += 3
                reasons.append("是你在追的目标")
            matches = matching_forms(name, "", ctx.roster, ctx.forms, ctx.name_key)
            if len(matches) == 1:
                hero_id = next(iter(matches))
                trait_names = {
                    clean(definitions[trait]["name"]) for trait in hero_trait_ids(ctx.roster[hero_id], definitions)
                }
                if trait_names & near_traits:
                    score += 2
                    reasons.append(f"能把{sorted(trait_names & near_traits)[0]}开到下一档")
                if "前排" in need_names and is_frontline(ctx, hero_id):
                    score += 2
                    reasons.append("补前排")
        ranked.append((score, {**slot, "score": score, "reasons": reasons}))
    ranked.sort(key=lambda pair: pair[0], reverse=True)
    entries = [entry for _, entry in ranked]
    result = {"status": "ok", "slots": entries, "wanted_components": wanted, "needs": needs["needs"][:4]}
    best = entries[0]
    label = " + ".join(value for value in (best.get("champion"), best.get("item")) if value)
    result["next"] = f"优先抢{label}" + (f"，{best['reasons'][0]}。" if best["reasons"] else "。")
    return result


def is_frontline(ctx: Context, hero_id: str) -> bool:
    profile = champion_profile(hero_id, ctx.roster[hero_id], "", "reference", {}, ctx.guides.get(hero_id, []), "",
                               name_key=ctx.name_key)
    return profile.role == FRONTLINE


# ---------------------------------------------------------------- dispatcher


def advise(season: Season, data: dict, facts: dict, request: dict) -> dict:
    topic = request["topic"]
    if topic == "library":
        return library(season, data, request)
    ctx = build_context(season, data)
    synergy_ready = all(table in data for table in SYNERGY_TABLES)
    if topic == "craft":
        return craft(ctx, facts)
    if topic == "loadout":
        return loadout(ctx, facts)
    if topic == "strength":
        if request.get("kind") == "augment":
            if "hexurl" not in data:
                return {"status": "unavailable", "message": "暂时读不到本赛季的强化图鉴。"}
            synergies = analyze_synergies(season, data, facts) if synergy_ready and facts.get("board") else {}
            active = [
                trait["name"] for trait in synergies.get("traits", ())
                if trait.get("active_tier") and trait["thresholds"] != [1]
            ]
            return augment_strength(ctx, facts, request, active)
        return item_strength(ctx, facts, request)
    if topic == "augments":
        synergies = analyze_synergies(season, data, facts) if synergy_ready and facts.get("board") else None
        return augment_pairing(ctx, facts, request, synergies)
    if topic == "matchup":
        enemy = analyze_synergies(season, data, {"board": request.get("opponent", [])}) if synergy_ready else None
        return matchup(ctx, facts, request, enemy)
    if topic == "stars":
        return star_stats(ctx, request)
    if topic in ("needs", "carousel"):
        synergies = analyze_synergies(season, data, facts) if facts.get("board") else {}
        if topic == "needs":
            return lineup_needs(ctx, facts, synergies)
        return carousel(ctx, facts, request, synergies)
    if topic == "emblems":
        return emblems(ctx, facts, analyze_synergies(season, data, facts))
    return {"status": "invalid_topic"}

