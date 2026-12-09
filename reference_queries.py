"""Look up official data for chat queries and coaching decisions."""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING

from .advisor import advise as run_advisor
from .advisor import clean_request as clean_advisor_request
from .advisor import required_tables, tables_for
from .augments import existing_skill_crit, resolve_option
from .catalogue_entries import catalogue_cost, champion_name_and_form, name_key_for
from .equipment import TABLES as EQUIPMENT_TABLES
from .equipment import analyze as analyze_equipment
from .knowledge import CATEGORY_RESOURCES, OfficialKnowledge, clean, normalize, reference_records
from .personas import DEFAULT_PERSONA
from .pool import catalogue_roster, copy_estimate, holdings, reported_pool
from .pool import report as pool_report
from .prompts import ADVISOR_GUIDE
from .synergies import TABLES as SYNERGY_TABLES
from .synergies import analyze as analyze_synergies
from .synergies import member_emblems

if TYPE_CHECKING:
    from .companion import CompanionSession


class ReferenceQueries:
    def __init__(self, session: CompanionSession):
        self.session = session
        self.catalogue = OfficialKnowledge()

    async def warm(self) -> None:
        """Fetch the tables live questions use most, so the first answer does not wait on the site."""
        try:
            async with asyncio.timeout(30):
                await self.catalogue.tables((*EQUIPMENT_TABLES, "traiturl", "hexurl"))
        except Exception as error:
            self.session.host.logger.info(f"金铲铲资料预取未完成（{type(error).__name__}）")

    async def knowledge(self, *, category: str = "auto", names: list[str] | None = None,
                        stars: int | None = None, tier: int | None = None, **_):
        if not isinstance(category, str) or category not in ("auto", "season", *CATEGORY_RESOURCES):
            return {"status": "invalid_category", "message": "请指定要查的金铲铲资料类型。"}
        queries = [
            name.strip()[:60] for name in (names or []) if isinstance(name, str) and normalize(name.strip()[:60])
        ] if isinstance(names, list) else []
        queries = list(dict.fromkeys(queries))[:4]
        if not queries and category in CATEGORY_RESOURCES and category != "lineup":
            return {"status": "query_required", "message": "请说出要查的弈子、羁绊、装备或强化名称。"}
        if type(stars) is not int or not 1 <= stars <= 4:
            stars = None
        if type(tier) is not int or not 1 <= tier <= 99:
            tier = None
        try:
            async with asyncio.timeout(11):
                result = await self.catalogue.lookup(category, queries, stars, tier=tier)
        except TimeoutError:
            return {"status": "unavailable", "message": "这次查询官网超时，请稍后再试。"}
        if self.session.persona_id != DEFAULT_PERSONA and result.get("answer_guide"):
            result = {**result, "answer_guide": self.session.reply_guide() + result["answer_guide"]}
        return result

    async def pool(self, *, champion: str | None = None, cost: int | None = None,
                   own: dict | None = None, opponents: dict | None = None,
                   starting_copies: int | None = None, target_stars: int | None = None,
                   other_mode: str = "", **_):
        champion = champion.strip()[:60] if isinstance(champion, str) else None
        other_mode = clean(other_mode)[:36] if isinstance(other_mode, str) else ""
        if cost is not None and (type(cost) is not int or not 1 <= cost <= 10):
            return {"status": "invalid_input", "message": "请填实际费用档。"}
        if starting_copies is not None and (type(starting_copies) is not int or not 1 <= starting_copies <= 128):
            return {"status": "invalid_input", "message": "请确认本模式的单卡总数。"}
        if target_stars is not None and (type(target_stars) is not int or target_stars not in (2, 3)):
            return {"status": "invalid_input", "message": "目前可以估算普通合成的两星和三星。"}
        own_copies, valid_own = holdings(own)
        opponent_copies, valid_opponents = holdings(opponents)
        if not valid_own or not valid_opponents:
            return {"status": "invalid_input", "message": "请确认持有数量。可以提供总张数，或逐只告诉我普通合成的星级。"}
        if other_mode:
            result = reported_pool(champion, other_mode, own_copies, opponent_copies, starting_copies, target_stars)
        else:
            try:
                async with asyncio.timeout(11):
                    result = await self.pool_reference(
                        champion=champion, cost=cost, own=own_copies, opponents=opponent_copies,
                        starting_copies=starting_copies, target_stars=target_stars,
                    )
            except TimeoutError:
                result = {"status": "unavailable", "message": "这次查询官网弈子资料超时。"}
            can_calculate = starting_copies is not None or (own_copies is not None and target_stars is not None)
            if result["status"] in ("unavailable", "not_found") and can_calculate:
                catalogue_message = result.get("message", "")
                result = reported_pool(champion, "", own_copies, opponent_copies, starting_copies, target_stars)
                result["catalogue_message"] = catalogue_message
        if self.session.persona_id != DEFAULT_PERSONA and result.get("answer_guide"):
            result = {**result, "answer_guide": self.session.reply_guide() + result["answer_guide"]}
        return result

    async def pool_reference(self, *, champion: str | None = None, cost: int | None = None,
                             own: int | None = None, opponents: int | None = None,
                             starting_copies: int | None = None, target_stars: int | None = None) -> dict:
        resources = ("herourl", "missionurl", "raceurl", "joburl") if champion else ("herourl",)
        season, tables, reference = await self.catalogue.tables(resources)
        if season is None or "herourl" not in tables:
            return {**reference, "status": "unavailable", "message": "暂时读不到本赛季的官网图鉴。"}
        return {**reference, **pool_report(
            season, tables, champion=champion, cost=cost, own=own, opponents=opponents,
            starting_copies=starting_copies, target_stars=target_stars,
        )}

    async def chase_reference(self, plan: dict) -> dict:
        arguments = {
            key: plan[key] for key in ("champion", "own", "opponents", "starting_copies", "target_stars")
            if key in plan
        }
        pool = await self.pool_reference(**arguments)
        if pool["status"] != "unavailable":
            return pool
        estimate = copy_estimate(
            plan.get("own"), plan.get("opponents"), plan.get("starting_copies"), plan.get("target_stars"),
        )
        return {**pool, **estimate, "catalogue_unavailable": True}

    async def chase_count_reference(self, plan: dict) -> dict:
        estimate = copy_estimate(plan.get("own"), plan.get("opponents"), plan.get("starting_copies"), plan.get("target_stars"))
        if not plan.get("champion") or plan.get("own") is None:
            return estimate
        try:
            async with asyncio.timeout(8):
                reference = await self.chase_reference(plan)
        except TimeoutError:
            return {**estimate, "catalogue_unavailable": True}
        return {**estimate, **reference}

    async def synergy_reference(self, facts: dict) -> dict:
        members = [*facts.get("board", ()), *facts.get("bench", ())]
        tables = (*SYNERGY_TABLES, "traiturl")
        if any(member_emblems(member) for member in members):
            tables += ("equipurl",)
        season, data, reference = await self.catalogue.tables(tables)
        if season is None or any(table not in data for table in SYNERGY_TABLES):
            return {**reference, "status": "unavailable", "message": "暂时读不到本赛季的弈子和羁绊资料。"}
        return {**reference, **analyze_synergies(season, data, facts)}

    async def shop_prices(self, names: set[str]) -> dict[str, int]:
        season, data, reference = await self.catalogue.tables(("herourl",))
        if reference.get("stale"):
            return {}
        name_key = name_key_for(season)
        matches: dict[str, list[int]] = {}
        for row in catalogue_roster(data.get("herourl", {})).values():
            name, _ = champion_name_and_form(row["name"])
            matches.setdefault(name_key(name), []).append(catalogue_cost(row))
        return {name: prices[0] for name in names if len(prices := matches.get(name_key(name), [])) == 1}

    async def augment_reference(self, facts: dict) -> dict:
        options = facts.get("augment_options", [])
        if not options:
            return {}
        board = facts.get("board", ())
        targets = facts.get("targets", ())
        carry_items = facts.get("carry_items", [])
        tables = ["hexurl"]
        if board:
            tables.extend(SYNERGY_TABLES)
        if carry_items or any(member_emblems(member) or member.get("equipment") for member in board):
            tables.append("equipurl")
        try:
            async with asyncio.timeout(8):
                season, data, info = await self.catalogue.tables(tables)
        except TimeoutError:
            season, data, info = None, {}, {"status": "unavailable", "message": "这轮官网强化查询超时。"}
        name_key = name_key_for(season)
        if len(targets) == 1:
            target = name_key(targets[0])
            carriers = [
                member for member in board if target in (
                    name_key(member["name"]), normalize(member.get("form", "") + member["name"]),
                )
            ]
            if len(carriers) == 1 and "equipment" in carriers[0]:
                carry_items = carriers[0]["equipment"]
        stale = bool(info.get("stale"))
        records = reference_records("augment", data, season, None) if season and "hexurl" in data else []
        picks = [
            resolve_option({"name": name}, records, stale) for name in facts.get("augment_picks", ())
        ]
        reference = {
            **info,
            "entries": [resolve_option(option, records, stale) for option in options],
            "skill_crit_source": existing_skill_crit(picks, carry_items, data.get("equipurl", {}), name_key=name_key),
        }
        reference.pop("answer_guide", None)
        if season and facts.get("board") and all(table in data for table in SYNERGY_TABLES):
            synergies = analyze_synergies(season, data, facts)
            reference["active_traits"] = [
                trait["name"] for trait in synergies["traits"] if trait.get("active_tier") and trait["thresholds"] != [1]
            ]
        return reference

    async def equipment_reference(self, facts: dict, request: dict, *, include_revisions: bool = False) -> tuple[dict, dict]:
        if mode := request.get("other_mode"):
            message = f"{mode}的弈子与装备资料还待核对。"
            return {"status": "unknown", "mode": mode}, {"priority": "equipment_reference", "next": message}
        if not any(request.get(key) for key in ("champion", "options")) and not any(
            facts.get(key) for key in ("board", "bench", "units", "targets")
        ):
            return {}, {"priority": "equipment_clarify", "question": "你想给哪名弈子配装备，或者想知道哪件给谁？"}
        resources = (*EQUIPMENT_TABLES, "hexurl") if facts.get("augment_picks") else EQUIPMENT_TABLES
        try:
            async with asyncio.timeout(10):
                season, data, reference = await self.catalogue.tables(resources, include_revisions=include_revisions)
        except TimeoutError:
            season, data, reference = None, {}, {}
        reference.pop("answer_guide", None)
        if season is None or not all(data.get(key) for key in ("herourl", "equipurl")):
            return {**reference, "status": "unavailable"}, {
                "priority": "equipment_reference", "next": "暂时读不到本赛季的弈子与装备图鉴。",
            }
        evaluation, rules = analyze_equipment(season, data, facts, request)
        return {**reference, **evaluation}, rules

    async def advise(self, *, topic: str, category: str | None = None, cost: int | None = None,
                     kind: str | None = None, names: list | None = None, champion: str | None = None,
                     opponent: list | None = None, carousel: list | None = None, use_match: bool = True, **_):
        """Chat entry for the shared catalogue and advice; the panel calls advice() with the same request."""
        request = clean_advisor_request({
            "topic": topic, "category": category, "cost": cost, "kind": kind, "names": names,
            "champion": champion, "opponent": opponent, "carousel": carousel,
        })
        if not request["topic"]:
            return {"status": "invalid_topic", "message": "请指定要看的资料库或建议类型。"}
        facts: dict = {}
        if use_match is not False:
            with self.session.lock:
                if self.session.match_needs_confirmation:
                    return {"status": "match_confirmation", "message": "请先确认已经开了新一局，还是继续刚才那局。"}
                facts, _ = self.session.match.view(time.monotonic())
        result = await self.advice(facts, request)
        guide = ADVISOR_GUIDE
        if self.session.persona_id != DEFAULT_PERSONA:
            guide = self.session.reply_guide() + guide
        return {**result, "answer_guide": guide}

    async def advice(self, facts: dict, request: dict) -> dict:
        """Load the tables a topic needs and run it. Results carry season, version, source and check time."""
        try:
            async with asyncio.timeout(11):
                season, data, reference = await self.catalogue.tables(tables_for(request))
        except TimeoutError:
            return {"status": "unavailable", "topic": request["topic"], "message": "这次查询官网超时，请稍后再试。"}
        reference.pop("answer_guide", None)
        if season is None or any(table not in data for table in required_tables(request)):
            return {
                **reference, "status": "unavailable", "topic": request["topic"],
                "message": reference.get("message") or "暂时读不到本赛季需要的官网资料。",
            }
        result = run_advisor(season, data, facts, request)
        return {**reference, **result, "topic": request["topic"]}
