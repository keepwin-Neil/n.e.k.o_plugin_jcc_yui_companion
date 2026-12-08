"""Combine confirmed holdings, bench upgrades, and a gold floor for a chase."""

import re

from .knowledge import normalize
from .personas import DEFAULT_PERSONA, PERSONAS, Persona
from .pool import HOLDINGS_SCHEMA, holdings
from .pool import TOOL_PARAMETERS as POOL_PARAMETERS

CHASE_TTL = {
    "champion": None,
    "target_stars": None,
    "own": 55,
    "opponents": 40,
    "starting_copies": 180,
    "gold_floor": 100,
    "match_gold_floor": None,
    "purchase_cost": 180,
    "shop_unlocked": 180,
}
ROUND_BOUND_CHASE_FACTS = ("own", "opponents", "gold_floor")
MIN_REFRESH_BUDGET = 2
FIRST_SEARCH_BUDGET = 10
SCHEMA = {
    "type": "object",
    "properties": {
        "champion": POOL_PARAMETERS["properties"]["champion"],
        "target_stars": POOL_PARAMETERS["properties"]["target_stars"],
        "own": {**HOLDINGS_SCHEMA, "description": "场上和备战席的持有总数。重新核对时暂不确定可以填空对象。"},
        "purchase": {
            "type": "object",
            "description": "玩家确认刚买了当前目标的普通单卡，并只提供新增张数时填写。有买完后的持有总数就填 own。",
            "properties": {
                "copies": {"type": "integer", "minimum": 1, "maximum": 128, "description": "实际买进的单卡张数。"},
                "basis": {
                    "type": "string", "pattern": "^[0-9a-f]{12}$",
                    "description": "沿用最近工具结果 facts.chase.own_reference 的原值。没有时先用 chase_count 查询。",
                },
            },
            "required": ["copies", "basis"],
            "additionalProperties": False,
        },
        "opponents": {**HOLDINGS_SCHEMA, "description": "已看到的同行合计。明确没人拿填 copies=0，原有数字已不确定填空对象。"},
        "starting_copies": POOL_PARAMETERS["properties"]["starting_copies"],
        "gold_floor": {
            "type": "integer", "minimum": 0, "maximum": 999,
            "description": "只限当前回合的留钱底线，优先于追这张牌期间的底线。仅在玩家指定本轮预算时填写。",
        },
        "match_gold_floor": {
            "type": "integer", "minimum": 0, "maximum": 999,
            "description": "追这个目标期间的留钱底线。玩家明确说本局追这张牌时要留多少钱才填写。",
        },
        "clear_match_gold_floor": {
            "type": "boolean",
            "description": "玩家明确取消追这个目标期间的留钱底线时填 true。",
        },
        "purchase_cost": {
            "type": "integer", "minimum": 1, "maximum": 20,
            "description": "玩家确认的实际单张买价，图鉴费用和实际买价不同时填写。",
        },
        "shop_unlocked": {
            "type": "boolean", "description": "玩家明确确认目标牌已解锁或还没解锁时填写。",
        },
        "clear": {"type": "boolean", "description": "玩家明确表示放弃当前追牌目标时填 true。"},
    },
    "additionalProperties": False,
    "description": "本局的追牌目标。继续问还追不追时可省略已记住的牌名和目标星级。换目标时给出新弈子名。",
}


def clean_chase(raw: dict) -> dict:
    if raw.get("clear") is True:
        return {"clear": True}
    facts = {}
    name = raw.get("champion")
    if isinstance(name, str) and normalize(name.strip()[:36]):
        facts["champion"] = name.strip()[:36]
    stars = raw.get("target_stars")
    if type(stars) is int and stars in (2, 3):
        facts["target_stars"] = stars
    for field in ("own", "opponents"):
        if field in raw:
            copies, valid = holdings(raw[field])
            facts[field] = copies if valid else None
    if "purchase" in raw and "own" not in facts:
        supplied = raw["purchase"]
        purchase = {}
        if isinstance(supplied, dict):
            copies, basis = supplied.get("copies"), supplied.get("basis")
            if type(copies) is int and 1 <= copies <= 128 and isinstance(basis, str) and re.fullmatch(r"[0-9a-f]{12}", basis):
                purchase = {"copies": copies, "basis": basis}
        facts["purchase"] = purchase
    for field, low, high in (
        ("starting_copies", 1, 128),
        ("gold_floor", 0, 999),
        ("match_gold_floor", 0, 999),
        ("purchase_cost", 1, 20),
    ):
        value = raw.get(field)
        if type(value) is int and low <= value <= high:
            facts[field] = value
    if raw.get("clear_match_gold_floor") is True:
        facts["match_gold_floor"] = None
    unlocked = raw.get("shop_unlocked")
    if type(unlocked) is bool:
        facts["shop_unlocked"] = unlocked
    return facts


def ready_bench_move(facts: dict, synergies: dict) -> str | None:
    if synergies.get("stale") or synergies.get("has_uncertainty"):
        return None
    for option in synergies.get("bench_options", ()):
        if option["losses"]:
            continue
        gains = [item for item in option["gains"] if not item["unique"]]
        if not gains:
            continue
        gain = gains[0]
        if option.get("remove") is None and facts.get("open_slots", 0) > 0:
            return f"把备战席的{option['add']}补上去，开到 {gain['to']} {gain['name']}。"
        if (
            facts.get("open_slots") == 0
            and option["remove_stars"] == 1
            and (option.get("add_stars") or 0) >= 2
        ):
            return f"可以用备战席的{option['add']}换下一星{option['remove']}，开到 {gain['to']} {gain['name']}。"
    return None


def chase_count_advice(plan: dict, pool: dict) -> dict:
    name = pool.get("champion") or plan.get("champion")
    if not name:
        return {"priority": "clarify", "question": "你在追哪名弈子？"}
    if plan.get("own") is None:
        return {"priority": "clarify", "question": f"你场上和备战席一共有几张{name}？"}
    if pool.get("forms_need_confirmation"):
        return {"priority": "clarify", "question": f"你追的是哪种形态的{name}？"}
    message = f"你现在有 {plan['own']} 张{name}。"
    if plan.get("target_stars") is None:
        return {"priority": "chase_count", "next": message, "question": "你是要补两星，还是追三星？"}
    needed = pool["needed_for_target"]
    stars = plan["target_stars"]
    if needed:
        message += f"合 {stars} 星还差 {needed} 张。"
    else:
        message += f"已经够合 {stars} 星了。"
    remaining = pool.get("remaining_at_most") if plan.get("starting_copies") is not None or not pool.get("stale") else None
    if remaining is not None:
        message += f"按已报占用，牌库最多还剩 {remaining} 张。"
    if pool.get("status") == "inconsistent_counts":
        return {
            "priority": "chase_count", "next": message,
            "question": "已报占用超过了牌库基数。能核对一下这些牌的来源和总数吗？",
        }
    return {"priority": "chase_count", "next": message}


def chase_advice(
    facts: dict, pool: dict, synergies: dict, pace: dict, *, persona: Persona = PERSONAS[DEFAULT_PERSONA],
) -> dict:
    plan = facts.get("chase", {})
    name = pool.get("champion") or plan.get("champion")
    target = plan.get("target_stars")
    needed = pool.get("needed_for_target")
    remaining = pool.get("remaining_at_most") if plan.get("starting_copies") is not None or not pool.get("stale") else None
    immediate = ready_bench_move(facts, synergies)

    if not name or not target:
        question = "你想追哪张牌、目标几星？" if not name else f"{name}是想补两星，还是追三星？"
        return {"priority": "clarify", "question": question}
    if pool.get("status") == "inconsistent_counts":
        return {"priority": "clarify", "question": "已报的张数超过了牌库基数。能确认这些都是同一张弈子的普通底牌吗？"}
    if pool.get("status") == "not_found":
        return {"priority": "clarify", "question": f"图鉴里没找到「{name}」。能给我看一下弈子的全名吗？"}
    if pool.get("forms_need_confirmation"):
        return {"priority": "clarify", "question": f"你说的是哪种形态的{name}？"}
    if needed is None:
        return {"priority": "clarify", "question": f"你场上和备战席加起来一共有几张{name}？"}
    if needed == 0:
        return {"priority": "target_reached", "next": f"{name}的牌数够合{target}星了，先把升星收益用上场。"}

    if remaining is not None and remaining < needed:
        return {
            "priority": "stop_chasing",
            "next": f"先停搜{name}。" + (immediate or "用现有两星和装备把本轮战力提起来。"),
            "reason": f"按这个牌库基数和已报占用，最多剩 {remaining} 张，合 {target} 星还需要 {needed} 张。",
            "recheck": "同行卖牌或出局、你确认还有其他牌源时，再用新的占用量算一遍。",
        }
    if plan.get("shop_unlocked") is False:
        return {
            "priority": "unlock_first",
            "next": immediate or f"先做{name}的解锁条件，完成后再考虑刷商店。",
            "recheck": "商店开始能刷到这张牌后，再看金币和追牌差额。",
        }

    pressure = pace["priority"] in ("survive", "stabilize", "improve_board", "recheck_after_upgrade")
    if immediate or (pressure and (target == 3 or needed > 1)):
        reason = "现在这步不用花金币就能提升战力。" if immediate else "当前先保住血量。"
        return {
            "priority": "stabilize_first",
            "next": immediate or "先补能立即上场的两星或成装，等战力稳住再决定追牌。",
            "reason": f"{reason}{name}升 {target} 星还差 {needed} 张。",
            "recheck": "打完下一轮，按新的掉血、金币和同行占用重算。",
        }

    gold = facts.get("gold")
    health = facts.get("health")
    if health is None or gold is None:
        question = "你现在还有多少血？" if health is None else "手头还有多少金币？"
        return {"priority": "clarify", "question": question}
    if pool.get("unlock_conditions") and plan.get("shop_unlocked") is None and pool.get("own_known") == 0:
        return {"priority": "clarify", "question": f"{name}在你这局解锁了吗？"}

    floor = plan.get("gold_floor", plan.get("match_gold_floor"))
    if floor is None:
        if pressure:
            floor = 10
        else:
            floor = 30 if health >= 50 else 20
    cost = plan.get("purchase_cost") or (None if pool.get("stale") else pool.get("cost"))
    buying = needed * cost if cost is not None else None
    budget = max(0, gold - floor)
    budget_info = {"stop_gold": floor, "gold_above_floor": budget}
    refresh_budget = None
    if buying is not None:
        refresh_budget = max(0, budget - buying)
        budget_info.update(reserve_for_purchases=buying, spending_on_refreshes=refresh_budget)
    if budget < MIN_REFRESH_BUDGET or (refresh_budget is not None and refresh_budget < MIN_REFRESH_BUDGET):
        return {
            "priority": "hold_gold",
            "next": f"先停搜，留住 {floor} 金币这条线。商店正好来牌时再看能不能直接买。",
            "reason": "留出买目标牌的金币后，这一轮能拿来刷商店的钱很少。",
            "recheck": "有新收入或下一轮掉血压力变化时再定预算。",
            **budget_info,
        }
    if target == 3 and (remaining is None or remaining <= needed):
        return {
            "priority": "avoid_forcing",
            "next": f"先留钱，顺手拿{name}，这轮别为了三星连着刷。",
            "reason": (
                "当前版本的单卡总量还需要确认，牌库剩余上限算不出来。"
                if remaining is None else f"按已知占用最多只剩 {remaining} 张，需要的 {needed} 张几乎全得抽到。"
            ),
            "recheck": "确认牌库基数或同行有新变化后重新算。",
            **budget_info,
        }
    if refresh_budget is None:
        return {"priority": "clarify", "question": f"{name}现在商店里一张要多少金币？"}
    limit = persona.first_search_limit or FIRST_SEARCH_BUDGET
    if (
        persona.one_away_search_limit and not pressure and facts.get("round")
        and health >= 50 and target == 3 and needed == 1
        and remaining is not None and remaining >= 3 and plan.get("opponents") is not None
    ):
        limit = persona.one_away_search_limit
    first_budget = min(refresh_budget, limit)
    reason = f"还差 {needed} 张。" + (f"按已知信息最多还剩 {remaining} 张。" if remaining is not None else "剩余牌数待确认。")
    if first_budget < min(refresh_budget, FIRST_SEARCH_BUDGET):
        reason += "先少量试搜，给下一轮留出调整空间。"
    elif first_budget > FIRST_SEARCH_BUDGET:
        reason += "这轮血量有余裕，可以多试几次争取补齐三星。"
    return {
        "priority": "bounded_roll",
        "next": f"可以先用最多 {first_budget} 金币刷{name}，另留 {buying} 金币买牌，守住 {floor} 金币的底线。",
        "reason": reason,
        "recheck": "凑够或用完这次刷新预算就停。发现更多同行或下一场掉血变多时，先重新判断。",
        "first_search_gold": first_budget,
        **budget_info,
    }
