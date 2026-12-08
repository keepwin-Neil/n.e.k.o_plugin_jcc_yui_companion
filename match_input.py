"""Validate the coach tool's inputs and clean reported match facts."""

from __future__ import annotations

import re
import unicodedata

from .augments import NEEDS as AUGMENT_NEEDS
from .augments import OPTIONS_SCHEMA as AUGMENT_OPTIONS_SCHEMA
from .augments import clean_options
from .chase import SCHEMA as CHASE_SCHEMA
from .chase import clean_chase
from .equipment import REQUEST_SCHEMA as EQUIPMENT_REQUEST_SCHEMA
from .knowledge import AUGMENT_RARITY, clean, normalize
from .recap import REVIEW_SCHEMA, clean_review
from .screen_context import SCREEN_CONTEXT_SCHEMA
from .shop import SHOP_SCHEMA, clean_shop
from .synergies import MEMBER_LIMITS, MEMBER_SCHEMA, clean_members

NUMBERS = {
    "health": (0, 999, "当前血量"),
    "gold": (0, 999, "当前金币"),
    "level": (1, 20, "当前人口等级"),
    "level_up_cost": (1, 999, "从现在升到下一级还需要的金币"),
    "last_loss_damage": (1, 999, "玩家确认上一场玩家对战实际掉了多少血"),
    "loss_streak": (0, 30, "当前连败场数"),
    "open_slots": (0, 12, "玩家确认的空余上场位置，满员填 0，未知就省略"),
}
LISTS = {
    "units": (16, "手上或场上的弈子"),
    "pairs": (8, "差一张就能升星且对这轮有用的弈子"),
    "upgraded": (4, "玩家确认刚升星，并已经或马上能上场的弈子"),
    "components": (12, "当前已确认的可用散件清单，相同散件可重复"),
    "items": (12, "当前已确认的空闲成装清单，重复装备分别填写。已经穿上的装备填在弈子身上。"),
    "targets": (3, "玩家正在考虑的主 C 或阵容名"),
    "trait_targets": (4, "玩家想凑到下一档的羁绊名称"),
    "carry_items": (3, "当前主 C 已经穿着的装备。只填玩家确认或截图看清的装备。"),
}
FOCUSES = ("auto", "tempo", "lineup", "position", "synergy", "chase", "chase_count", "augment", "augment_observation", "equipment")
MEMBER_LOCATION = {
    "type": "string", "enum": list(MEMBER_LIMITS),
    "description": "明确在场上填 board，在备战席填 bench。不确定位置就省略。",
}
WORN_FIELDS = ("equipment", "equipment_complete", "emblems")
INVENTORY_FIELDS = ("items", "components", "carry_items")
EQUIPMENT_FACTS = {*MEMBER_LIMITS, *INVENTORY_FIELDS}
STAR_UPDATE_SCHEMA = {
    "type": "object",
    "properties": {
        **{key: MEMBER_SCHEMA["properties"][key] for key in ("name", "stars", "form")},
        "location": MEMBER_LOCATION,
    },
    "required": ["name", "stars"],
    "additionalProperties": False,
}
EQUIPMENT_UPDATE_SCHEMA = {
    "type": "object",
    "properties": {
        **{key: MEMBER_SCHEMA["properties"][key] for key in ("name", "form", "equipment_complete")},
        "location": MEMBER_LOCATION,
        "equipment": {
            **MEMBER_SCHEMA["properties"]["equipment"],
            "description": "变动后确认还穿着的装备。确定空装时填 [] 并将 equipment_complete 设为 true。",
        },
        "emblems": {
            **MEMBER_SCHEMA["properties"]["emblems"],
            "description": "变动后仍穿着的纹章清单。确认拆掉唯一一枚纹章时填 []。只更新纹章时省略 equipment。",
        },
    },
    "required": ["name"],
    "additionalProperties": False,
}

CONFLICT_LABELS = {"health": "血量", "gold": "金币"}
TOOL_PARAMETERS = {
    "type": "object",
    "properties": {
        "focus": {
            "type": "string",
            "enum": list(FOCUSES),
            "description": (
                "chase 判断要不要继续追牌、搜到多少停。玩家说「还追吗」时，即使没有重复牌名也用 chase。"
                "chase_count 更新追牌张数或查还差几张，沿用当前追牌目标。"
                "tempo 查存钱、搜牌或升人口。lineup 查阵容。equipment 查弈子出装、比较装备或按现有散件建议合成。position 聊站位。"
                "synergy 算羁绊档位和补位。augment 比较当前强化候选。augment_observation 记录实际看到的强化或刷新。"
                "auto 根据局势给下一步。"
            ),
        },
        "equipment": {
            **EQUIPMENT_REQUEST_SCHEMA,
            "description": "focus=equipment 时填写这次想配装的弈子、形态或要比较的装备。事实填 snapshot。",
        },
        "snapshot": {
            "type": "object",
            "properties": {
                "round": {"type": "string", "description": "当前回合，例如 4-2。"},
                **{
                    key: {"type": "integer", "minimum": low, "maximum": high, "description": description}
                    for key, (low, high, description) in NUMBERS.items()
                },
                **{
                    key: {
                        "type": "array", "items": {"type": "string", "maxLength": 36},
                        "maxItems": maximum, "description": description,
                    }
                    for key, (maximum, description) in LISTS.items()
                },
                "board": {
                    "type": "array", "items": MEMBER_SCHEMA, "maxItems": MEMBER_LIMITS["board"],
                    "description": "只填玩家自己在场上的弈子。看图时用于 own_board 备战视角。看不清星级、纹章或形态时省略对应字段。",
                },
                "bench": {
                    "type": "array", "items": MEMBER_SCHEMA, "maxItems": MEMBER_LIMITS["bench"],
                    "description": "已确认可换上场的备战席弈子。",
                },
                "board_complete": {
                    "type": "boolean",
                    "description": "只有明确知道 board 是完整上场名单时才填 true。",
                },
                "star_updates": {
                    "type": "array", "items": STAR_UPDATE_SCHEMA, "maxItems": 4,
                    "description": "玩家确认已记住的弈子变成几星时，只填变化的弈子。位置或形态有关时请注明。",
                },
                "equipment_updates": {
                    "type": "array", "items": EQUIPMENT_UPDATE_SCHEMA, "maxItems": 4,
                    "description": "玩家确认已记住的弈子更换、穿戴或拆下装备时，填写该弈子和变动后的装备或纹章。已知位置或形态时一并填写。",
                },
                "equipment_changed": {
                    "type": "boolean",
                    "description": "玩家确认穿戴的装备有变化但没说清涉及哪名弈子时填 true。有新的库存和装备清单就一起填。",
                },
                "shop": SHOP_SCHEMA,
                "shop_changed": {
                    "type": "boolean",
                    "description": "玩家确认刚刷新商店、买走牌或商店有变化时填 true，并尽量提供新一排确认的来牌。",
                },
                "augment_options": AUGMENT_OPTIONS_SCHEMA,
                "augment_refreshed": {
                    "type": "boolean",
                    "description": "玩家确认实际刷新了强化时填 true。有新的候选就一起填。订正名称或补充效果时省略。",
                },
                "augment_offer_rarity": {
                    "type": "string", "enum": list(AUGMENT_RARITY.values()),
                    "description": "本轮常规强化面板明确显示的档位，须与当前回合对应。",
                },
                "opening_encounter": {
                    "type": "string", "maxLength": 60,
                    "description": "本局玩家报出或画面看清的开场奇遇名字。",
                },
                "augment_need": {
                    "type": "string", "enum": list(AUGMENT_NEEDS),
                    "description": "玩家明确说这轮想补什么，未说明时省略。",
                },
                "augment_picks": {
                    "type": "array", "maxItems": 12, "items": {"type": "string", "maxLength": 60},
                    "description": "追加玩家确认已选的强化。选完当前面板时把 augment_options 填空数组。补报过去的选择用 augment_pick_round。保留 + 和 ++。",
                },
                "augment_pick_round": {
                    "type": "string",
                    "description": "补报以前的强化选择时填选取时的回合，例如 3-2。当前回合新选一项时可省略。",
                },
                "review": REVIEW_SCHEMA,
                "chase": CHASE_SCHEMA,
            },
            "additionalProperties": False,
            "description": "本轮确认的新信息。augment_picks 追加，star_updates 和 equipment_updates 按弈子更新，其他数组更新整份已知清单。",
        },
        "source": {
            "type": "string",
            "enum": ["player", "screen", "example"],
            "description": "player 是玩家口述确认的事实。screen 是刚收到的带编号截图，填写 screen_context。example 用于假设题。",
        },
        "observation_id": {
            "type": "string",
            "description": "source=screen 时填写本次随截图收到的编号。",
        },
        "screen_context": {
            **SCREEN_CONTEXT_SCHEMA,
            "description": "source=screen 时先交代画面视角和归属线索。交战棋子和侦察到的棋子填在这里。",
        },
    },
    "additionalProperties": False,
}
ANSWER_GUIDE = (
    "有需要时简短说什么时候重判断。"
    "把 rules 里的估计当作运营建议，用 facts 说已知事实。"
    "资料不足时只问最会改变决策的一个问题。推荐阵容时检查已有弈子、已完成装备和散件的匹配原因。"
    "rules.priority 是 confirm_number 时，先问 rules.question，等玩家确认后再给操作建议。"
    "number_conflicts 里的读数只在向玩家确认时引用。"
    "商店已有升星牌时，优先使用 rules 给出的购买或替补建议；买完或刷新后只用本轮更新的商店信息。"
    "同一组散件只能用于一件合成。示例、暂存信息与官方阵容攻略的用途要说清楚。"
    "讲羁绊时看 official_synergies。给一个补位选择，解释新档效果、掉档损失和是否需要空位。"
    "追牌决策按 rules 说这一轮怎么做和何时停手。刷新预算已经扣了买牌的钱，牌库上限是按已报占用估的。"
    "facts.chase 里的目标和长期留钱底线可跨回合使用。持有量缺失时，按 rules 询问本轮张数。"
    "已在追牌时，用 chase_count 沿用已报的张数。单独查基础牌库用 jcc_pool。"
    "购买更新需要重新核对时，按 rules 问实际总数。"
    "根据已确认名单估算，count 与 possible_count 不同时优先问星级或形态。"
    "血量紧张时，比较上场即有的战力和已有升星，再谈追羁绊。"
)


def round_key(value: str) -> tuple[int, int]:
    stage, step = value.split("-")
    return int(stage), int(step)


def clean_round(value: object) -> str | None:
    if isinstance(value, str):
        match = re.fullmatch(r"\s*([1-9]\d?)\s*[-–—杠]\s*([1-9]\d?)\s*", unicodedata.normalize("NFKC", value))
        if match:
            return f"{match[1]}-{match[2]}"
    return None


def clean_member_updates(value: object, schema: dict, changes: tuple[str, ...]) -> tuple[dict, ...]:
    updates = []
    for raw in value[:4] if isinstance(value, list) else ():
        if not isinstance(raw, dict):
            continue
        members = clean_members([raw], 1)
        if not members or not any(key in members[0] for key in changes):
            continue
        member = {key: item for key, item in members[0].items() if key in schema["properties"]}
        if any(isinstance(member.get(key), list) and len(member[key]) != len(raw[key]) for key in changes):
            continue
        location = raw.get("location")
        if isinstance(location, str) and location in MEMBER_LIMITS:
            member["location"] = location
        updates.append(member)
    return tuple(updates)


def clean_snapshot(value: object) -> dict:
    if not isinstance(value, dict):
        return {}
    cleaned = {}
    if match_round := clean_round(value.get("round")):
        cleaned["round"] = match_round
    for key, (low, high, _) in NUMBERS.items():
        value_for_field = value.get(key)
        if type(value_for_field) is int and low <= value_for_field <= high:
            cleaned[key] = value_for_field
    for key, (maximum, _) in LISTS.items():
        value_for_field = value.get(key)
        if isinstance(value_for_field, list):
            names = [
                name.strip()[:36] for name in value_for_field[:maximum]
                if isinstance(name, str) and normalize(name.strip()[:36])
            ]
            cleaned[key] = tuple(names if key in ("items", "components") else dict.fromkeys(names))
    for key, maximum in MEMBER_LIMITS.items():
        value_for_field = value.get(key)
        if isinstance(value_for_field, list):
            cleaned[key] = clean_members(value_for_field, maximum)
            if key == "board":
                cleaned["board_complete"] = (
                    value.get("board_complete") is True and len(cleaned[key]) == len(value_for_field)
                )
    if updates := clean_member_updates(value.get("star_updates"), STAR_UPDATE_SCHEMA, ("stars",)):
        cleaned["star_updates"] = updates
    if updates := clean_member_updates(value.get("equipment_updates"), EQUIPMENT_UPDATE_SCHEMA, ("equipment", "emblems")):
        cleaned["equipment_updates"] = updates
    raw_chase = value.get("chase")
    if isinstance(raw_chase, dict) and (chase := clean_chase(raw_chase)):
        cleaned["chase"] = chase
    if isinstance(value.get("shop"), list):
        cleaned["shop"] = clean_shop(value["shop"])
    if value.get("shop_changed") is True:
        cleaned["shop_changed"] = True
    if value.get("equipment_changed") is True:
        cleaned["equipment_changed"] = True
    if isinstance(value.get("augment_options"), list):
        cleaned["augment_options"] = clean_options(value["augment_options"])
    if value.get("augment_refreshed") is True:
        cleaned["augment_refreshed"] = True
    if value.get("augment_offer_rarity") in AUGMENT_RARITY.values():
        cleaned["augment_offer_rarity"] = value["augment_offer_rarity"]
    if encounter := clean(value.get("opening_encounter"))[:60]:
        cleaned["opening_encounter"] = encounter
    if value.get("augment_need") in AUGMENT_NEEDS:
        cleaned["augment_need"] = value["augment_need"]
    if isinstance(value.get("augment_picks"), list):
        names = [
            name.strip()[:60] for name in value["augment_picks"][:12]
            if isinstance(name, str) and normalize(name.strip()[:60])
        ]
        if names:
            cleaned["augment_picks"] = tuple(names)
            if pick_round := clean_round(value.get("augment_pick_round")):
                cleaned["augment_pick_round"] = pick_round
    raw_review = value.get("review")
    if review := clean_review(raw_review):
        if review_round := clean_round(raw_review.get("round")):
            review["round"] = review_round
        cleaned["review"] = review
    return cleaned
