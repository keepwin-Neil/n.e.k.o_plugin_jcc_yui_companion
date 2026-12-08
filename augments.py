"""Compare the augments offered in the current selection."""

import re

from .knowledge import AUGMENT_RARITY, Record, augment_name_key, canonical_name, clean, match_augments, normalize
from .personas import DEFAULT_PERSONA, PERSONAS, Persona

NEEDS = ("稳血", "前排", "输出", "装备", "经济", "升人口")
OPTIONS_SCHEMA = {
    "type": "array",
    "maxItems": 3,
    "description": "当前强化面板上实际提供的选项。全名保留 I、II、+、++，只填玩家报出或画面看清的选项。",
    "items": {
        "type": "object",
        "properties": {
            "name": {"type": "string", "maxLength": 60},
            "rarity": {"type": "string", "enum": list(AUGMENT_RARITY.values()), "description": "实际看到的颜色，未知时省略。"},
            "effect": {
                "type": "string", "maxLength": 550,
                "description": "填写本次读清或玩家明确报出的完整效果。同名变体需要用具体数值或效果区分。",
            },
        },
        "required": ["name"],
        "additionalProperties": False,
    },
}

ANSWER_GUIDE = (
    "每个 entries 项都是这次报出的候选。用名字讲首选和最影响选择的理由。"
    "结合候选的 effect 和 comparison 里的取舍，只有资料支持时才引用准确数值。"
    "规则给 clarify 或 confirm_number 时，优先问 question。partial_panel 为真时，只给已核对选项之间的建议。"
    "unresolved_options 是效果未核实的候选。保留这个条件，位置仅用于玩家确认的完整面板。"
    "比较时结合 facts 中主C、阵容、装备和血量，按已确认的情况说明收益。"
    "effect_source 标为对局说明时按玩家给出的条件比较，标为上次查询时说明资料可能已更新。"
    "已选强化只来自玩家确认。推荐后由玩家选择，选完可记下实际选择。"
)

EFFECT_TAGS = {
    "前排": r"护甲|魔法抗性|护盾|伤害减免|减伤|【治疗】|治疗效果|获得[^。]{0,14}生命值|回复[^。]{0,12}生命值",
    "输出": r"攻击速度|法术加成|物理加成|伤害增幅|伤害加成|暴击几率|暴击伤害|【技能暴击】",
    "装备": r"获得[^。]{0,28}(?:基础装备|成装|光明武器|装备宝箱|锻造器|金铲铲|金锅锅)|备战席上的装备|选择[^。]{0,12}神器",
    "经济": r"获得[^。]{0,16}金币|利息|免费[^。]{0,10}(?:刷新|商店)",
    "升人口": r"获得[^。]{0,14}\d+\s*(?:点)?经验|提供[^。]{0,14}\d+\s*(?:点)?经验|购买经验值|人口上限",
}
CONDITIONAL_COMBAT = re.compile(r"在.{0,10}(?:敌人倒下|友军阵亡|击杀)|没有携带任何装备|激活时|每获得.{0,6}利息")
DELAYED = re.compile(r"(?:\d+\s*个?回合.{0,4}孵化|(?:玩家(?:对战|战斗)|战斗)回合(?:结束|开始)时|在与玩家的战斗后|每获得.{0,6}利息|[数\d]+个.{0,8}回合(?:之)?后)")
TEAM_SKILL_CRIT = re.compile(r"(?:己方|你的队伍|你的弈子们)获得[^。]{0,60}【技能暴击】")
FREE_REFRESH = re.compile(r"免费(?:的)?(?:商店)?刷新|刷新(?:商店)?(?:变为|变成|改为|是)免费")


def clean_options(values: list) -> tuple[dict, ...]:
    options = []
    for raw in values[:3]:
        if isinstance(raw, str):
            raw = {"name": raw}
        if not isinstance(raw, dict) or not isinstance(raw.get("name"), str):
            continue
        name = clean(raw["name"])[:60]
        if not normalize(name):
            continue
        option = {"name": name}
        if raw.get("rarity") in AUGMENT_RARITY.values():
            option["rarity"] = raw["rarity"]
        if isinstance(raw.get("effect"), str) and (effect := clean(raw["effect"])[:550]):
            option["effect"] = effect
        options.append(option)
    return tuple(options)


def resolve_option(option: dict, records: list[Record], stale: bool) -> dict:
    name = option["name"]
    reported_effect = option.get("effect")
    matches = match_augments(name, records, option.get("rarity"))
    if reported_effect:
        matching_effect = [row for row in matches if normalize(row.facts["effect"]) == normalize(reported_effect)]
        if not matching_effect:
            return {**option, "effect_source": "对局说明"}
        matches = matching_effect
    distinct = {(row.name, row.facts["effect"], row.facts["rarity"]): row for row in matches if row.facts["effect"]}
    if len(distinct) == 1:
        match = next(iter(distinct.values()))
        if reported_effect or augment_name_key(match.name) == augment_name_key(name):
            return {**match.result(), "effect_source": "上次查询" if stale else "金铲铲官网"}
    if distinct:
        variants = [row.result() for row in distinct.values()]
        return {"name": name, "variants": variants[:4]}
    return {"name": name}


def existing_skill_crit(picks: list[dict], gear: list[str], equipment: dict) -> str:
    for pick in picks:
        if TEAM_SKILL_CRIT.search(pick.get("effect", "")):
            return pick["name"]
    equipped = {canonical_name(item) for item in gear}
    for row in equipment.values():
        name = clean(row.get("name"))
        if canonical_name(name) in equipped and "【技能暴击】" in clean(row.get("desc")):
            return name
    return ""


def _under_pressure(facts: dict, stage: int) -> bool:
    health = facts.get("health")
    damage = facts.get("last_loss_damage")
    return health is not None and (
        health <= 20 or (stage >= 4 and health <= 30) or (damage is not None and health <= 2 * damage)
    )


def rate_option(entry: dict, facts: dict, active_traits: list[str], skill_crit: str) -> tuple[int, dict]:
    effect = entry["effect"]
    tags = {tag for tag, pattern in EFFECT_TAGS.items() if re.search(pattern, effect)}
    combat = bool(tags & {"前排", "输出"})
    conditional = bool(CONDITIONAL_COMBAT.search(effect))
    delayed = bool(DELAYED.search(effect))
    health = facts.get("health")
    stage = int(facts.get("round", "0-0").split("-", 1)[0])
    under_pressure = _under_pressure(facts, stage)
    early_healthy = health is not None and health >= 60 and 0 < stage <= 3
    score = int(combat and not conditional)
    notes = []

    if under_pressure and combat and not conditional and not delayed:
        score += 4
        notes.append("血量紧张，这项能给当前棋盘即时战力。")
    if under_pressure and delayed:
        score -= 2
        notes.append("这项有收益需要等后续回合兑现。")
    if early_healthy and tags & {"经济", "升人口"} and not combat:
        score += 3
        notes.append("当前血量有余裕，前期有更多回合兑现发育收益。")

    need = facts.get("augment_need")
    if need in tags or (need == "稳血" and combat):
        score += 3 if not conditional and not delayed else 1
        notes.append(f"符合你这轮的需求（{need}）。")

    relevant_traits = {
        normalize(name).removesuffix("羁绊"): name.removesuffix("羁绊")
        for name in [*facts.get("trait_targets", ()), *active_traits]
    }
    trait_mentions = {normalize(name).removesuffix("纹章") for name in re.findall(r"【([^】]+)】", effect)}
    if matching_traits := sorted(trait_mentions & relevant_traits.keys()):
        score += 2
        notes.append(f"效果和你这局的{relevant_traits[matching_traits[0]]}有关，留意开档条件。")

    if skill_crit and TEAM_SKILL_CRIT.search(effect):
        score -= 2
        notes.append(f"{skill_crit}已提供技能暴击，可以比较追加暴击属性和其他弈子的收益。")

    if conditional:
        notes.append("这项效果有生效条件，按面板核对。")
    if not notes and combat:
        notes.append("收益可以直接用在当前一场战斗。")
    return score, {"name": entry["name"], "tags": [tag for tag in EFFECT_TAGS if tag in tags], "notes": notes}


def _matches_preference(entry: dict, comparison: dict, preference: str) -> bool:
    effect = entry["effect"]
    if DELAYED.search(effect) or CONDITIONAL_COMBAT.search(effect):
        return False
    if preference == "免费刷新":
        return bool(FREE_REFRESH.search(effect))
    return preference in comparison["tags"]


def selection_rules(reference: dict, facts: dict, *, persona: Persona = PERSONAS[DEFAULT_PERSONA]) -> dict:
    if facts.get("health") == 0:
        return {"priority": "ended", "next": "这局可以开始复盘。"}
    entries = reference.get("entries", [])
    if not entries:
        return {"priority": "clarify", "question": "这轮强化面板上是哪几个选项？"}
    known = [(index, entry) for index, entry in enumerate(entries, start=1) if entry.get("effect")]
    unresolved = [entry["name"] for entry in entries if not entry.get("effect")]
    if len(known) < 2:
        if unresolved:
            return {"priority": "clarify", "question": f"能看清「{unresolved[0]}」的全名或效果吗？"}
        return {"priority": "clarify", "question": f"除了{entries[0]['name']}，你还在考虑哪个强化？"}
    distinct = {(augment_name_key(entry["name"]), normalize(entry["effect"])) for _, entry in known}
    if len(distinct) != len(known):
        return {"priority": "clarify", "question": "有两项显示了相同的名字和效果，能核对一下候选吗？"}

    active_traits = reference.get("active_traits", [])
    skill_crit = reference.get("skill_crit_source", "")
    scored = []
    for index, entry in known:
        score, comparison = rate_option(entry, facts, active_traits, skill_crit)
        scored.append((score, index, entry, comparison))
    scored.sort(key=lambda item: item[0], reverse=True)
    best_score, position, best, comparison = scored[0]
    panel = {
        "partial_panel": len(known) < 3,
        "comparison": [item for _, _, _, item in scored],
    }
    if unresolved:
        panel["unresolved_options"] = unresolved
    preference_reason = ""
    if best_score == scored[1][0]:
        tied = [item for item in scored if item[0] == best_score]
        preferred = []
        if (
            persona.augment_preference and not panel["partial_panel"] and not reference.get("stale")
            and (round_ := facts.get("round")) and facts.get("health") is not None and not facts.get("augment_need")
            and not _under_pressure(facts, int(round_.split("-", 1)[0]))
        ):
            preferred = [item for item in tied if _matches_preference(item[2], item[3], persona.augment_preference)]
        if len(preferred) != 1:
            return {
                **panel,
                "priority": "compare_augments",
                "contenders": [entry["name"] for _, _, entry, _ in tied],
                "next": "已核对的候选差距很小，按你这轮想补的战力或经济来选。",
            }
        _, position, best, comparison = preferred[0]
        preference_reason = f"候选收益接近，{persona.label}会先考虑{persona.augment_preference}。"
    advice = {
        **panel,
        "priority": "augment_pick",
        "option": best["name"],
        "effect": best["effect"],
        "next": f"已核对的选项里，先考虑 {best['name']}。" if panel["partial_panel"] else f"首选 {best['name']}。",
    }
    if len(entries) == 3:
        advice["option_index"] = position
    if preference_reason:
        advice["reason"] = preference_reason
    elif comparison["notes"]:
        advice["reason"] = comparison["notes"][0]
    return advice
