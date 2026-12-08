"""Choose the next move from confirmed match facts and known opportunities."""

from __future__ import annotations

from collections.abc import Callable

from .catalogue_entries import NameKey, canonical_name
from .chase import chase_advice, ready_bench_move
from .match_input import CONFLICT_LABELS, round_key
from .personas import DEFAULT_PERSONA, PERSONAS, Persona
from .pool import copy_estimate
from .shop import compare_turn


def pace_advice(facts: dict, focus: str) -> dict:
    health = facts.get("health")
    gold = facts.get("gold")
    damage = facts.get("last_loss_damage")
    stage = round_key(facts["round"])[0] if facts.get("round") else None
    pairs = facts.get("pairs", ())
    level_up_cost = facts.get("level_up_cost")

    if health == 0:
        return {"priority": "ended", "next": "这局可以开始复盘。"}
    if focus == "synergy":
        if not facts.get("board") and not facts.get("trait_targets"):
            return {"priority": "clarify", "question": "现在场上有哪些弈子？也可以直接告诉我你想凑哪条羁绊。"}
        return {
            "priority": "synergy",
            "next": "先看手头的牌能不能开出下一档，再检查换人是否会让已有羁绊掉档。",
            "recheck": "确认有空位或能承受换下弈子的战力差时再换。",
        }
    if focus == "position":
        return {
            "priority": "position",
            "next": "先找上一轮最先被打掉的关键弈子，围绕它调整一个位置，再看下一场对战。",
            "question": "对面的主要威胁从哪一侧切进来？",
        }

    if health is None and focus != "lineup":
        return {"priority": "clarify", "question": "现在还剩多少血？"}
    close_to_elimination = health is not None and damage is not None and health <= 2 * damage
    if health is not None and (health <= 15 or close_to_elimination):
        return {
            "priority": "survive",
            "next": (
                f"先在当前人口找能马上上场的{'、'.join(pairs[:2])}升星。"
                if pairs and (gold is None or gold >= 2)
                else "先把可用成装和最高即时战力上场，金币够时再考虑眼下能提升的牌。"
            ),
            "reason": "当前血量给的容错很少，延后提升可能来不及。",
            "recheck": "补到关键升星或打完下一轮就重新看掉血和余钱。",
        }
    if health is not None and health <= 30 and ((stage or 0) >= 4 or facts.get("loss_streak", 0) >= 2):
        if upgraded := facts.get("upgraded"):
            return {
                "priority": "recheck_after_upgrade",
                "next": f"先收手，把刚升星的{'、'.join(upgraded[:2])}上场，看一轮战力。",
                "recheck": "如果补强后还是掉大血，再按剩余金币和下一个能升星的点决定要不要继续搜。",
            }
        return {
            "priority": "stabilize",
            "next": "优先小搜已听牌的前排或主 C，升级拿到即时战力后先停手。" if pairs and (gold is None or gold >= 2)
            else "先用能上场的牌和能用的装备稳一下，点出具体的战力缺口再决定花钱。",
            "reason": "当前掉血压力已经值得先处理，搜牌的收益取决于手上有没有可升级的牌。",
            "recheck": "下一轮仍掉大血，再根据新血量决定是否加大投入。",
            **({"question": "前排或主 C 有没有差一张就到两星的牌？"} if "pairs" not in facts else {}),
        }
    if focus == "lineup":
        return {
            "priority": "match_board",
            "next": "先沿着已经来牌、且能拿到合适装备的主 C 走，比较另一条还能转的路线。",
            "recheck": "关键牌迟迟不来，或手上成装更贴另一位主 C 时再考虑转。",
        }
    if stage is None and (health or 0) <= 40:
        return {"priority": "clarify", "question": "现在是第几阶段、哪一回合？"}
    if gold is None:
        return {"priority": "clarify", "question": "手头还有多少金币？"}
    if (stage or 0) >= 5 and (damage or 0) >= 10:
        return {
            "priority": "improve_board",
            "next": "先把金币用在能兑现的提升，例如前排升星或补上已经在手里的关键弈子。",
            "recheck": "处理完最明显的缺口后，再判断是否留金币上人口。",
        }
    if level_up_cost is not None and (health or 0) >= 45 and gold - level_up_cost >= 25:
        return {
            "priority": "level_if_useful",
            "next": f"升人口后还剩 {gold - level_up_cost} 金币。能立刻补关键羁绊或强力弈子就可以升。",
            "recheck": "多出来的位置暂时放不进有用的牌，可以等一轮。",
        }
    return {
        "priority": "save",
        "next": "当前可以先留钱，只买能立即提升战力的牌。准备下一次升人口或搜牌所需的金币。",
        "recheck": "如果下一轮突然掉大血，或已经攒出两个关键对子，就重新判断。",
    }


def turn_advice(
    facts: dict, focus: str, references: dict, offers: list[dict], wants_chase: bool,
    *, persona: Persona = PERSONAS[DEFAULT_PERSONA], name_key: NameKey = canonical_name,
) -> dict:
    pace = pace_advice(facts, focus)
    if pace["priority"] == "ended":
        return pace
    synergies = references.get("official_synergies", {})
    if focus == "synergy" and (move := ready_bench_move(facts, synergies)):
        return {"priority": "synergy", "next": move}
    rules = pace
    if wants_chase:
        chase = facts.get("chase", {})
        pool = references.get("official_pool")
        if not pool or pool["status"] == "unavailable":
            pool = copy_estimate(chase.get("own"), chase.get("opponents"), chase.get("starting_copies"),
                                 chase.get("target_stars"))
        rules = chase_advice(facts, pool, synergies, pace, persona=persona)
    if focus in ("auto", "tempo", "chase"):
        return compare_turn(facts, synergies, offers, rules, pace, name_key=name_key)
    return rules


def confirm_number(facts: dict, conflicts: dict, rules: dict, recommend: Callable[[dict], dict]) -> dict:
    if not conflicts:
        return rules

    def decision_changes(values: dict) -> bool:
        updated = recommend({**facts, **values})
        keys = ("priority", "next", "question", "stop_gold", "contenders", "option_index")
        return any(updated.get(key) != rules.get(key) for key in keys)

    affected = next(
        (key for key in CONFLICT_LABELS if key in conflicts and decision_changes({key: conflicts[key]})),
        None,
    )
    if affected is None and len(conflicts) > 1 and decision_changes(conflicts):
        affected = "health"
    if affected is None:
        return rules
    label = CONFLICT_LABELS[affected]
    return {
        "priority": "confirm_number",
        "question": f"你刚才报的{label}是 {facts[affected]}，截图读到 {conflicts[affected]}。现在是多少？",
    }
