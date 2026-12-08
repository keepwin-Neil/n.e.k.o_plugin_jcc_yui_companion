"""Match item effects, recipes, and equipment slots to champion profiles."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass

from .catalogue import clean
from .catalogue_entries import NameKey, canonical_name, equipment_recipe, normalize
from .lineups import lineup_detail
from .season_rules import GUIDE_ROOT

BASIC = "基础装备"
NORMAL = "成型装备"
COMBINE_GUIDE_URL = "https://bbs.4399.cn/thread-view-tid-41755859"
GEAR_TYPES = {NORMAL, "光明武器", "神器装备", "辅助装备"}
FRONTLINE = "前排"
MELEE = "近战输出"
BACKLINE = "后排输出"
SCALE_MARKERS = {"ad": "物理加成", "ap": "法术加成", "speed": "攻击速度", "health": "生命上限"}
DAMAGE_SCALE = re.compile(r"[（(]([【】\u3400-\u9fff]+)[）)]\s*(?:额外)?(?:物理|魔法|真实)伤害")
DEFENSE_SCALE = re.compile(r"[（(]([【】\u3400-\u9fff]+)[）)]\s*(?:生命值|护盾)")
DURABILITY = re.compile(r"获得[^。]{0,24}护盾|治疗[^。]{0,26}生命值|受到的所有伤害降低")
LIMITED = re.compile(r"只能由|仅可由|只可由|仅限由|仅限.{0,15}弈子携带")
UNIQUE = re.compile(r"唯一.{0,26}(?:一件|1件)")
ALL_SLOTS = re.compile(r"需要用掉\s*[3三]\s*个装备格")
SKILL_CRIT = "获得【技能暴击】"


@dataclass(frozen=True)
class Item:
    name: str
    kind: str
    stats: str
    effect: str
    recipe: list[str]

    @property
    def tags(self) -> set[str]:
        return {
            key for key, label in {
                **SCALE_MARKERS, "mana": "法力回复", "armor": "护甲", "resist": "魔法抗性",
                "amplify": "伤害增幅", "crit": "暴击率",
            }.items()
            if label in self.stats
        }

    @property
    def utility(self) -> set[str]:
        return {label for label in ("护甲击碎", "魔抗击碎", "重伤") if label in self.effect}

    @property
    def slots(self) -> int:
        return 3 if ALL_SLOTS.search(self.effect) else 1

    @property
    def supported(self) -> bool:
        return self.kind in GEAR_TYPES and not LIMITED.search(self.effect) and "最大队伍规模" not in self.effect

    def result(self) -> dict:
        return {"item": self.name, "kind": self.kind, "stats": self.stats, "effect": self.effect[:350]}


@dataclass(frozen=True)
class Champion:
    name: str
    hero_id: str
    form: str
    skill: str
    damage: str
    scales: set[str]
    health_defense: bool
    speed_effect: bool
    uses_mana: bool
    low_mana: bool
    role: str
    location: str
    stars: int | None
    worn: list[str]
    complete: bool
    guides: list[dict]


def gear_items(rows: dict, name_key: NameKey) -> tuple[dict[str, Item], dict[str, list[Item]]]:
    items = {
        key: Item(name, clean(row.get("type")), clean(row.get("basicDesc")), clean(row.get("desc")),
                  equipment_recipe(row, rows))
        for key, row in rows.items() if (name := clean(row.get("name")))
    }
    names = defaultdict(list)
    for item in items.values():
        names[name_key(item.name)].append(item)
    return items, names


def find_item(name: str, names: dict[str, list[Item]], name_key: NameKey = canonical_name) -> Item | None:
    key = name_key(name)
    matches = names.get(key, ())
    if key.startswith("光明") and not matches:
        root = key.removeprefix("光明").removeprefix("版")
        matches = names.get("光明版" + name_key(root), ())
    return matches[0] if len(matches) == 1 else None


def loadouts(rows: dict, by_id: dict[str, Item]) -> dict:
    guides = defaultdict(list)
    for lineup_id, row in rows.items():
        detail = lineup_detail(row)
        if not (title := clean(detail.get("line_name"))) or not isinstance(detail.get("hero_location"), list):
            continue
        recorded = set()
        for unit in detail["hero_location"]:
            if not isinstance(unit, dict):
                continue
            hero_id = clean(unit.get("hero_id"))
            items = [
                by_id[item_id] for id_text in clean(unit.get("equipment_id")).split(",")
                if (item_id := id_text.strip()) in by_id and by_id[item_id].supported
            ]
            if not items or hero_id in recorded:
                continue
            recorded.add(hero_id)
            frontline_items = sum(
                bool(item.tags & {"health", "armor", "resist"}) and not item.tags & {"ad", "amplify", "speed"}
                for item in items
            )
            guides[hero_id].append({
                "title": title, "items": [item.name for item in items],
                "role": "carry" if unit.get("is_carry_hero") is True else "tank" if frontline_items >= 2 else "",
                "source_url": GUIDE_ROOT + f"{lineup_id}.json",
            })
    return guides


def champion_profile(hero_id: str, row: dict, form: str, location: str, member: dict, guides: list[dict],
                     forced_role: str, *, name_key: NameKey = canonical_name) -> Champion:
    desc = clean(row.get("skillDesc"))
    mana = clean(row.get("maxMP"))
    max_mana = int(mana) if mana.isdecimal() else 0
    uses_mana = max_mana > 0 and (not desc.startswith("被动：") or "主动" in desc)
    scales = {
        key for scale in DAMAGE_SCALE.findall(desc)
        for key, label in SCALE_MARKERS.items() if f"【{label}】" in scale
    }
    reach = clean(row.get("attackRange"))
    melee = reach == "1"
    physical = desc.count("物理伤害")
    magic = desc.count("魔法伤害")
    damage = "physical" if physical > magic else "magic" if magic > physical else ""
    is_tank = melee and bool(DURABILITY.search(desc))
    front_guides = sum(guide["role"] == "tank" for guide in guides)
    carry_guides = sum(guide["role"] == "carry" for guide in guides)
    if front_guides or carry_guides:
        is_tank = front_guides > carry_guides
    if forced_role:
        guides = [guide for guide in guides if guide["role"] == forced_role]
    role = FRONTLINE if forced_role == "tank" or (is_tank and forced_role != "carry") else MELEE if melee else BACKLINE
    worn = list(member.get("equipment", ()))
    for emblem in member.get("emblems", ()):
        if not any(name_key(name).removesuffix("纹章") == name_key(emblem).removesuffix("纹章") for name in worn):
            worn.append(emblem)
    return Champion(
        clean(row.get("name")), hero_id, form, clean(row.get("skillName")), damage, scales,
        any("【生命上限】" in group for group in DEFENSE_SCALE.findall(desc)),
        "【攻击速度】" in desc or bool(re.search(r"每(?:隔|第)?[1-9一二三四五六次].{0,6}(?:攻击|普攻)", desc)),
        uses_mana, uses_mana and max_mana <= 45, role, location, member.get("stars"), worn,
        member.get("equipment_complete") is True, guides,
    )


def occupied_slots(worn: list[str], names: dict[str, list[Item]], name_key: NameKey) -> int:
    return min(3, sum(item.slots if (item := find_item(name, names, name_key)) else 1 for name in worn))


def equipment_fit(champion: Champion, item: Item, equipped: list[Item], team_utility: set[str],
                  crit_source: str, *, mana_items: frozenset[str] = frozenset()) -> tuple[int, list[str], int]:
    tags = item.tags
    reasons = []
    guide_count = sum(item.name in guide["items"] for guide in champion.guides)
    score = min(guide_count, 4) * 2 + 3 * bool(guide_count)
    defense = tags & {"armor", "resist", "health"}
    if champion.role == FRONTLINE:
        score += 2 * len(defense)
        if defense:
            reasons.append("补该前排的承伤能力")
        if "health" in tags and (champion.health_defense or "health" in champion.scales):
            score += 2
            reasons.append("技能也吃生命上限")
    else:
        if champion.speed_effect and "speed" in tags:
            score += 4
            reasons.append("技能或普攻机制直接受益于攻速")
        elif "speed" in tags and champion.damage == "physical":
            score += 2
            reasons.append("加快普攻")
        for key in ("ad", "ap"):
            if key in tags and key in champion.scales:
                primary = (key == "ad" and champion.damage == "physical") or (key == "ap" and champion.damage == "magic")
                score += 4 if primary else 2
                reasons.append(f"技能伤害吃{SCALE_MARKERS[key]}")
        if champion.role == MELEE:
            if "全能吸血" in item.stats or "全能汲取" in item.effect:
                score += 4
                reasons.append("让近战输出有续航")
            if defense:
                score += 1
        if "amplify" in tags and champion.damage:
            score += 2
        if SKILL_CRIT in item.effect and champion.damage:
            previous = crit_source or next((other.name for other in equipped if SKILL_CRIT in other.effect), "")
            if previous:
                score -= 3
                reasons.insert(0, f"{previous}已经提供技能暴击，重复来源的收益按装备说明计算")
            else:
                score += 3
                reasons.append("让技能伤害可以暴击")
    mana = "mana" in tags or bool(re.search(r"法力值缩减|回复共\d+法力值|每次普攻提供\d+额外法力", item.effect))
    if mana and item.name in mana_items:
        if champion.uses_mana:
            score += 3 + bool(champion.low_mana)
            reasons.append("帮助更频繁施法")
        else:
            score -= 7
            reasons.insert(0, "当前技能资料没有明确的主动施法需求")
    elif mana and champion.uses_mana:
        score += 1
    if item.utility:
        for utility in sorted(item.utility):
            if utility in team_utility:
                score -= 3
                reasons.insert(0, f"已知装备已有{utility}，覆盖可能重叠")
            elif (utility == "重伤" or champion.role == FRONTLINE
                  or (utility == "护甲击碎" and champion.damage == "physical")
                  or (utility == "魔抗击碎" and champion.damage == "magic")):
                score += 2
                reasons.append(f"补{utility}")
    if champion.speed_effect and "攻击速度锁定" in item.effect:
        score -= 9
        reasons.insert(0, "装备锁定攻速，会影响这个弈子的攻速收益")
    if guide_count:
        reasons.append(f"{guide_count}篇同版本攻略给这名弈子推荐了这件")
    return score, reasons[:4], guide_count


def matching_forms(name: str, form: str, roster: dict, traits: dict, name_key: NameKey) -> dict[str, str]:
    key_name = name_key(name)
    keys = [key for key, row in roster.items() if name_key(row["name"]) == key_name]
    if len(keys) == 1:
        return {keys[0]: ""}
    if keys:
        shared = set.intersection(*(set(traits[key]) for key in keys))
        matches = {}
        for key in keys:
            distinguishing_traits = [trait for trait in traits[key] if trait not in shared]
            if not form or any(normalize(trait) == normalize(form) for trait in distinguishing_traits):
                matches[key] = distinguishing_traits[0] if distinguishing_traits else ""
        return matches
    return {
        key: trait for key, row in roster.items() for trait in traits[key]
        if normalize(trait + row["name"]) == key_name and (not form or normalize(trait) == normalize(form))
    }


def item_supply(item: Item, inventory: Counter, components: Counter,
                equipped: list[Item], can_add: bool) -> tuple[str, list[str], str]:
    if can_add and inventory[item.name]:
        return "ready", [], ""
    if item.kind == NORMAL and item.recipe:
        worn_parts = [piece.name for piece in equipped if piece.kind == BASIC]
        if len(worn_parts) == 1 and worn_parts[0] in item.recipe:
            missing = item.recipe.copy()
            missing.remove(worn_parts[0])
            if Counter(missing) <= components:
                return "craft", missing, worn_parts[0]
        if can_add and Counter(item.recipe) <= components:
            return "craft", item.recipe, ""
    return ("ready" if inventory[item.name] else "reference"), [], ""


def suggestion(champion: Champion, item: Item, names: dict[str, list[Item]], worn: list[str],
               inventory: Counter, components: Counter, team_utility: set[str], crit_source: str,
               *, name_key: NameKey, mana_items: frozenset[str]) -> tuple[int, dict]:
    equipped = [known for name in worn if (known := find_item(name, names, name_key))]
    occupied = occupied_slots(worn, names, name_key)
    free_slots = 3 - occupied if champion.complete or occupied >= 3 else None
    availability, components_used, equipped_component = item_supply(
        item, inventory, components, equipped, occupied + item.slots <= 3,
    )
    additional_slots = item.slots - bool(equipped_component)
    score, reasons, guides = equipment_fit(champion, item, equipped, team_utility, crit_source, mana_items=mana_items)
    wearable = item.supported and occupied + additional_slots <= 3
    if UNIQUE.search(item.effect) and any(known.name == item.name for known in equipped):
        wearable = False
        reasons.insert(0, "已穿同名唯一装备")
    if occupied + additional_slots > 3:
        reasons.insert(0, f"装备格不足。这件需要再用{additional_slots}格，已知占了{occupied}格")
    if not item.supported:
        reasons.insert(0, "这件装备需要按图鉴的特殊携带条件判断")
    result = {
        "champion": champion.name, "form": champion.form, "role": champion.role, "location": champion.location,
        "stars": champion.stars, "free_slots": free_slots, "slots_needed": item.slots,
        "additional_slots": additional_slots,
        **item.result(), "availability": availability,
        "wearable": wearable, "reasons": reasons[:4], "guide_count": guides,
    }
    if availability == "craft":
        result.update(recipe=item.recipe, components_used=components_used)
    if equipped_component:
        result.update(
            equipped_component=equipped_component,
            combine_source_url=COMBINE_GUIDE_URL,
            preview_required=not champion.complete or occupied == 3,
        )
    return score, result
