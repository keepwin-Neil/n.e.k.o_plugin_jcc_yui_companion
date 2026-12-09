"""The data contract for the tactics panel's opponent, item and augment section.

The panel only renders what a provider returns. The default provider returns
clearly marked sample data so the layout can be reviewed before the shared
knowledge base (opponent tracking, item fit and strength scores) is ready.

A real provider implements ``MatchupProvider.matchup`` and is installed with
``TacticsPanel.matchup_provider = provider``. Whatever it returns is passed
through ``clean_matchup`` first, so the panel never receives unbounded text,
out-of-range scores or unknown fields.

Contract (every list is optional; scores are integers from 0 to 100)::

    {
      "status": "ok" | "placeholder" | "needs_board" | "unavailable",
      "source": "资料来源说明", "version": "版本号", "updated_at": "更新时间",
      "message": "给玩家看的一句说明",
      "opponents": [{
        "player": "对手称呼", "lineup": "对方阵容", "carry": "对方主C",
        "threat": 0-100, "counters": ["克制手段"], "positioning": "站位建议",
      }],
      "items": [{
        "item": "装备名", "target": "给谁", "fit": 0-100, "strength": 0-100,
        "state": "worn" | "ready" | "craft" | "suggested", "reason": "理由",
      }],
      "crafts": [{"components": ["散件", "散件"], "item": "成装", "target": "给谁", "score": 0-100, "reason": "理由"}],
      "augments": [{"name": "海克斯名", "tier": "银色/金色/彩色", "strength": 0-100, "synergy": 0-100, "reason": "理由"}],
      "streak": {"kind": "win" | "loss", "count": 连胜或连败场数, "source": "识图/玩家口述"},
      "carousel": [{"hero": "选秀弈子", "item": "身上装备", "score": 0-100, "reason": "理由"}],
      "needs": [{"kind": "unit" | "item" | "trait" | "level" | "gold", "label": "当前需求", "priority": 0-100, "detail": "说明"}],
      "units": [{"hero": "弈子", "star": 1-4, "stats": {"属性名": 数值或文字}, "note": "说明"}],
    }
"""

from __future__ import annotations

from typing import Protocol

MATCHUP_STATUSES = ("ok", "placeholder", "needs_board", "unavailable")
ITEM_STATES = ("worn", "ready", "craft", "suggested")
LIST_LIMIT = 8
TEXT_LIMIT = 120
NAME_LIMIT = 36


class MatchupProvider(Protocol):
    async def matchup(self, facts: dict, *, lineup: dict | None) -> dict:
        """Return opponent and build advice for the confirmed match facts and the player's target lineup."""


def _text(value, limit: int = TEXT_LIMIT) -> str:
    return " ".join(value.split())[:limit] if isinstance(value, str) else ""


def _score(value) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return max(0, min(100, round(value)))


def _names(value, limit: int = 4) -> list[str]:
    if not isinstance(value, (list, tuple)):
        return []
    return [name for item in value if (name := _text(item, NAME_LIMIT))][:limit]


def _rows(value, build) -> list[dict]:
    if not isinstance(value, (list, tuple)):
        return []
    rows = []
    for raw in value:
        if isinstance(raw, dict) and (row := build(raw)):
            rows.append(row)
        if len(rows) == LIST_LIMIT:
            break
    return rows


def _without_empty(row: dict) -> dict:
    return {key: value for key, value in row.items() if value not in (None, "", [])}


def _opponent(raw: dict) -> dict | None:
    row = _without_empty({
        "player": _text(raw.get("player"), NAME_LIMIT),
        "lineup": _text(raw.get("lineup"), NAME_LIMIT),
        "carry": _text(raw.get("carry"), NAME_LIMIT),
        "threat": _score(raw.get("threat")),
        "counters": _names(raw.get("counters")),
        "positioning": _text(raw.get("positioning")),
    })
    return row if row.get("player") or row.get("lineup") else None


def _item(raw: dict) -> dict | None:
    if not (item := _text(raw.get("item"), NAME_LIMIT)):
        return None
    state = raw.get("state")
    return _without_empty({
        "item": item,
        "target": _text(raw.get("target"), NAME_LIMIT),
        "fit": _score(raw.get("fit")),
        "strength": _score(raw.get("strength")),
        "state": state if state in ITEM_STATES else "suggested",
        "reason": _text(raw.get("reason")),
    })


def _craft(raw: dict) -> dict | None:
    components = _names(raw.get("components"), 2)
    if not (item := _text(raw.get("item"), NAME_LIMIT)) or len(components) != 2:
        return None
    return _without_empty({
        "components": components,
        "item": item,
        "target": _text(raw.get("target"), NAME_LIMIT),
        "score": _score(raw.get("score")),
        "reason": _text(raw.get("reason")),
    })


def _augment(raw: dict) -> dict | None:
    if not (name := _text(raw.get("name"), NAME_LIMIT)):
        return None
    return _without_empty({
        "name": name,
        "tier": _text(raw.get("tier"), 8),
        "strength": _score(raw.get("strength")),
        "synergy": _score(raw.get("synergy")),
        "reason": _text(raw.get("reason")),
    })


NEED_KINDS = ("unit", "item", "trait", "level", "gold")
STAT_LIMIT = 8


def _streak(raw) -> dict | None:
    if not isinstance(raw, dict) or raw.get("kind") not in ("win", "loss"):
        return None
    count = raw.get("count")
    if isinstance(count, bool) or not isinstance(count, int) or not 0 < count <= 30:
        return None
    return _without_empty({"kind": raw["kind"], "count": count, "source": _text(raw.get("source"), 24)})


def _carousel(raw: dict) -> dict | None:
    if not (hero := _text(raw.get("hero"), NAME_LIMIT)):
        return None
    return _without_empty({
        "hero": hero,
        "item": _text(raw.get("item"), NAME_LIMIT),
        "score": _score(raw.get("score")),
        "reason": _text(raw.get("reason")),
    })


def _need(raw: dict) -> dict | None:
    if not (label := _text(raw.get("label"), NAME_LIMIT)):
        return None
    kind = raw.get("kind")
    return _without_empty({
        "kind": kind if kind in NEED_KINDS else "unit",
        "label": label,
        "priority": _score(raw.get("priority")),
        "detail": _text(raw.get("detail")),
    })


def _unit(raw: dict) -> dict | None:
    if not (hero := _text(raw.get("hero"), NAME_LIMIT)):
        return None
    star = raw.get("star")
    stats = {}
    if isinstance(raw.get("stats"), dict):
        for name, value in raw["stats"].items():
            if (label := _text(name, 12)) and not isinstance(value, bool) and isinstance(value, (int, float, str)):
                stats[label] = round(value, 2) if isinstance(value, float) else value if isinstance(value, int) else _text(value, 24)
            if len(stats) == STAT_LIMIT:
                break
    return _without_empty({
        "hero": hero,
        "star": star if isinstance(star, int) and not isinstance(star, bool) and 1 <= star <= 4 else None,
        "stats": stats or None,
        "note": _text(raw.get("note")),
    })


def clean_matchup(raw) -> dict:
    """Keep only the documented fields, within their limits."""
    if not isinstance(raw, dict):
        return {"status": "unavailable"}
    status = raw.get("status")
    result = _without_empty({
        "status": status if status in MATCHUP_STATUSES else "unavailable",
        "source": _text(raw.get("source"), 60),
        "version": _text(raw.get("version"), 24),
        "updated_at": _text(raw.get("updated_at"), 24),
        "message": _text(raw.get("message")),
        "opponents": _rows(raw.get("opponents"), _opponent),
        "items": _rows(raw.get("items"), _item),
        "crafts": _rows(raw.get("crafts"), _craft),
        "augments": _rows(raw.get("augments"), _augment),
        "streak": _streak(raw.get("streak")),
        "carousel": _rows(raw.get("carousel"), _carousel),
        "needs": _rows(raw.get("needs"), _need),
        "units": _rows(raw.get("units"), _unit),
    })
    result["placeholder"] = result["status"] == "placeholder"
    return result


SAMPLE_MATCHUP = {
    "status": "placeholder",
    "source": "示例数据，资料库接入后替换",
    "message": "这里先用示例展示版面，数字不代表真实强度。",
    "opponents": [
        {"player": "对手 A", "lineup": "示例阵容", "carry": "示例主C", "threat": 70,
         "counters": ["示例克制装备"], "positioning": "示例：主C放角落，避开刺客切入。"},
    ],
    "items": [
        {"item": "示例装备", "target": "示例主C", "fit": 80, "strength": 65, "state": "craft",
         "reason": "示例：散件齐了，能马上合给主C。"},
    ],
    "crafts": [
        {"components": ["示例散件", "示例散件"], "item": "示例装备", "target": "示例主坦", "score": 60,
         "reason": "示例：先合出来稳血。"},
    ],
    "augments": [
        {"name": "示例海克斯", "tier": "金色", "strength": 55, "synergy": 75, "reason": "示例：契合目标阵容。"},
    ],
    "streak": {"kind": "win", "count": 3, "source": "示例"},
    "carousel": [
        {"hero": "示例弈子", "item": "示例散件", "score": 72, "reason": "示例：散件能补主C第二件。"},
    ],
    "needs": [
        {"kind": "unit", "label": "示例：补一个前排", "priority": 85, "detail": "示例：当前前排只有一只。"},
        {"kind": "level", "label": "示例：4-1 升 7", "priority": 60},
    ],
    "units": [
        {"hero": "示例主C", "star": 2, "stats": {"攻击力": 60, "攻速": 0.75, "法力": "0/60"}, "note": "示例数值"},
    ],
}


class PlaceholderMatchup:
    async def matchup(self, facts: dict, *, lineup: dict | None) -> dict:
        return SAMPLE_MATCHUP
