"""Shared-pool questions grounded in the current 金铲铲之战 season."""

from __future__ import annotations

import re
from collections import Counter

from .catalogue import Season, clean
from .catalogue_entries import catalogue_cost, champion_name_and_form, champion_traits, matching_forms, name_key_for
from .prompts import POOL_GUIDE
from .season_rules import rules_for

HOLDINGS_SCHEMA = {
    "type": "object",
    "properties": {
        "copies": {"type": "integer", "minimum": 0, "maximum": 128, "description": "已确认的单张等价总数。"},
        "stars": {
            "type": "array", "maxItems": 32,
            "items": {"type": "integer", "enum": [1, 2, 3]},
            "description": "逐只填写合成自普通单卡的弈子星级。二星算 3 张，三星算 9 张。排除临时升星和分身。",
        },
    },
    "additionalProperties": False,
}
TOOL_PARAMETERS = {
    "type": "object",
    "properties": {
        "champion": {"type": "string", "description": "要查的单个弈子名，有具体形态时一并填写，例如 K/DA 阿卡丽。"},
        "cost": {"type": "integer", "minimum": 1, "maximum": 10, "description": "要查看的费用档。"},
        "other_mode": {
            "type": "string", "maxLength": 36,
            "description": "玩家明确说在查非常规赛季玩法时填模式名，例如双人作战。本赛季常规玩法省略。",
        },
        "own": {**HOLDINGS_SCHEMA, "description": "玩家确认自己有多少。未知就省略，明确没有就填 copies=0。"},
        "opponents": {**HOLDINGS_SCHEMA, "description": "已看到的其他玩家合计数量。看不到的部分不要猜。"},
        "starting_copies": {
            "type": "integer", "minimum": 1, "maximum": 128,
            "description": "仅在玩家亲口提供本模式的单卡总量或提出假设时填写。",
        },
        "target_stars": {"type": "integer", "enum": [2, 3], "description": "玩家明确要追的目标星级。"},
    },
    "additionalProperties": False,
}


def holdings(value: object) -> tuple[int | None, bool]:
    if value is None:
        return None, True
    if not isinstance(value, dict):
        return None, False
    copies = value.get("copies")
    if "copies" in value and (type(copies) is not int or not 0 <= copies <= 128):
        return None, False
    stars = value.get("stars")
    if "stars" not in value:
        return copies, True
    if not isinstance(stars, list) or len(stars) > 32:
        return None, False
    if any(type(star) is not int or not 1 <= star <= 3 for star in stars):
        return None, False
    converted = sum(3 ** (star - 1) for star in stars)
    return (converted, True) if copies is None or copies == converted else (None, False)


def copy_estimate(own: int | None, opponents: int | None, total: int | None,
                  target_stars: int | None) -> dict:
    estimate = {"status": "ok", "own_known": own, "opponents_seen": opponents}
    needed = None
    if target_stars is not None:
        needed = max(0, 3 ** (target_stars - 1) - own) if own is not None else None
        estimate.update(target_stars=target_stars, needed_for_target=needed)
    if total is None or (own is None and opponents is None):
        return estimate

    seen = (own or 0) + (opponents or 0)
    if seen > total:
        return {
            **estimate, "status": "inconsistent_counts",
            "message": "你报的合计已超过这个牌库基数。请确认都是同一弈子，以及有没有特殊来源的牌。",
        }
    upper = total - seen
    estimate["remaining_at_most"] = upper
    if needed is not None:
        estimate["enough_even_at_upper_bound"] = upper >= needed
    return estimate


def reported_pool(champion: str | None, other_mode: str, own: int | None, opponents: int | None,
                  starting_copies: int | None, target_stars: int | None) -> dict:
    return {
        "champion": champion or "",
        "other_mode": other_mode,
        "starting_copies": starting_copies,
        "total_status": "available" if starting_copies is not None else "unverified",
        "total_basis": "玩家给出的基数" if starting_copies is not None else None,
        "answer_guide": POOL_GUIDE,
        **copy_estimate(own, opponents, starting_copies, target_stars),
    }


def catalogue_roster(rows: dict, *, require_cost: bool = True) -> dict[str, dict]:
    return {
        hero_id: row for hero_id, row in rows.items()
        if re.fullmatch(r"1\d+", hero_id) and str(row.get("heroType")) == "0"
        and str(row.get("showHeroTag")) == "1" and clean(row.get("name"))
        and (not require_cost or catalogue_cost(row))
    }


def report(
    season: Season, data: dict[str, dict], *, champion: str | None, cost: int | None,
    own: int | None, opponents: int | None, starting_copies: int | None, target_stars: int | None,
) -> dict:
    patch = rules_for(season)
    name_key = name_key_for(season)
    roster = catalogue_roster(data["herourl"])
    counts = Counter(catalogue_cost(row) for row in roster.values())
    result = {
        "status": "ok",
        "answer_guide": POOL_GUIDE,
        "catalog_by_cost": [
            {"cost": price, "entries": number}
            for price, number in sorted(counts.items()) if cost is None or price == cost
        ],
        "catalog_source_url": season.urls["herourl"],
    }
    if patch.release_notes:
        result["season_release_notes"] = patch.release_notes
    if not champion:
        published_counts = []
        for hero_id, (total, url, label) in patch.pool_counts.items():
            if hero_id not in roster:
                continue
            row = roster[hero_id]
            price = catalogue_cost(row)
            if cost is None or cost == price:
                published_counts.append({
                    "champion": row["name"], "cost": price, "starting_copies": total,
                    "source_url": url, "label": label,
                })
        result["published_counts"] = published_counts

    candidates = {}
    if champion:
        affiliations = data.get("raceurl", {}) | data.get("joburl", {})
        candidates = matching_forms(champion, "", roster, champion_traits(roster, affiliations), name_key)
        if not candidates:
            return {**result, "status": "not_found", "message": f"本赛季官网图鉴未查到「{champion}」。"}

    reference = None
    if len(candidates) == 1:
        hero_id, form = next(iter(candidates.items()))
        row = roster[hero_id]
        result["champion"] = row["name"]
        result["cost"] = catalogue_cost(row)
        if form:
            result["form"] = form
            base, _ = champion_name_and_form(row["name"])
            result["champion"] = f"{form} {base}"
        reference = patch.pool_counts.get(hero_id)
        mission = data.get("missionurl", {}).get(hero_id, {})
        tasks = mission.get("mission", ())
        if isinstance(tasks, list):
            conditions = [clean(task.get("desc")) for task in tasks if isinstance(task, dict) and task.get("show") in (1, "1")]
            if conditions:
                result["unlock_conditions"] = conditions[:3]
                result["unlock_source_url"] = season.urls["missionurl"]
    elif candidates:
        result["champion"] = champion_name_and_form(roster[next(iter(candidates))]["name"])[0]
        result["cost_by_form"] = sorted({catalogue_cost(roster[hero_id]) for hero_id in candidates})
        result["forms_need_confirmation"] = True
        result["forms"] = list(dict.fromkeys(form for form in candidates.values() if form))

    if reference:
        total, url, label = reference
        result["published_reference"] = {"starting_copies": total, "source_url": url, "label": label}
    if starting_copies is not None:
        total, basis = starting_copies, "玩家给出的基数"
    elif reference:
        total, basis = reference[0], reference[2]
    else:
        total, basis = None, None
    result.update(
        starting_copies=total,
        total_basis=basis,
        total_status="available" if total is not None else "unverified",
    )
    result.update(copy_estimate(own, opponents, total, target_stars))
    return result
