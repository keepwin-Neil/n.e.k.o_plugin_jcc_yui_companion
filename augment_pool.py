"""Answer questions about the ordinary augment offer for a particular round."""

from collections import Counter

from .augments import OPTIONS_SCHEMA
from .knowledge import AUGMENT_RARITY, Record, Season, augment_name_key, match_augments, normalize

TIERS = tuple(AUGMENT_RARITY.values())
PATCH = ("19", "S20", "19.19.1")
OFFER_ROUNDS = ("2-1", "3-2", "4-2")
ROUND_SOURCE = "https://www.dataj.cc/hex"
ENCOUNTER_SOURCE = "https://game.gtimg.cn/images/lol/act/jkzlk/js/19/19.19.1-S20/galaxy.js"

# The versioned Tencent encounter descriptions specify the first, last, or every offer.
ENCOUNTERS = {
    "彩彩彩之旅": (OFFER_ROUNDS, "棱彩"),
    "棱彩之旅": (OFFER_ROUNDS, "棱彩"),
    "金金金之旅": (OFFER_ROUNDS, "金色"),
    "棱彩前奏": (("2-1",), "棱彩"),
    "黄金前奏": (("2-1",), "金色"),
    "棱彩终章": (("4-2",), "棱彩"),
    "黄金终章": (("4-2",), "金色"),
}
NEXT_TIER_MODIFIERS = frozenset(map(augment_name_key, ("强化之能量", "高级贷款", "高级贷款+")))

TOOL_PARAMETERS = {
    "type": "object",
    "properties": {
        "round": {
            "type": "string",
            "description": "要查的回合，例如 4-2。玩家只说「这阶段」时省略，使用对局里最近确认的回合。",
        },
        "augments": {
            **OPTIONS_SCHEMA,
            "description": "点名要查的强化，最多三项。保留 I、II、+、++。问这轮有哪些不出时省略。",
            "items": {
                **OPTIONS_SCHEMA["items"],
                "properties": {
                    **OPTIONS_SCHEMA["items"]["properties"],
                    "rarity": {
                        "type": "string", "enum": list(TIERS),
                        "description": "玩家明确要查的同名强化是哪一档。未知时省略。",
                    },
                    "effect": {
                        "type": "string", "maxLength": 550,
                        "description": "玩家明确给出的同名强化效果，用来区分变体。",
                    },
                },
            },
        },
        "offer_rarity": {
            "type": "string", "enum": list(TIERS),
            "description": "玩家确认或画面清楚显示的本轮面板档位。银色、金色、棱彩。未知时省略。",
        },
        "screen_panel": {
            "type": "object",
            "description": "刚收到带编号的截图，并看清玩家自己的强化三选一时使用。一次记下候选并查询。独立假设时省略。",
            "properties": {
                "observation_id": {"type": "string", "description": "这张截图随附的观察编号。"},
                "round": {"type": "string", "description": "截图显示的实际回合，例如 4-2。"},
                "options": OPTIONS_SCHEMA,
                "rarity": {"type": "string", "enum": list(TIERS), "description": "看清的实际面板档位。"},
                "encounter": {"type": "string", "maxLength": 60, "description": "截图中确认的开场奇遇。"},
            },
            "required": ["observation_id"],
            "additionalProperties": False,
        },
        "encounter": {
            "type": "string", "maxLength": 60,
            "description": "玩家报出或画面看清的开场奇遇名，例如黄金终章。",
        },
        "previous_augment": {
            "type": "string", "maxLength": 60,
            "description": "玩家明确说在所查回合的上一次常规三选一选了哪个强化才填，保留后缀。",
        },
        "other_mode": {
            "type": "string", "maxLength": 36,
            "description": "玩家明确报出的非常规玩法，比如双人作战、返场或特殊限时模式。",
        },
        "use_match": {
            "type": "boolean",
            "description": "默认为 true。独立假设、对照其他局或与当前对局无关时填 false。",
        },
        "list_all": {
            "type": "boolean",
            "description": "玩家要求完整列出已能确认排除的条目时填 true，普通语音询问可省略。",
        },
    },
    "additionalProperties": False,
}
ANSWER_GUIDE = (
    "用当前角色的称呼和语气，先回答所问回合。只在 excluded 或 no_offer 时说面板确定不出。"
    "matches 有 observed_options 时，按里面的信息说玩家已报出或画面已看到。"
    "panel_state=current 可说现在是一个候选，seen_in_round 说这局的指定回合里看到过。"
    "只说已确认的名称和效果。是否再次刷到要看后面的候选。"
    "同一条观察与排除条件有出入时先用实际观察，并说明档位仍需核对。"
    "按档位排除时讲明本轮确定的档位与依据。默认报被排除的档位和少量例子。"
    "excluded_groups 的 catalogue_count 是官网图鉴条目数。列全时仍说明是按档位确认排除的部分。"
    "status 为 conditional 时，按 expected_rarity 和 excluded_if_tier_groups 给出有条件的排除，把改档条件讲明。"
    "previous_augment_round 是所查回合紧邻的上一次三选一。previous_augment 是该轮已确认的选择。"
    "同档位为 unknown，官网图鉴只有效果和档位时无法保证会刷出。"
    "无匹配与资料不足都不能判作不会出。近似名称按候选和玩家确认。变体有不同的结果时保留后缀和区别。"
    "这里查常规三选一面板的直接提供。由其他强化效果额外获得的符文不受这次筛选结论约束。"
    "有 question 时最多追问这一项。已匹配观察可以先说已知的部分。"
    "需要出处时附上对应的 source_url、encounter_source_url 或 catalogue_url。"
)
UNKNOWN_WITHIN_TIER = "官网图鉴没有公布逐回合出现表，同档强化还要看各自的出场条件。"


def previous_offer_round(round_: str) -> str | None:
    if round_ in OFFER_ROUNDS[1:]:
        return OFFER_ROUNDS[OFFER_ROUNDS.index(round_) - 1]
    return None


def exact_panel_records(option: dict, records: list[Record]) -> list[Record]:
    key = augment_name_key(option["name"])
    effect = normalize(option.get("effect", ""))
    return [
        row for row in match_augments(option["name"], records, option.get("rarity"))
        if augment_name_key(row.name) == key and (not effect or normalize(row.facts["effect"]) == effect)
    ]


def panel_tiers(panel: list[dict], records: list[Record]) -> set[str]:
    tiers = set()
    for option in panel:
        if tier := option.get("rarity"):
            tiers.add(tier)
            continue
        found = {row.facts["rarity"] for row in exact_panel_records(option, records)}
        if len(found) == 1 and None not in found:
            tiers.update(found)
    return tiers


def observed_options(queries: tuple[dict, ...], observations: list[dict], records: list[Record]) -> list[list[dict]]:
    queried_names = {augment_name_key(query["name"]) for query in queries}
    by_name = {}
    for option in observations:
        key = augment_name_key(option["name"])
        if key not in queried_names:
            continue
        matching = by_name.setdefault(key, {})
        rarity = option.get("rarity")
        effect = normalize(option.get("effect", ""))
        signature = (rarity, effect)
        if signature not in matching:
            variants = exact_panel_records(option, records)
            possible_rarities = {row.facts["rarity"] for row in variants}
            possible_effects = {normalize(row.facts["effect"]) for row in variants}
            if not rarity and len(possible_rarities) == 1:
                rarity = next(iter(possible_rarities))
            if not effect and len(possible_effects) == 1:
                effect = next(iter(possible_effects))
            matching[signature] = (option, rarity, effect)
    return [
        [
            option for option, rarity, effect in by_name.get(augment_name_key(query["name"]), {}).values()
            if (not query.get("rarity") or query["rarity"] == rarity)
            and (not query.get("effect") or normalize(query["effect"]) == effect)
        ][:3]
        for query in queries
    ]


def reports_from_observations(queries: tuple[dict, ...], observations: list[dict], round_: str) -> dict:
    found = observed_options(queries, observations, [])
    if not any(found):
        return {}
    return {
        "status": "observed" if all(found) else "partial",
        "round": round_,
        "coverage": "observations",
        "message": "暂时读不到官网图鉴。先按这局已记录的候选回答。",
        "matches": [
            {"query": query["name"], "entries": [], "observed_options": seen}
            for query, seen in zip(queries, found)
        ],
    }


def named_results(queries: tuple[dict, ...], records: list[Record], offered_tier: str | None,
                  exclusion: str, observations: list[dict]) -> list[dict]:
    results = []
    for query, seen in zip(queries, observed_options(queries, observations, records)):
        matches = match_augments(query["name"], records, query.get("rarity"))
        if query.get("effect"):
            matches = [row for row in matches if normalize(row.facts["effect"]) == normalize(query["effect"])]
        seen_variants = set()
        for option in seen:
            candidates = {(row.facts["rarity"], normalize(row.facts["effect"]))
                          for row in exact_panel_records(option, records)}
            if len(candidates) == 1:
                seen_variants.update(candidates)
        key = augment_name_key(query["name"])
        entries = []
        for row in matches[:8]:
            tier = row.facts["rarity"]
            excluded = bool(offered_tier and tier and offered_tier != tier and not seen)
            if (tier, normalize(row.facts["effect"])) in seen_variants:
                availability, reason = "observed", "本局这个回合的面板已经提供过这条强化。"
            elif excluded:
                availability, reason = exclusion, f"这项是{tier}。面板为{offered_tier}时不会直接刷出。"
            else:
                availability, reason = "unknown", UNKNOWN_WITHIN_TIER
            entries.append({
                "name": row.name,
                "rarity": tier,
                "effect": row.facts["effect"],
                "availability": availability,
                "reason": reason,
            })
        result = {"query": query["name"], "entries": entries}
        if seen:
            result["observed_options"] = seen
        elif not entries:
            result["message"] = "当前版本图鉴未找到与这个名字和所报条件一致的强化，暂时无法判断。"
        elif len(matches) > len(entries) or all(augment_name_key(row.name) != key for row in matches):
            result["message"] = "请用图鉴全名或效果核对要查的条目。"
        results.append(result)
    return results


def excluded_groups(records: list[Record], offered_tier: str, list_all: bool) -> list[dict]:
    groups = []
    for tier in TIERS:
        if tier == offered_tier:
            continue
        rows = [row for row in records if row.facts["rarity"] == tier]
        group = {"rarity": tier, "catalogue_count": len(rows)}
        if list_all:
            counts = Counter(row.name for row in rows)
            group["names"] = [
                f"{row.name}（{row.facts['effect']}）" if counts[row.name] > 1 else row.name
                for row in rows
            ]
        else:
            group["examples"] = list(dict.fromkeys(row.name for row in rows))[:3]
        groups.append(group)
    return groups


def report(season: Season, records: list[Record], round_: str, *, queries: tuple[dict, ...],
           panel: list[dict], offer_rarity: str | None, encounter: str, previous_augment: str,
           previous_picks: list[str], list_all: bool, observations: list[dict] | None = None) -> dict:
    verified_patch = (season.mode, season.season_id, season.version) == PATCH
    observations = observations or []
    result = {
        "round": round_,
        "coverage": "partial",
        "catalogue_url": records[0].source_url,
        "within_tier_note": UNKNOWN_WITHIN_TIER,
    }
    if verified_patch:
        result["source_url"] = ROUND_SOURCE
        result["scheduled_offer_rounds"] = list(OFFER_ROUNDS)
        if round_ not in OFFER_ROUNDS:
            if panel or offer_rarity or observations:
                return {
                    **result, "status": "conflicting_offer",
                    "matches": named_results(queries, records, None, "excluded", observations),
                    "question": f"{round_} 不是这个版本的常规强化选择回合，你看到的是哪个玩法或哪种面板？",
                }
            return {
                **result, "status": "no_offer", "coverage": "scheduled_offer",
                "message": f"{round_} 没有常规强化三选一。这版通常在 2-1、3-2、4-2 选强化。",
            }

    observed_tiers = set()
    if verified_patch:
        observed_tiers = panel_tiers(panel, records)
        if not observed_tiers and not offer_rarity:
            observed_tiers = panel_tiers(observations, records)
    locked_tier = None
    if verified_patch and (lock := ENCOUNTERS.get(encounter)) and round_ in lock[0]:
        locked_tier = lock[1]
        result["encounter"] = encounter
        result["encounter_source_url"] = ENCOUNTER_SOURCE
    tiers = observed_tiers | ({offer_rarity} if offer_rarity else set())
    if len(tiers) > 1:
        return {
            **result, "status": "conflicting_offer",
            "matches": named_results(queries, records, None, "excluded", observations),
            "question": f"{round_} 的强化条件有出入，能确认下这一轮三选一面板的档位吗？",
        }

    offered_tier = next(iter(tiers), None)
    conditional = False
    if offered_tier:
        result["offer_rarity"] = offered_tier
        result["rarity_basis"] = "已确认的档位" if offer_rarity else "本局该回合已记录的面板"
    elif locked_tier:
        offered_tier = locked_tier
        previous_round = previous_offer_round(round_)
        if previous_round:
            result["previous_augment_round"] = previous_round
        picks = [previous_augment] if previous_augment else previous_picks
        confirmed_pick = picks[0] if previous_round and len(picks) == 1 else ""
        known_previous = confirmed_pick and exact_panel_records({"name": confirmed_pick}, records)
        if known_previous:
            result["previous_augment"] = confirmed_pick
        if not previous_round:
            result["offer_rarity"] = locked_tier
            result["rarity_basis"] = "开场奇遇"
        elif known_previous and augment_name_key(confirmed_pick) not in NEXT_TIER_MODIFIERS:
            result["offer_rarity"] = locked_tier
            result["rarity_basis"] = "开场奇遇与上一轮已选强化"
        else:
            conditional = True
            result["expected_rarity"] = locked_tier
            if known_previous and augment_name_key(confirmed_pick) in NEXT_TIER_MODIFIERS:
                result["message"] = (
                    f"{encounter}给本轮设的是{locked_tier}。"
                    f"{previous_round} 选的{confirmed_pick}会改下一次强化的档位，本轮请以实际面板为准。"
                )
            else:
                result["message"] = f"{encounter}给本轮设的是{locked_tier}。{previous_round} 的选择可能影响本轮档位。"
    observed = False
    if queries:
        result["matches"] = named_results(
            queries, records, offered_tier, "excluded_if_tier" if conditional else "excluded", observations,
        )
        matching_observations = [bool(match.get("observed_options")) for match in result["matches"]]
        observed = any(matching_observations)
        excluded = any(
            entry["availability"] == "excluded" for match in result["matches"] for entry in match["entries"]
        )
        if all(matching_observations):
            result["status"] = "observed"
        else:
            result["status"] = "partial" if observed or excluded else "unknown"
    elif offered_tier:
        result["status"] = "partial"
        group_key = "excluded_if_tier_groups" if conditional else "excluded_groups"
        result[group_key] = excluded_groups(records, offered_tier, list_all)
    else:
        result["status"] = "unknown"
        result["message"] = f"只知道是 {round_}，目前没法确定这轮有哪些强化一定不出。"
    if conditional and result["status"] != "observed":
        result["status"] = "conditional"
        result["question"] = "这轮的面板是银色、金色还是棱彩？"
    elif not offered_tier and not observed:
        result["question"] = "这轮的面板是银色、金色还是棱彩？"
    return result
