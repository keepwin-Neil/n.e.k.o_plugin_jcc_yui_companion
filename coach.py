"""Answer coaching and augment questions using the current match."""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING

from .augment_pool import TIERS as AUGMENT_TIERS
from .augment_pool import previous_offer_round, reports_from_observations
from .augment_pool import report as augment_pool_report
from .augments import clean_options, selection_rules
from .catalogue_entries import name_key_for
from .chase import chase_count_advice
from .equipment import clean_request as clean_equipment_request
from .knowledge import clean, reference_records
from .match_input import FOCUSES, clean_round, clean_snapshot
from .match_state import MatchContext
from .personas import PERSONAS
from .prompts import AUGMENT_GUIDE, AUGMENT_POOL_GUIDE, COACH_GUIDE, EQUIPMENT_GUIDE, SCREEN_ANSWER_GUIDE
from .screen_context import (
    clarification_rules,
    clean_screen_context,
    extend_screen_context,
    is_current_observation,
    screen_facts,
)
from .season_rules import rules_for
from .shop import completing_offers, price_offers
from .turn_advice import confirm_number, turn_advice

if TYPE_CHECKING:
    from .companion import CompanionSession
    from .reference_queries import ReferenceQueries

class MatchCoach:
    def __init__(self, session: CompanionSession, references: ReferenceQueries, logger):
        self.session = session
        self.references = references
        self.logger = logger

    async def coach(self, *, focus: str = "auto", snapshot: dict | None = None, source: str = "player",
                    observation_id: str = "", equipment: dict | None = None, screen_context: dict | None = None, **_):
        session = self.session
        if focus not in FOCUSES or source not in ("player", "screen", "example"):
            return {"status": "invalid_input", "message": "请选择一个对局问题，并说明信息来自玩家还是截图。"}

        persona = PERSONAS[session.persona_id]
        reply_guide = session.reply_guide(live=True, persona=persona)
        snapshot = clean_snapshot(snapshot)
        screen = clean_screen_context(screen_context) if source == "screen" else None
        now = time.monotonic()
        example = source == "example"
        name_key = name_key_for(self.references.catalogue.cached_season())
        purchase_status = ""
        star_question = ""
        equipment_question = ""
        preserve_board = False
        equipment_request = clean_equipment_request(equipment) if focus == "equipment" else {}
        with session.lock:
            match = MatchContext() if example else session.match
            match.name_key = name_key
            remembered, observations = match.view(now)
            round_corrected = source == "player" and snapshot.get("round_corrected") is True
            resolving_round = (
                round_corrected and session.match_confirmation_round is not None and "augment_pick_replaces" not in snapshot
            )
            if not example and session.match_needs_confirmation and not resolving_round:
                return {
                    "status": "match_confirmation", "answer_guide": reply_guide + COACH_GUIDE,
                    "rules": {"priority": "clarify", "question": "这是新一局，还是继续刚才那局？"},
                }
            if source == "player" and "augment_pick_replaces" in snapshot:
                replaced = snapshot["augment_pick_replaces"]
                pick_round = snapshot.get("augment_pick_round")
                picks = snapshot.get("augment_picks", ())
                if replaced and pick_round and len(picks) == 1 and match.correct_augment(pick_round, replaced, picks[0], now):
                    session.match_revision += 1
                    return {
                        "status": "ok", "answer_guide": reply_guide + AUGMENT_GUIDE,
                        "rules": {"priority": "augment_recorded", "next": f"已把 {pick_round} 的选择订正为{picks[0]}。"},
                    }
                return {
                    "status": "clarify", "answer_guide": reply_guide + AUGMENT_GUIDE,
                    "rules": {"priority": "clarify", "question": "哪一回合的哪条已选强化，需要改成哪一条？"},
                }
            observed_at = now
            remember_topic = source == "player"
            first_screen_read = False
            if screen is not None:
                session.expire_watch(now)
                observation = session.screen_observation
                if not is_current_observation(observation, observation_id, now):
                    return {"status": "expired", "message": "这张图已过期，可以再看一眼当前棋盘。"}
                session.mark_look_read(observation)
                first_screen_read = observation.screen is None
                if observation.screen is not None:
                    if observation.match_round != match.current_round:
                        return {"status": "expired", "message": "已经到了新回合，可以再看一眼当前棋盘。"}
                    if screen["view"] not in ("unknown", observation.screen["view"]):
                        return {
                            "status": "view_required", "screen": {"view": "unknown"},
                            "answer_guide": reply_guide + SCREEN_ANSWER_GUIDE,
                            "rules": {"priority": "clarify", "question": "这张图的归属有冲突，可以再看一眼当前棋盘吗？"},
                        }
                    screen = extend_screen_context(observation.screen, screen, name_key=name_key)
                    observation.screen = screen
                    snapshot = {}
                if rules := clarification_rules(screen, focus, requested=observation.requested):
                    if observation.requested:
                        self.logger.info("金铲铲看图等待玩家确认棋子归属")
                    return {
                        "status": "view_required", "screen": screen, "rules": rules,
                        "answer_guide": reply_guide + SCREEN_ANSWER_GUIDE,
                    }
                if screen["view"] == "opponent_board":
                    observation.screen = screen
                    observation.match_round = match.current_round
                    if observation.requested:
                        self.logger.info("金铲铲看图已核对为对手棋盘")
                    return {
                        "status": "ok", "screen": screen, "facts": remembered, "observations": observations,
                        "answer_guide": reply_guide + SCREEN_ANSWER_GUIDE,
                        "rules": {"priority": "scouting", "next": "这是对手棋盘。按画面里确认的对手棋子回答。"},
                    }
                if first_screen_read:
                    snapshot, preserve_board = screen_facts(screen, snapshot, remembered, name_key=name_key)
                observed_at = observation.observed_at
                remember_topic = first_screen_read and observation.requested and screen["view"] == "own_board"

            reported_round = snapshot.get("round")
            if match.is_earlier_round(reported_round) and not round_corrected:
                if source == "screen" and match.round_recorded_after(observed_at):
                    return {"status": "expired", "message": "已有更新的对局信息。请按最近一轮继续聊。"}
                session.require_match_confirmation(reported_round=reported_round)
                question = (
                    f"图上像是 {reported_round}，你现在开了新一局，还是还在刚才那局？" if source == "screen"
                    else "这是本局回合记错了，还是已经开了新一局？"
                )
                return {
                    "status": "round_confirmation", "answer_guide": reply_guide + COACH_GUIDE,
                    "rules": {"priority": "clarify", "question": question},
                }

            if "purchase" in snapshot.get("chase", {}):
                purchase_status = match.record_chase_purchase(snapshot, source, observed_at)
                if purchase_status in ("recorded", "new_round"):
                    session.match_revision += 1
            elif snapshot and not match.update(
                snapshot, source, observed_at,
                confirm_augment_round=focus == "augment_observation", preserve_board=preserve_board,
            ):
                return {"status": "expired", "message": "已有更新的对局信息。请按最近一轮继续聊。"}
            elif snapshot and not example:
                session.match_revision += 1
            if resolving_round:
                session.clear_match_confirmation()
            if source != "screen" and snapshot.get("star_updates") and purchase_status not in ("already_recorded", "recount"):
                star_question = match.update_stars(snapshot["star_updates"], now)
            elif purchase_status == "recount" and snapshot.get("star_updates"):
                star_question = "能确认一下现在的上场名单和星级吗？"
            if source != "screen" and snapshot.get("equipment_updates") and purchase_status not in ("already_recorded", "recount"):
                equipment_question = match.update_equipment(snapshot["equipment_updates"], carry_reported="carry_items" in snapshot)
            facts, provenance = match.view(now)
            if screen is not None and first_screen_read:
                observation.screen = screen
                observation.match_round = match.current_round
            conflicts = match.number_conflicts()
            revision = session.match_revision
            if focus == "equipment":
                equipment_request, clarification = match.equipment_request(equipment_request, now)

        result = {
            "status": "ok",
            "sample": example,
            "facts": facts,
            "observations": provenance,
            "answer_guide": reply_guide + COACH_GUIDE,
        }
        if screen is not None:
            result["screen"] = screen
            result["answer_guide"] += SCREEN_ANSWER_GUIDE
            if observation.requested:
                self.logger.info("金铲铲看图已核对画面视角")
            if screen["view"] == "own_combat" and focus == "position":
                result["rules"] = {"priority": "position", "next": "按已确认的敌我归属回应这张图。"}
                return result
        if purchase_status:
            result["purchase_status"] = purchase_status
        if purchase_status in ("recount", "new_round") and focus in ("auto", "chase", "chase_count"):
            champion = snapshot["chase"].get("champion") or facts.get("chase", {}).get("champion", "这张牌")
            return {
                **result, "rules": {
                    "priority": "clarify",
                    "question": f"买完后，你场上和备战席一共有几张{champion}？",
                },
            }
        if focus == "synergy" and star_question:
            return {**result, "rules": {"priority": "clarify", "question": star_question}}
        if equipment_question:
            return {**result, "rules": {"priority": "clarify", "question": equipment_question}}
        if focus == "augment_observation":
            options = snapshot.get("augment_options", ())
            match_round = facts.get("round")
            if options and not match_round:
                rules = {"priority": "clarify", "question": "你看到这些强化时是哪个回合？"}
            elif options:
                names = "、".join(option["name"] for option in options)
                rules = {"priority": "augment_observed", "next": f"记下 {match_round} 看到的{names}。"}
            elif snapshot.get("augment_refreshed") or "augment_options" in snapshot:
                rules = {"priority": "augment_panel_cleared", "next": "你可以接着告诉我新面板上的候选。"}
            elif match_round and facts.get("augment_options"):
                rules = {"priority": "augment_observed", "next": f"我记下 {match_round} 的强化候选了。"}
            else:
                rules = {"priority": "clarify", "question": "这一轮你看到了哪条强化？"}
            return {**result, "rules": rules}
        if focus == "equipment":
            result["answer_guide"] = reply_guide + EQUIPMENT_GUIDE + (SCREEN_ANSWER_GUIDE if screen else "")
            result["equipment_request"] = equipment_request
            if clarification:
                result["rules"] = {"priority": "equipment_clarify", "question": clarification}
                return result
            result["official_equipment"], result["rules"] = await self.references.equipment_reference(
                facts, equipment_request,
            )
            if not example:
                with session.lock:
                    if revision != session.match_revision:
                        return {"status": "expired", "message": "这轮信息已经更新，请结合最新装备再算。"}
                    if remember_topic and (facts.get("health") != 0 or "health" in conflicts):
                        match.name_key = name_key_for(self.references.catalogue.cached_season())
                        match.remember_equipment(equipment_request, result["official_equipment"], now)
                    match.review.advice(facts, result["rules"], persona_name=persona.label)
            return result
        if facts.get("health") == 0 and "health" not in conflicts:
            result["rules"] = turn_advice(facts, focus, {}, [], False)
            return result
        if source != "screen" and snapshot.get("chase", {}).get("clear"):
            result["rules"] = {"priority": "chase_cleared", "next": "先停追这张牌，按现在的战力打一轮。"}
            return result
        if focus == "chase_count" or (purchase_status == "already_recorded" and focus in ("auto", "chase")):
            plan = facts.get("chase", {})
            estimate = await self.references.chase_count_reference(plan)
            if not example:
                with session.lock:
                    if revision != session.match_revision:
                        return {"status": "expired", "message": "对局刚更新，请按现在的持有量再查。"}
            result["official_pool"] = estimate
            result["rules"] = chase_count_advice(plan, estimate)
            return result
        if (focus in ("auto", "augment") and source != "screen" and snapshot.get("augment_picks")
                and not snapshot.get("augment_options") and (snapshot.get("augment_pick_round") or not facts.get("augment_options"))):
            picks = "、".join(snapshot["augment_picks"])
            result["rules"] = {"priority": "augment_recorded", "next": f"记住这局选过{picks}了。"}
            return result
        wants_augments = focus == "augment" or (
            focus == "auto" and (
                bool(snapshot.get("augment_options")) or bool(screen and screen["view"] == "own_augment_panel")
            )
        )
        chase = facts.get("chase", {})
        wants_chase = focus == "chase" or (focus == "auto" and "chase" in snapshot)
        eligible_offers = completing_offers(facts, name_key=name_key) if focus in ("auto", "tempo", "chase") else []
        shop_price_names = {
            name_key(card["name"]) for offer in eligible_offers for card in offer["cards"]
            if not card.get("form") and ("cost" not in card or offer.get("verify_champion"))
        }
        has_lineup_evidence = any(
            facts.get(key) for key in ("units", "pairs", "components", "items", "targets", "board", "bench")
        )
        has_synergy_evidence = bool(facts.get("board") or facts.get("trait_targets"))
        wants_lineup = focus == "lineup" or (focus == "auto" and facts.get("targets") and not wants_chase)
        wants_synergy = focus in ("synergy", "lineup") or (
            focus == "auto" and (facts.get("trait_targets") or facts.get("bench"))
        ) or ((focus == "tempo" or wants_chase) and facts.get("bench"))
        lookups = {}
        if wants_augments:
            result["answer_guide"] = reply_guide + AUGMENT_GUIDE + (SCREEN_ANSWER_GUIDE if screen else "")
            result["official_augments"] = await self.references.augment_reference(facts)
        else:
            if wants_lineup and has_lineup_evidence:
                lookups["official_lineups"] = self.references.catalogue.lookup("lineup", [], board=facts)
            if wants_synergy and has_synergy_evidence:
                lookups["official_synergies"] = self.references.synergy_reference(facts)
        if wants_chase and chase.get("target_stars") and chase.get("own") is not None:
            lookups["official_pool"] = self.references.chase_reference(chase)
        if shop_price_names:
            lookups["shop_prices"] = self.references.shop_prices(shop_price_names)

        if lookups:
            try:
                async with asyncio.timeout(11):
                    references = await asyncio.gather(*lookups.values())
            except TimeoutError:
                references = [
                    {} if key == "shop_prices" else {"status": "unavailable", "message": "本轮官网查询超时。"}
                    for key in lookups
                ]
            result.update(zip(lookups, references))

        offers = price_offers(eligible_offers, result.pop("shop_prices", {}), name_key=name_key)

        def recommend(values):
            if wants_augments:
                return selection_rules(result["official_augments"], values, persona=persona)
            return turn_advice(values, focus, result, offers, wants_chase, persona=persona, name_key=name_key)

        rules = confirm_number(facts, conflicts, recommend(facts), recommend)
        if not wants_augments and wants_lineup and not has_lineup_evidence and "question" not in rules:
            rules["question"] = "手上最有把握的主 C 是谁，或者你已经有哪些成装？"
        result["rules"] = rules
        if conflicts:
            result["number_conflicts"] = {
                key: {"player": facts[key], "screen": screen_value} for key, screen_value in conflicts.items()
            }
        if not example:
            with session.lock:
                if revision != session.match_revision:
                    return {"status": "expired", "message": "这轮信息已经更新，请结合最新情况重新判断。"}
                confirmed = {key: value for key, value in facts.items() if key not in conflicts}
                match.review.advice(confirmed, rules, persona_name=persona.label)
        return result

    async def augment_pool(self, *, round: str | None = None, augments: list | None = None,
                           offer_rarity: str | None = None, encounter: str = "", other_mode: str = "",
                           previous_augment: str = "", use_match: bool = True, list_all: bool = False,
                           screen_panel: dict | None = None, **_):
        session = self.session
        guide = {"answer_guide": session.reply_guide() + AUGMENT_POOL_GUIDE}
        if other_mode := clean(other_mode)[:36]:
            return {
                **guide, "status": "unknown", "mode": other_mode,
                "message": f"还没有核实{other_mode}的强化回合规则。",
            }
        # Models often send "" for an optional argument they mean to leave out.
        round_ = clean_round(round)
        if round not in (None, "") and round_ is None:
            return {**guide, "status": "round_required", "question": "你想查哪个回合？可以说 4-2。"}
        if offer_rarity == "":
            offer_rarity = None
        if offer_rarity is not None and offer_rarity not in AUGMENT_TIERS:
            return {**guide, "status": "invalid_rarity", "question": "这轮的面板是银色、金色还是棱彩？"}
        queries = clean_options(augments) if isinstance(augments, list) else ()
        if augments and not queries:
            return {**guide, "status": "query_required", "question": "你想查哪一个强化？可以说它的全名。"}
        if isinstance(screen_panel, dict) and use_match is not False:
            recorded = await self.coach(
                focus="augment_observation", source="screen",
                observation_id=screen_panel.get("observation_id", ""),
                screen_context={"view": "own_augment_panel"},
                snapshot={
                    "round": screen_panel.get("round"),
                    "augment_options": screen_panel.get("options"),
                    "augment_offer_rarity": screen_panel.get("rarity"),
                    "opening_encounter": screen_panel.get("encounter"),
                },
            )
            if recorded["status"] != "ok":
                return {**guide, **recorded}
            if recorded["screen"]["view"] != "own_augment_panel":
                return {**guide, "status": "view_required", "question": "可以再看一眼你现在的强化三选一面板吗？"}
        supplied_encounter = clean(encounter)[:60]
        previous_augment = clean(previous_augment)[:60]
        with session.lock:
            if use_match is not False and session.match_needs_confirmation:
                return {**guide, "status": "match_confirmation", "question": "这是新一局，还是继续刚才那局？"}
            facts, _ = session.match.view(time.monotonic()) if use_match is not False else ({}, {})
            revision = session.match_revision
            current_round = facts.get("round")
            round_ = round_ or current_round
            observed = session.match.augment_observations(round_, current_round) if round_ and use_match is not False else []
            remembered_encounter = facts.get("opening_encounter", "")
            augment_history = {}
            if (
                use_match is not False and not previous_augment and (supplied_encounter or remembered_encounter)
                and round_
            ):
                augment_history = {
                    entry["round"]: entry["selected_augments"] for entry in session.match.review.entries(topic="augment")
                    if entry.get("selected_augments")
                }
        if not round_:
            return {**guide, "status": "round_required", "question": "现在是哪个回合？可以说 4-2。"}
        panel = facts.get("augment_options", []) if round_ == current_round else []
        remembered_tier = facts.get("augment_offer_rarity") if round_ == current_round else None
        uses_match_facts = (
            not round or bool(panel or observed or augment_history or (remembered_tier and not offer_rarity))
            or bool(remembered_encounter and not supplied_encounter)
        )
        try:
            async with asyncio.timeout(11):
                season, data, reference = await self.references.catalogue.tables(("hexurl",))
        except TimeoutError:
            season, data, reference = None, {}, {}
        if uses_match_facts:
            with session.lock:
                if revision != session.match_revision:
                    return {
                        **guide, "status": "expired", "message": "对局刚更新，请用最新回合再查一次。",
                    }
        records = (
            reference_records("augment", data, season, None)
            if season and "hexurl" in data and not reference.get("stale") else []
        )
        if not records:
            unavailable = {
                "status": "unavailable", "round": round_, "message": "暂时无法核对当前版本的官网强化图鉴。",
            }
            evidence = reports_from_observations(queries, observed, round_)
            return {**reference, **guide, **(evidence or unavailable)}
        previous_round = previous_offer_round(round_, rules_for(season).offer_rounds)
        previous_picks = augment_history.get(previous_round, [])
        return {
            **reference,
            **guide,
            **augment_pool_report(
                season, records, round_, queries=queries, panel=panel,
                offer_rarity=offer_rarity or remembered_tier, encounter=supplied_encounter or remembered_encounter,
                previous_augment=previous_augment, previous_picks=previous_picks, list_all=list_all is True,
                observations=observed,
            ),
        }
