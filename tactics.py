"""Provide a read-only view of match facts and on-demand lineup references."""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING

from .equipment import clean_request
from .personas import PERSONAS
from .reactions import OUTCOME_LABELS, REACTION_GUIDE

if TYPE_CHECKING:
    from .companion import CompanionSession
    from .reference_queries import ReferenceQueries

LINEUP_MODES = ("fit", "browse")
LINEUP_FACTS = ("board", "bench", "units", "pairs", "items", "components", "targets")
EQUIPMENT_INPUTS = ("board", "bench", "units", "items", "components", "targets", "augment_picks")


def lineup_facts(facts: dict) -> dict:
    return {key: facts[key] for key in LINEUP_FACTS if facts.get(key)}


class TacticsPanel:
    def __init__(self, session: CompanionSession, references: ReferenceQueries):
        self.session = session
        self.references = references
        self.lineups: dict | None = None
        self.equipment: dict | None = None
        self._fit_basis: tuple[int, dict] | None = None
        self._equipment_basis: tuple[int, dict] | None = None
        self._query_number = 0
        self._equip_query_number = 0

    def state(self) -> dict:
        session = self.session
        with session.lock:
            facts, _ = session.match.view(time.monotonic())
            lineup = self.lineups
            checking_match = session.match_needs_confirmation
            board = lineup_facts(facts)
            if lineup and lineup["mode"] == "fit" and (
                checking_match or (self._fit_basis and self._fit_basis != (session.match_revision, board))
            ):
                lineup = None
            equipment = self.equipment
            equipment_facts = {key: facts[key] for key in EQUIPMENT_INPUTS if key in facts}
            if checking_match or (self._equipment_basis and self._equipment_basis != (session.match_revision, equipment_facts)):
                equipment = None
            recent_rounds = session.match.review.entries()
            latest = recent_rounds[-1] if recent_rounds and not checking_match else {}
            return {
                "role": session.role,
                "facts": {
                    key: facts[key] for key in ("round", "health", "gold", "level")
                    if key in facts and not checking_match
                },
                "match_needs_confirmation": checking_match,
                "has_lineup_facts": not checking_match and bool(board),
                "advice_round": latest.get("round"),
                "advice": latest.get("advice", [])[-3:],
                "lineups": lineup,
                "equipment": equipment,
                "reaction": session.reaction.view() if session.reaction and not checking_match else None,
            }

    async def load_lineups(self, mode: str) -> dict:
        session = self.session
        with session.lock:
            self._query_number += 1
            query_number = self._query_number
            revision = session.match_revision
            facts, _ = session.match.view(time.monotonic())
            board = lineup_facts(facts)
            if mode == "fit" and (session.match_needs_confirmation or not board):
                self.lineups = {"mode": mode, "status": "needs_board", "entries": []}
                self._fit_basis = None
                return {"status": "needs_board"}
        try:
            async with asyncio.timeout(10):
                result = await self.references.catalogue.lookup("lineup", [], board=board if mode == "fit" else None)
        except TimeoutError:
            result = {"status": "unavailable"}
        entries = result.get("options", []) if mode == "fit" else [
            entry for match in result.get("matches", ()) for entry in match.get("entries", ())
        ]
        status = "ok" if entries else "unavailable" if result.get("status") == "unavailable" else "not_found"
        lineups = {
            "mode": mode,
            "status": status,
            "entries": entries,
            "season": result.get("season"),
            "version": result.get("version"),
            "stale": result.get("stale", False),
        }
        with session.lock:
            if self._query_number != query_number:
                return {"status": "superseded"}
            if mode == "fit":
                current_facts, _ = session.match.view(time.monotonic())
                if revision != session.match_revision or board != lineup_facts(current_facts):
                    self.lineups = {"mode": mode, "status": "updated", "entries": []}
                    self._fit_basis = None
                    return {"status": "updated"}
            self._fit_basis = (revision, board) if mode == "fit" else None
            self.lineups = lineups
        return {"status": status}

    async def load_equipment(self, request: dict) -> dict:
        session = self.session
        request = clean_request(request)
        with session.lock:
            if session.match_needs_confirmation:
                return {"status": "match_confirmation"}
            self._equip_query_number += 1
            query_number = self._equip_query_number
            revision = session.match_revision
            facts, _ = session.match.view(time.monotonic())
            inputs = {key: facts[key] for key in EQUIPMENT_INPUTS if key in facts}
        result, rules = await self.references.equipment_reference(inputs, request)
        equipment = {
            **{key: result[key] for key in ("status", "version", "stale", "actions", "comparisons", "builds") if key in result},
            "advice": rules.get("next"),
            "reason": rules.get("reason"),
            "question": rules.get("question"),
        }
        with session.lock:
            if self._equip_query_number != query_number:
                return {"status": "superseded"}
            latest, _ = session.match.view(time.monotonic())
            if revision != session.match_revision or inputs != {key: latest[key] for key in EQUIPMENT_INPUTS if key in latest}:
                self.equipment = {"status": "updated"}
                self._equipment_basis = None
                return {"status": "updated"}
            self.equipment = equipment
            self._equipment_basis = revision, inputs
        return {"status": equipment.get("status", "ok")}

    def ask_for_reaction(self) -> bool:
        session = self.session
        with session.lock:
            reaction = session.reaction
            if reaction is None or session.match_needs_confirmation:
                return False
            host = session.host
            outcome = OUTCOME_LABELS[reaction.outcome]
            message = f"玩家说{outcome}。{REACTION_GUIDE}"
            guide = session.reply_guide(live=True, persona=PERSONAS[reaction.persona])
            try:
                result = host.push_message(
                    source=host.plugin_id,
                    target_lanlan=session.role,
                    visibility=[],
                    ai_behavior="respond",
                    parts=[{"type": "text", "text": guide + message}],
                    coalesce_key="jcc-tactics-reaction",
                )
            except Exception as error:
                host.logger.warning(f"金铲铲胜负回应未提交（{type(error).__name__}）")
                return False
            return result.get("submitted") is True
