"""Plan equipment assignments and crafting for the reported board and inventory."""

from __future__ import annotations

from collections import Counter

from .augments import existing_skill_crit, resolve_option
from .equipment_rules import (
    NORMAL,
    champion_profile,
    find_item,
    gear_items,
    loadouts,
    matching_forms,
    occupied_slots,
    suggestion,
)
from .knowledge import WEBSITE, Season, canonical_name, clean, normalize, reference_records
from .pool import catalogue_roster

TABLES = ("herourl", "equipurl", "raceurl", "joburl", "lineup")
REQUEST_SCHEMA = {
    "type": "object",
    "properties": {
        "champion": {"type": "string", "maxLength": 36, "description": "点名要配装备的弈子。不点名时用已知上场名单。"},
        "form": {"type": "string", "maxLength": 36, "description": "玩家确认的形态，例如 K/DA 或真实伤害。"},
        "options": {
            "type": "array", "items": {"type": "string", "maxLength": 36}, "maxItems": 3,
            "description": "玩家要比较的装备，或问给谁的那一件。是否已经持有仍按 snapshot.items 判断。",
        },
        "role": {
            "type": "string", "enum": ["carry", "tank"],
            "description": "玩家明确让指定弈子当输出时填 carry，当前排主坦时填 tank。",
        },
        "follow_up": {
            "type": "string", "enum": ["champion", "item", "both"],
            "description": (
                "明确接着上一问时使用。「给她合哪个」填 champion，「这件给谁」填 item，"
                "「这件给她行吗」填 both。已知全名就直接填 champion 或 options。"
            ),
        },
        "other_mode": {
            "type": "string", "maxLength": 36, "description": "玩家明确指定的非常规玩法，例如双人作战或赛季返场。",
        },
    },
    "additionalProperties": False,
}
ANSWER_GUIDE = (
    "局内用自己的话表达 rules.next，必要时根据 actions 补一句理由。"
    "actions 是按已报库存顺序能做的方案。craft 的 recipe 是完整配方，components_used 才是这一步从背包用掉的散件。"
    "有 equipped_component 时，已有的散件在目标弈子身上。相应的 additional_slots 为 0 就是原位合成。"
    "保留 preview_required 的预览条件。"
    "弈子在备战席或只有参考名单时，按 rules.next 保留上场或留装备的条件。"
    "free_slots 为空时要保留装备格条件。ready 代表你已报有空闲成装，craft 代表已报散件足够。"
    "comparisons 是单件适配比较。请保留 wearable、free_slots 和 availability 的条件。"
    "builds 是参考出装，拥有情况以 actions 为准。guide_count 是官网刊载攻略里该形态使用此装备的篇数。"
    "有攻略时可以引用，按技能和装备效果分析时说这是搭配推断。没有统计数据时不报胜率。"
    "装备效果和数字以回传的 stats、effect 为准。有 question 优先问这一项。"
    "对局外可给一套参考装备，局内先给一件。文字需要出处时附上装备、弈子或对应攻略的 source_url。"
    "如果 stale 为 true，说明用的是缓存的版本资料，合成和限制请核对面板。"
)

TOPIC_LIFETIME = 120


def clean_request(value: object) -> dict:
    raw = value if isinstance(value, dict) else {}
    request = {
        key: text for key in ("champion", "form", "other_mode")
        if isinstance(raw.get(key), str) and normalize(text := clean(raw[key])[:36])
    }
    if raw.get("role") in ("carry", "tank"):
        request["role"] = raw["role"]
    if raw.get("follow_up") in ("champion", "item", "both"):
        request["follow_up"] = raw["follow_up"]
    if isinstance(raw.get("options"), list):
        request["options"] = [
            clean(name)[:36] for name in raw["options"][:3] if isinstance(name, str) and normalize(name)
        ]
    return request


def resolve_follow_up(request: dict, topic: dict) -> tuple[dict, str]:
    resolved = {key: value for key, value in request.items() if key != "follow_up"}
    follow_up = request.get("follow_up")
    if follow_up and topic.get("other_mode"):
        resolved.setdefault("other_mode", topic["other_mode"])
    if resolved.get("other_mode"):
        return resolved, ""
    if not resolved.get("champion") and (follow_up in ("champion", "both") or resolved.get("form")):
        if not topic.get("champion"):
            return resolved, "你想给哪名弈子配装备？"
        resolved = {key: topic[key] for key in ("champion", "form", "role") if key in topic} | resolved
        if ("form" in request and "role" not in request
                and normalize(request["form"]) != normalize(topic.get("form", ""))):
            resolved.pop("role", None)
    if follow_up in ("item", "both") and not resolved.get("options"):
        options = topic.get("options", [])
        if len(options) != 1:
            choices = "、".join(options)
            question = f"你说的是{choices}里的哪一件？" if choices else "你说的是哪件装备？"
            return resolved, question
        resolved["options"] = options
    return resolved, ""


def equipment_topic(request: dict, reference: dict) -> dict:
    if mode := request.get("other_mode"):
        return {"other_mode": mode}
    topic = {key: request[key] for key in ("champion", "form", "role") if key in request}
    builds = reference.get("builds", [])
    actions = reference.get("actions", [])
    subjects = {(row["champion"], row["form"]) for row in builds or actions}
    if len(subjects) == 1:
        champion, form = next(iter(subjects))
        topic["champion"] = champion
        if form:
            topic["form"] = form

    options = request.get("options")
    if not options and actions:
        options = [action["item"] for action in actions]
    if not options and len(builds) == 1 and builds[0]["builds"]:
        options = builds[0]["builds"][0]["items"]
    if options:
        distinct = {canonical_name(name): name for name in options}
        topic["options"] = list(distinct.values())[:3]
    return topic


def analyze(season: Season, data: dict[str, dict], facts: dict, request: dict) -> tuple[dict, dict]:
    by_id, names = gear_items(data["equipurl"])
    roster = catalogue_roster(data["herourl"])
    guides = loadouts(data.get("lineup", {}), by_id)
    traits = data.get("raceurl", {}) | data.get("joburl", {})
    forms = {
        key: [name for val in f"{row.get('species', '')}|{row.get('class', '')}".split("|")
              if (name := clean(traits.get(val, {}).get("name")))]
        for key, row in roster.items()
    }
    info = {
        "equipment_source_url": season.urls["equipurl"], "hero_source_url": season.urls["herourl"],
        "lineup_source_url": season.urls.get("lineup") if "lineup" in data else None,
    }
    known = [(member, location) for location in ("board", "bench") for member in facts.get(location, ())]
    known_keys = {canonical_name(member["name"]) for member, _ in known}
    known.extend(({"name": name}, "owned") for name in facts.get("units", ()) if canonical_name(name) not in known_keys)
    requested = request.get("champion", "")
    if not requested and not request.get("options") and len(facts.get("targets", ())) == 1:
        target = facts["targets"][0]
        if any(canonical_name(row["name"]) == canonical_name(target) for row in roster.values()):
            requested = target
    opts = request.get("options", [])
    requested_items = {item.name: item for name in opts if (item := find_item(name, names))}
    if opts and len(requested_items) < len(opts):
        if unmatched := [name for name in opts if not find_item(name, names)]:
            info["unmatched_items"] = unmatched

    resolved = [
        (member, location, matching_forms(member["name"], member.get("form", ""), roster, forms))
        for member, location in known
    ]
    if requested:
        requested_forms = matching_forms(requested, request.get("form", ""), roster, forms)
        candidates = [
            (member, location, {key: label for key, label in matches.items() if key in requested_forms})
            for member, location, matches in resolved if matches.keys() & requested_forms.keys()
        ] or [({"name": requested}, "reference", requested_forms)]
    elif known:
        candidates = resolved
    elif requested_items:
        candidates = [
            ({"name": name}, "reference", {key: label})
            for name in dict.fromkeys(row["name"] for row in roster.values())
            for key, label in matching_forms(name, "", roster, forms).items()
        ]
    else:
        question = "你想给哪名弈子配装备，或者想知道哪件给谁？"
        return info, {"priority": "equipment_clarify", "question": question}

    champions = []
    ambiguous = []
    for member, location, matches in candidates:
        if len(matches) != 1:
            if matches:
                ambiguous.append((member["name"], list(dict.fromkeys(label for label in matches.values() if label))))
            continue
        hero_id, form = next(iter(matches.items()))
        if requested and len(candidates) == 1 and "equipment" not in member and facts.get("carry_items"):
            target = facts.get("targets", ())
            if len(target) == 1 and canonical_name(target[0]) == canonical_name(roster[hero_id]["name"]):
                member = {**member, "equipment": facts["carry_items"]}
        profile = champion_profile(
            hero_id, roster[hero_id], form, location, member, guides.get(hero_id, []),
            request.get("role", "") if requested else "",
        )
        champions.append(profile)
    if ambiguous and (requested or not champions):
        name, alternatives = ambiguous[0]
        forms_text = " 还是 ".join(alternatives)
        question = f"{name}是 {forms_text} 形态？" if forms_text else f"{name}是哪种形态？"
        return info, {"priority": "equipment_clarify", "question": question}
    if not champions:
        question = f"能确认一下「{requested}」的全名和形态吗？" if requested else "你手上有哪些弈子可以穿这件？"
        return info, {"priority": "equipment_clarify", "question": question}

    if opts and not requested_items:
        return info, {"priority": "equipment_clarify", "question": "能说一下装备面板上的全名吗？"}

    inventory = Counter(item.name for name in facts.get("items", ()) if (item := find_item(name, names)))
    components = Counter(item.name for name in facts.get("components", ()) if (item := find_item(name, names)))
    team_utility = {
        flag for member, place in known if place == "board"
        for name in member.get("equipment", ()) if (item := find_item(name, names))
        for flag in item.utility
    }
    picks = facts.get("augment_picks", ())
    crit_source = ""
    if picks and "hexurl" in data:
        records = reference_records("augment", data, season, None)
        crit_source = existing_skill_crit([resolve_option({"name": name}, records, False) for name in picks], [], {})

    items_to_rank = list(requested_items.values()) or [item for item in by_id.values() if item.supported and (
        item.kind == NORMAL or inventory[item.name]
    )]
    if requested:
        info["builds"] = []
        for champion in champions[:3]:
            sorted_guides = sorted(champion.guides, key=lambda guide: len(guide["items"]), reverse=True)
            distinct = {}
            for guide in sorted_guides:
                distinct.setdefault(tuple(sorted(guide["items"])), guide)
            builds = list(distinct.values())[:2]
            if not builds:
                options = [(score, choice) for item in items_to_rank if item.kind == NORMAL
                           for score, choice in [suggestion(
                               champion, item, names, champion.worn, inventory, components, team_utility, crit_source,
                           )] if choice["wearable"] and score >= 3]
                options.sort(key=lambda pair: pair[0], reverse=True)
                builds = [{"items": [choice["item"] for _, choice in options[:3]], "basis": "按技能和装备效果推断"}]
            occupied = occupied_slots(champion.worn, names)
            info["builds"].append({
                "champion": champion.name, "form": champion.form, "role": champion.role, "skill": champion.skill,
                "equipped": champion.worn, "builds": builds,
                "free_slots": 3 - occupied if champion.complete or occupied >= 3 else None,
                "source_url": f"{WEBSITE}#/heroDetail/{season.mode},{season.season_id},{season.version}/{champion.hero_id[1:]}",
            })

    ranked = []
    if opts:
        ranked = [
            suggestion(champion, item, names, champion.worn, inventory, components, team_utility, crit_source)
            for champion in champions for item in items_to_rank
        ]
        ranked.sort(
            key=lambda pair: (pair[1]["wearable"], pair[0], pair[1]["location"] == "board", pair[1]["stars"] or 0),
            reverse=True,
        )
        best_per_item = {}
        for _, choice in ranked:
            best_per_item.setdefault(choice["item"], choice)
        others = [choice for _, choice in ranked if choice is not best_per_item[choice["item"]]]
        info["comparisons"] = [*best_per_item.values(), *others][:6]
    actions = []
    if inventory or components:
        budget_inventory, budget_components = inventory.copy(), components.copy()
        worn_now = [champion.worn.copy() for champion in champions]
        covered = team_utility.copy()
        for _ in range(3):
            best = None
            for index, champion in enumerate(champions):
                if champion.location != "board" and not requested:
                    continue
                if not champion.complete and worn_now[index] != champion.worn:
                    continue
                for item in items_to_rank:
                    score, option = suggestion(
                        champion, item, names, worn_now[index], budget_inventory, budget_components, covered, crit_source,
                    )
                    if option["availability"] == "reference" or not option["wearable"] or score < 3:
                        continue
                    order = (
                        not option.get("preview_required"), score, option["availability"] == "ready",
                        champion.location == "board", champion.stars or 0,
                    )
                    if best is None or order > best[0]:
                        best = (order, index, item, option)
            if best is None:
                break
            _, index, item, option = best
            if option["availability"] == "ready":
                budget_inventory[item.name] -= 1
            else:
                budget_components.subtract(option["components_used"])
                if equipped_component := option.get("equipped_component"):
                    worn_now[index] = [
                        name for name in worn_now[index] if canonical_name(name) != canonical_name(equipped_component)
                    ]
            worn_now[index].append(item.name)
            covered.update(item.utility)
            actions.append(option)
            if option.get("preview_required"):
                break

    if actions:
        first = actions[0]
        item = first["item"]
        champion = first["champion"]
        craft = first["availability"] == "craft"
        if equipped_component := first.get("equipped_component"):
            component = first["components_used"][0]
            move = f"{champion}已有{equipped_component}，再给{champion}{component}就能合{item}"
            if first["preview_required"] or first["location"] in ("reference", "owned"):
                move = f"{champion}已有{equipped_component}，先把{component}拖过去看预览，显示{item}再放下"
        elif first["location"] != "board":
            move = f"手里的散件能合{item}，可以考虑留给{champion}" if craft else f"手里的{item}可以考虑留给{champion}"
        else:
            move = f"先合{item}给{champion}" if craft else f"先把{item}给{champion}"
            if first["free_slots"] is None:
                move = f"如果{champion}还有至少{first['slots_needed']}个空装备格，" + move
        rules = {"priority": "equipment_pick", "next": move + "。"}
        if first["reasons"]:
            rules["reason"] = "，".join(first["reasons"][:2]) + "。"
        return {**info, "actions": actions}, rules
    if opts and ranked and ranked[0][1]["wearable"] and ranked[0][0] >= 3:
        best = ranked[0][1]
        next_step = f"{best['item']}可以优先考虑给{best['champion']}。"
        if best["location"] == "bench":
            next_step = f"如果这轮会让{best['champion']}上场，{best['item']}可以给他。"
        if best["location"] != "reference" and best["free_slots"] is None:
            condition = "会上场而且" if best["location"] == "bench" else ""
            next_step = f"如果{best['champion']}{condition}还有至少{best['slots_needed']}个空装备格，可以考虑给{best['item']}。"
        return info, {"priority": "equipment_reference", "next": next_step}
    if opts and ranked:
        choice = ranked[0][1]
        reason = choice["reasons"][0] if choice["reasons"] else "目前能核对到的技能和效果缺少直接搭配依据。"
        return info, {"priority": "equipment_reference", "next": reason}
    if requested:
        if all(build["free_slots"] == 0 for build in info["builds"]):
            return info, {"priority": "equipment_reference", "next": f"{champions[0].name}的装备格已经满了。"}
        first = info["builds"][0]["builds"][0]
        return info, {
            "priority": "equipment_reference",
            "next": f"{champions[0].name}可以参考{'、'.join(first['items'])}。" if first["items"]
            else f"暂时找不到适合{champions[0].name}的出装参考。",
        }
    question = "你手里还有哪些可以分配的成装和散件？" if not inventory and not components else "你这轮想优先补哪个弈子的装备？"
    return info, {"priority": "equipment_clarify", "question": question}
