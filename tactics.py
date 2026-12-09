"""Provide a read-only view of match facts and on-demand lineup references."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

from .bilibili import BilibiliSearch
from .catalogue_entries import normalize
from .equipment import clean_request
from .matchup import MatchupProvider, PlaceholderMatchup, clean_matchup
from .personas import PERSONAS
from .reactions import OUTCOME_LABELS, REACTION_GUIDE

if TYPE_CHECKING:
    from .companion import CompanionSession
    from .reference_queries import ReferenceQueries

LINEUP_MODES = ("fit", "browse", "search")
LINEUP_QUERY_LIMIT = 30
QUESTION_LIMIT = 80
LINEUP_FACTS = ("board", "bench", "units", "pairs", "items", "components", "targets", "carry_items")
EQUIPMENT_INPUTS = ("board", "bench", "units", "items", "components", "targets", "carry_items", "augment_picks")
EQUIPMENT_RESULT_FIELDS = ("status", "version", "stale", "actions", "comparisons", "builds", "unmatched_items")
SEARCH_CATEGORIES = ("auto", "hero", "trait", "equipment", "augment")
SEARCH_RESULT_FIELDS = ("status", "message", "season", "version", "version_checked_at", "source_url", "stale")
SEARCH_ENTRY_LIMIT = 6
REFRESH_RESOURCES = ("herourl", "raceurl", "joburl", "traiturl", "equipurl", "hexurl")


def lineup_facts(facts: dict) -> dict:
    return {key: facts[key] for key in LINEUP_FACTS if facts.get(key)}


def equipment_facts(facts: dict) -> dict:
    return {key: facts[key] for key in EQUIPMENT_INPUTS if key in facts}


def owned_names(facts: dict) -> set[str]:
    names = set()
    for location in ("board", "bench"):
        for member in facts.get(location, ()):
            if isinstance(member, dict) and isinstance(member.get("name"), str):
                names.add(normalize(member["name"]))
                if isinstance(member.get("form"), str) and member["form"]:
                    names.add(normalize(f"{member['form']} {member['name']}"))
    for name in (*facts.get("units", ()), *facts.get("pairs", ())):
        if isinstance(name, str):
            names.add(normalize(name))
    names.discard("")
    return names


def lineup_progress(lineup: dict, facts: dict) -> dict | None:
    """Compare a guide's roster with the confirmed board by name; forms must match when the guide names one."""
    owned = owned_names(facts)
    if not owned:
        return None
    have, missing = [], []
    for label in lineup.get("units", ()):
        (have if normalize(label) in owned else missing).append(label)
    return {"have": have, "missing": missing}


def lineup_summary(lineup: dict) -> str:
    parts = [f"阵容「{lineup.get('name', '')}」"]
    if units := lineup.get("units"):
        parts.append("成型弈子：" + "、".join(units))
    for carry in lineup.get("carries", ()):
        hero = " ".join(filter(None, (carry.get("form"), carry.get("hero"))))
        parts.append(f"{hero} 出装：{'、'.join(carry.get('items', ())) or '未写明'}")
    for field, label in (("early_game", "前期"), ("leveling", "运营"), ("positioning", "站位"), ("augments", "强化")):
        if lineup.get(field):
            parts.append(f"{label}：{lineup[field]}")
    return "；".join(parts)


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
        self.target: tuple[int, dict] | None = None
        self._lineup_question: dict | None = None
        self.videos: dict | None = None
        self._video_number = 0
        self.video_search = BilibiliSearch()
        self.matchup_provider: MatchupProvider = PlaceholderMatchup()
        self.matchup: tuple[int, dict] | None = None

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
            target = self._current_target(facts, generation, checking_match)
            matchup = self.matchup[1] if self.matchup and self.matchup[0] == generation else None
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
                "target_lineup": target and {
                    "lineup": target,
                    "progress": None if checking_match else lineup_progress(target, facts),
                },
                "lineup_question": self._lineup_question,
                "videos": self.videos,
                "matchup": None if checking_match else matchup,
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

    async def load_lineups(self, mode: str, query: str = "") -> dict:
        session = self.session
        query = " ".join(query.split())[:LINEUP_QUERY_LIMIT] if isinstance(query, str) else ""
        if mode == "search" and not query:
            return {"status": "query_required"}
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
                result = await self.references.catalogue.lookup(
                    "lineup", [query] if mode == "search" else [], board=board if mode == "fit" else None,
                )
        except TimeoutError:
            result = {"status": "unavailable"}
        entries = result.get("options", []) if mode == "fit" else [
            entry for match in result.get("matches", ()) for entry in match.get("entries", ())
        ]
        status = "ok" if entries else "unavailable" if result.get("status") == "unavailable" else "not_found"
        lineups = {
            "mode": mode,
            "query": query,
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

    def _current_target(self, facts: dict, generation: int, checking_match: bool) -> dict | None:
        """Keep the target through a resumed match and drop it once a new match starts.

        Call with the session lock held. A new game window bumps the match generation
        before the player says whether it is the same match. Starting a new match also
        clears the recorded facts, so facts that survive the confirmation mean the
        player resumed and the target still applies.
        """
        if self.target is None:
            return None
        if self.target[0] == generation:
            return self.target[1]
        if checking_match:
            return None
        if facts:
            self.target = (generation, self.target[1])
            return self.target[1]
        self.target = None
        return None

    def pick_lineup(self, lineup_id: str) -> dict:
        """Make one of the shown guides the target lineup for this match."""
        session = self.session
        with session.lock:
            entries = (self.lineups or {}).get("entries", ())
            if self.target and self.target[1].get("lineup_id") == lineup_id:
                entry = self.target[1]
            else:
                entry = next((entry for entry in entries if entry.get("lineup_id") == lineup_id), None)
            if entry is None:
                return {"status": "not_found"}
            self.target = (session.match_generation, entry)
            self.matchup = None
        return {"status": "ok", "name": entry.get("name")}

    def clear_target(self) -> dict:
        with self.session.lock:
            self.target = None
            self.matchup = None
        return {"status": "ok"}

    def ask_about_lineup(self, lineup_id: str = "", question: str = "") -> dict:
        """Hand the chosen guide to the companion so the player can keep talking about it."""
        session = self.session
        question = " ".join(question.split())[:QUESTION_LIMIT] if isinstance(question, str) else ""
        with session.lock:
            facts, _ = session.match.view(time.monotonic())
            candidates = [*(self.lineups or {}).get("entries", ())]
            target = self._current_target(facts, session.match_generation, session.match_needs_confirmation)
            if target:
                candidates.insert(0, target)
            lineup = next(
                (entry for entry in candidates if not lineup_id or entry.get("lineup_id") == lineup_id), None,
            )
            if lineup is None:
                return {"status": "not_found"}
            progress = None if session.match_needs_confirmation else lineup_progress(lineup, facts)
            host = session.host
            message = f"玩家在战术面板问到{lineup_summary(lineup)}。"
            if progress:
                message += (
                    f"按已确认的棋盘，已有：{'、'.join(progress['have']) or '无'}；"
                    f"还缺：{'、'.join(progress['missing']) or '无'}。"
                )
            message += (
                f"玩家想问：{question}" if question
                else "请结合本局已确认的信息，简短说说这套怎么玩、还缺什么、什么时候该转。"
            )
            message += "只依据上面的攻略内容和已确认的对局信息，不确定就问玩家。"
            guide = session.reply_guide(live=True, persona=PERSONAS[session.persona_id])
            try:
                result = host.push_message(
                    source=host.plugin_id,
                    target_lanlan=session.role,
                    visibility=[],
                    ai_behavior="respond",
                    parts=[{"type": "text", "text": guide + message}],
                    priority=5,
                    coalesce_key="jcc-tactics-lineup-question",
                )
                submitted = result.get("submitted") is True
            except Exception as error:
                host.logger.warning(f"金铲铲阵容提问未提交（{type(error).__name__}）")
                submitted = False
            self._lineup_question = {
                "lineup_id": lineup.get("lineup_id"),
                "name": lineup.get("name"),
                "question": question,
                "submitted": submitted,
            }
        return {"status": "ok" if submitted else "not_submitted"}

    async def search_videos(self, query: str) -> dict:
        with self.session.lock:
            self._video_number += 1
            number = self._video_number
        result = await self.video_search.search(query)
        with self.session.lock:
            if number != self._video_number:
                return {"status": "superseded"}
            self.videos = result
        return {"status": result["status"], "count": len(result.get("videos", ()))}

    async def load_matchup(self) -> dict:
        """Ask the matchup provider for opponent, item and augment advice."""
        session = self.session
        with session.lock:
            if session.match_needs_confirmation:
                return {"status": "match_confirmation"}
            generation = session.match_generation
            facts, _ = session.match.view(time.monotonic())
            target = self._current_target(facts, generation, False)
        try:
            async with asyncio.timeout(10):
                raw = await self.matchup_provider.matchup(dict(facts), lineup=target)
        except Exception as error:  # A provider bug must not break the panel.
            if not isinstance(error, TimeoutError):
                session.host.logger.warning(f"对位建议读取失败（{type(error).__name__}）")
            raw = {"status": "unavailable"}
        matchup = clean_matchup(raw)
        with session.lock:
            if generation != session.match_generation:
                return {"status": "updated"}
            self.matchup = (generation, matchup)
        return {"status": matchup["status"]}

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
