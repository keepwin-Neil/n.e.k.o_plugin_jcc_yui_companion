"""Provide a read-only view of match facts and on-demand lineup references."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

from .advisor import clean_request as clean_advisor_request
from .equipment import clean_request
from .personas import PERSONAS
from .reactions import OUTCOME_LABELS, REACTION_GUIDE

if TYPE_CHECKING:
    from .companion import CompanionSession
    from .reference_queries import ReferenceQueries

LINEUP_MODES = ("fit", "browse")
LINEUP_FACTS = ("board", "bench", "units", "pairs", "items", "components", "targets", "carry_items")
EQUIPMENT_INPUTS = ("board", "bench", "units", "items", "components", "targets", "carry_items", "augment_picks")
EQUIPMENT_RESULT_FIELDS = ("status", "version", "stale", "actions", "comparisons", "builds", "unmatched_items")
SEARCH_CATEGORIES = ("auto", "hero", "trait", "equipment", "augment")
SEARCH_RESULT_FIELDS = ("status", "message", "season", "version", "version_checked_at", "source_url", "stale")
SEARCH_ENTRY_LIMIT = 6
# Results of these topics depend on the current match; library entries do not.
MATCH_TOPICS = ("craft", "loadout", "strength", "augments", "matchup", "emblems", "needs", "carousel")
ANALYSIS_DROPPED_FIELDS = ("answer_guide", "table_revisions")
REFRESH_RESOURCES = ("herourl", "raceurl", "joburl", "traiturl", "equipurl", "hexurl")


def lineup_facts(facts: dict) -> dict:
    return {key: facts[key] for key in LINEUP_FACTS if facts.get(key)}


def equipment_facts(facts: dict) -> dict:
    return {key: facts[key] for key in EQUIPMENT_INPUTS if key in facts}


@dataclass(frozen=True)
class EquipmentView:
    result: dict
    request: dict
    generation: int
    inputs: dict
    table_revision: int | None


class TacticsPanel:
    def __init__(self, session: CompanionSession, references: ReferenceQueries):
        self.session = session
        self.references = references
        self.lineups: dict | None = None
        self._fit_basis: tuple[int, dict] | None = None
        self._equipment: EquipmentView | None = None
        self._query_number = 0
        self._equip_query_number = 0
        self._equipment_loading = False
        self._reaction_delivery: dict | None = None
        self.search: dict | None = None
        self._search_number = 0
        self.catalogue_refresh: dict | None = None
        self._analysis: dict[str, tuple[int, dict]] = {}
        self._analysis_numbers: dict[str, int] = {}

    def _equipment_for_match(self, facts: dict) -> EquipmentView | None:
        view = self._equipment
        if view is None:
            return None
        if view.generation != self.session.match_generation:
            self._equipment = None
            return None
        if self.session.match_needs_confirmation or view.inputs != equipment_facts(facts):
            return None
        return view

    def _equipment_state(self, facts: dict) -> dict | None:
        view = self._equipment_for_match(facts)
        if view is None:
            return None
        if view.table_revision is None:
            return view.result
        table = self.references.catalogue.resource_status("equipurl")
        if table.get("revision") != view.table_revision:
            status = "catalogue_unavailable" if table["status"] == "unavailable" else "catalogue_refreshing"
            return {"status": status}
        if table["status"] != "current":
            return {**view.result, "stale": True}
        return view.result

    def state(self) -> dict:
        session = self.session
        with session.lock:
            facts, _ = session.match.view(time.monotonic())
            lineup = self.lineups
            checking_match = session.match_needs_confirmation
            board = lineup_facts(facts)
            generation = session.match_generation
            if lineup and lineup["mode"] == "fit" and (
                checking_match or (self._fit_basis and self._fit_basis != (generation, board))
            ):
                lineup = None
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
                "equipment": self._equipment_state(facts),
                "search": self.search,
                "analysis": {
                    topic: result for topic, (result_generation, result) in self._analysis.items()
                    if topic not in MATCH_TOPICS or (result_generation == generation and not checking_match)
                },
                "catalogue": self.references.catalogue.season_status(),
                "catalogue_refresh": self.catalogue_refresh,
                "reaction": session.reaction.view() if session.reaction and not checking_match else None,
                "reaction_delivery": (
                    dict(self._reaction_delivery)
                    if session.reaction
                    and not checking_match
                    and self._reaction_delivery
                    and all(
                        self._reaction_delivery.get(key) == value
                        for key, value in session.reaction.view().items()
                    )
                    else None
                ),
            }

    async def load_lineups(self, mode: str) -> dict:
        session = self.session
        with session.lock:
            self._query_number += 1
            query_number = self._query_number
            generation = session.match_generation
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
                if generation != session.match_generation or board != lineup_facts(current_facts):
                    self.lineups = {"mode": mode, "status": "updated", "entries": []}
                    self._fit_basis = None
                    return {"status": "updated"}
            self._fit_basis = (generation, board) if mode == "fit" else None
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
            self._equipment_loading = True
            generation = session.match_generation
            facts, _ = session.match.view(time.monotonic())
            inputs = equipment_facts(facts)
        try:
            result, rules = await self.references.equipment_reference(inputs, request, include_revisions=True)
        finally:
            with session.lock:
                if self._equip_query_number == query_number:
                    self._equipment_loading = False
        equipment = {
            **{key: result[key] for key in EQUIPMENT_RESULT_FIELDS if key in result},
            "advice": rules.get("next"),
            "reason": rules.get("reason"),
            "question": rules.get("question"),
        }
        with session.lock:
            if self._equip_query_number != query_number:
                return {"status": "superseded"}
            if generation != session.match_generation:
                self._equipment = None
                return {"status": "updated"}
            latest, _ = session.match.view(time.monotonic())
            latest_inputs = equipment_facts(latest)
            if inputs != latest_inputs:
                self._equipment = EquipmentView({"status": "updated"}, request, generation, latest_inputs, None)
                return {"status": "updated"}
            revision = result.get("table_revisions", {}).get("equipurl")
            self._equipment = EquipmentView(equipment, request, generation, inputs, revision)
        return {"status": equipment.get("status", "ok")}

    async def search_catalogue(self, query: str, category: str = "auto") -> dict:
        """Search the official catalogue through the same lookup the chat tool uses."""
        query = query.strip()[:60] if isinstance(query, str) else ""
        if category not in SEARCH_CATEGORIES:
            category = "auto"
        with self.session.lock:
            self._search_number += 1
            search_number = self._search_number
        if not query:
            result = {"status": "query_required"}
        else:
            result = await self.references.knowledge(category=category, names=[query])
        entries = [
            entry for match in result.get("matches", ()) for entry in match.get("entries", ())
        ][:SEARCH_ENTRY_LIMIT]
        search = {
            "query": query,
            "category": category,
            **{key: result[key] for key in SEARCH_RESULT_FIELDS if key in result},
            "entries": entries,
        }
        if result.get("unavailable_categories"):
            search["unavailable_categories"] = result["unavailable_categories"]
        with self.session.lock:
            if self._search_number != search_number:
                return {"status": "superseded"}
            self.search = search
        return {"status": search.get("status", "ok"), "count": len(entries)}

    async def analyze(self, raw_request: dict) -> dict:
        """Run one advisor topic with the confirmed match facts and keep the latest result per topic."""
        request = clean_advisor_request(raw_request)
        topic = request["topic"]
        if not topic:
            return {"status": "invalid_topic"}
        session = self.session
        with session.lock:
            if topic in MATCH_TOPICS and session.match_needs_confirmation:
                return {"status": "match_confirmation"}
            number = self._analysis_numbers.get(topic, 0) + 1
            self._analysis_numbers[topic] = number
            generation = session.match_generation
            facts, _ = session.match.view(time.monotonic())
        result = await self.references.advice(facts if topic in MATCH_TOPICS else {}, request)
        result = {key: value for key, value in result.items() if key not in ANALYSIS_DROPPED_FIELDS}
        result["request"] = {key: value for key, value in request.items() if key != "topic"}
        with session.lock:
            if self._analysis_numbers.get(topic) != number:
                return {"status": "superseded"}
            if topic in MATCH_TOPICS and generation != session.match_generation:
                self._analysis.pop(topic, None)
                return {"status": "updated"}
            self._analysis[topic] = (generation, result)
        return {"status": result.get("status", "ok"), "topic": topic}

    async def refresh_catalogue(self) -> dict:
        """Re-download the season index and the main tables, keeping the old copy if the site is down."""
        catalogue = self.references.catalogue
        if not catalogue.expire_all():
            return {"status": "too_soon"}
        self.catalogue_refresh = {"status": "refreshing"}
        try:
            async with asyncio.timeout(12):
                season, tables, result = await catalogue.tables(REFRESH_RESOURCES)
        except TimeoutError:
            season, tables, result = None, {}, {"status": "unavailable"}
        if season is None:
            refresh = {"status": "unavailable"}
        else:
            missing = [resource for resource in REFRESH_RESOURCES if resource in season.urls and resource not in tables]
            refresh = {
                "status": "stale" if result.get("stale") or missing else "current",
                "version": season.version,
                "checked_at": result.get("version_checked_at"),
            }
        self.catalogue_refresh = refresh
        await self.refresh_equipment()
        return refresh

    async def refresh_equipment(self):
        session = self.session
        with session.lock:
            if self._equipment is None or self._equipment_loading:
                return
            facts, _ = session.match.view(time.monotonic())
            view = self._equipment_for_match(facts)
            if view is None:
                return
            table = self.references.catalogue.resource_status("equipurl")
            if table["status"] != "current":
                return
            needs_refresh = view.table_revision is not None and view.table_revision != table["revision"]
            if not needs_refresh and view.result.get("status") != "unavailable":
                return
        await self.load_equipment(view.request)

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
                    priority=5,
                    coalesce_key="jcc-tactics-reaction",
                )
            except Exception as error:
                host.logger.warning(f"金铲铲胜负回应未提交（{type(error).__name__}）")
                self._reaction_delivery = {
                    **reaction.view(),
                    "submitted": False,
                }
                return False
            submitted = result.get("submitted") is True
            self._reaction_delivery = {
                **reaction.view(),
                "submitted": submitted,
            }
            return submitted
