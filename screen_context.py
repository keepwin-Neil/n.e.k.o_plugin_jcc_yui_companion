"""Validate screenshot perspective and decide which facts can enter match memory."""

from __future__ import annotations

from typing import TYPE_CHECKING, TypeGuard

from .catalogue import clean
from .catalogue_entries import NameKey, canonical_name, normalize
from .synergies import MEMBER_LIMITS, MEMBER_SCHEMA, clean_members

if TYPE_CHECKING:
    from .companion import ScreenObservation

SCREEN_OBSERVATION_SECONDS = 55
SCREEN_VIEWS = ("own_board", "own_combat", "opponent_board", "own_augment_panel", "unknown")
SCREEN_CONTEXT_SCHEMA = {
    "type": "object",
    "properties": {
        "view": {
            "type": "string",
            "enum": list(SCREEN_VIEWS),
            "description": (
                "own_board 为自己的备战棋盘，own_combat 为有玩家参战的这场战斗，包括客场。"
                "在侦察其他玩家时填 opponent_board。自己的强化三选一填 own_augment_panel。归属看不清填 unknown。"
            ),
        },
        "evidence": {
            "type": "string", "maxLength": 120,
            "description": "填写能核对的归属线索，例如玩家明确说正在看谁，或可辨认的棋盘归属标识。棋盘或战斗视角必填。",
        },
        "own_units": {
            "type": "array", "items": MEMBER_SCHEMA, "maxItems": MEMBER_LIMITS["board"],
            "description": "own_combat 时，填写这张图中确定属于玩家的战斗棋子。同图追问可以补报新确认的棋子。",
        },
        "opponent_units": {
            "type": "array", "items": MEMBER_SCHEMA, "maxItems": MEMBER_LIMITS["board"],
            "description": "own_combat 或 opponent_board 时，填写这张图中确定属于对手的棋子。同图追问可以补报新确认的棋子。",
        },
    },
    "required": ["view"],
    "additionalProperties": False,
}
SCREEN_FACT_FIELDS = {
    "own_board": {
        "round", "health", "gold", "level", "open_slots", "board", "board_complete", "bench", "shop",
        "units", "pairs", "components", "items", "carry_items", "targets", "chase",
    },
    "own_combat": {"round", "health", "gold", "level"},
    "own_augment_panel": {"round", "augment_options", "augment_offer_rarity", "opening_encounter"},
}


def clean_screen_context(value: object) -> dict:
    if not isinstance(value, dict):
        return {"view": "unknown"}
    view = value.get("view")
    if view not in SCREEN_VIEWS:
        return {"view": "unknown"}
    evidence = value.get("evidence")
    if view in ("own_board", "own_combat", "opponent_board") and (
        not isinstance(evidence, str) or not normalize(clean(evidence)[:120])
    ):
        return {"view": "unknown"}
    own_units = clean_members(value.get("own_units"), MEMBER_LIMITS["board"])
    opponent_units = clean_members(value.get("opponent_units"), MEMBER_LIMITS["board"])
    if (view == "own_board" and opponent_units) or (view == "opponent_board" and own_units):
        return {"view": "unknown"}
    context = {"view": view}
    if view == "own_combat":
        context["own_units"] = list(own_units)
    if view in ("own_combat", "opponent_board"):
        context["opponent_units"] = list(opponent_units)
    return context


def extend_screen_context(previous: dict, incoming: dict, *, name_key: NameKey) -> dict:
    """Add observations from the same perspective without changing the match snapshot."""
    if incoming["view"] != previous["view"]:
        return previous
    combined = previous.copy()
    for side in ("own_units", "opponent_units"):
        if not incoming.get(side):
            continue
        members = list(previous[side])
        unmatched = list(range(len(members)))
        for unit in sorted(incoming[side], key=len, reverse=True):
            name = name_key(unit["name"])
            form = normalize(unit.get("form", ""))
            stars = unit.get("stars")
            compatible = [
                index for index in unmatched
                if name_key(members[index]["name"]) == name
                and (not form or "form" not in members[index] or normalize(members[index]["form"]) == form)
                and (stars is None or "stars" not in members[index] or members[index]["stars"] == stars)
            ]
            if compatible:
                index = max(compatible, key=lambda match: sum(
                    members[match].get(key) == unit[key] for key in unit if key != "name"
                ))
                members[index] = {**unit, **members[index]}
                unmatched.remove(index)
            elif len(members) < MEMBER_LIMITS["board"]:
                members.append(unit)
        combined[side] = members
    return combined


def _matches_visible_board(board: list[dict], visible: tuple[dict, ...], name_key: NameKey) -> bool:
    remaining = list(board)
    # Match the units with more visible details before name-only matches.
    for seen in sorted(visible, key=len, reverse=True):
        name = name_key(seen["name"])
        for index, remembered in enumerate(remaining):
            if name_key(remembered["name"]) == name and all(
                remembered.get(key) == value for key, value in seen.items() if key != "name"
            ):
                remaining.pop(index)
                break
        else:
            return False
    return True


def is_current_observation(
    observation: ScreenObservation | None, observation_id: str, now: float,
) -> TypeGuard[ScreenObservation]:
    return (
        observation is not None and observation.token == observation_id
        and now - observation.observed_at <= SCREEN_OBSERVATION_SECONDS
    )


def clarification_rules(screen: dict, focus: str, *, requested: bool) -> dict | None:
    view = screen["view"]
    sides_unclear = view == "own_combat" and focus == "position" and not (
        screen["own_units"] or screen["opponent_units"]
    )
    if view != "unknown" and not sides_unclear:
        return None
    if not requested:
        return {"priority": "screen_unidentified", "next": "这张图只回应能确认的画面变化。"}
    question = (
        "画面里哪几只弈子是你这边的？" if sides_unclear
        else "你现在看的是自己的棋盘，还是其他玩家的棋盘？"
    )
    return {"priority": "clarify", "question": question}


def screen_facts(screen: dict, snapshot: dict, remembered: dict, *, name_key: NameKey = canonical_name) -> tuple[dict, bool]:
    """Filter the new facts and annotate the screen when the last full board still applies."""
    view = screen["view"]
    allowed = SCREEN_FACT_FIELDS.get(view, ())
    snapshot = {key: value for key, value in snapshot.items() if key in allowed}
    if "chase" in snapshot:
        chase = {key: value for key, value in snapshot.pop("chase").items() if key in ("champion", "own", "opponents")}
        if "champion" in chase:
            snapshot["chase"] = chase
    if view != "own_board" or "board" not in snapshot:
        return snapshot, False
    screen["visible_board"] = list(snapshot["board"])
    if snapshot["board_complete"]:
        return snapshot, False
    preserve_board = (
        bool(remembered.get("board_complete"))
        and "board" in remembered
        and snapshot.get("round", remembered.get("round")) == remembered.get("round")
        and all(snapshot[key] == remembered[key] for key in ("level", "open_slots")
                if key in snapshot and key in remembered)
        and _matches_visible_board(remembered["board"], snapshot["board"], name_key)
    )
    if preserve_board:
        screen["board_basis"] = "last_confirmed"
    return snapshot, preserve_board
