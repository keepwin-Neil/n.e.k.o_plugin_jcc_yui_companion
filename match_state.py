"""Keep confirmed facts, purchases, and observations for the active match."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from secrets import token_hex

from .catalogue_entries import NameKey, canonical_name
from .chase import CHASE_TTL, ROUND_BOUND_CHASE_FACTS
from .equipment import TOPIC_LIFETIME, equipment_topic, resolve_follow_up
from .knowledge import augment_name_key, normalize
from .match_input import (
    CONFLICT_LABELS,
    EQUIPMENT_FACTS,
    INVENTORY_FIELDS,
    LISTS,
    MEMBER_LIMITS,
    NUMBERS,
    WORN_FIELDS,
    round_key,
)
from .recap import MatchReview
from .synergies import is_emblem

FACT_TTL = (
    {key: 55 for key in (*NUMBERS, *MEMBER_LIMITS, "board_complete")}
    | {key: 100 for key in LISTS}
    | {
        "round": 80, "upgraded": 30, "shop": 20, "augment_options": 40, "augment_need": 40,
        "augment_offer_rarity": 80, "augment_picks": None, "opening_encounter": None,
    }
)
ROUND_BOUND_FACTS = (
    {*NUMBERS, *MEMBER_LIMITS, "round", "board_complete", "units", "pairs", "upgraded", "shop"}
    | {"augment_options", "augment_need", "augment_offer_rarity", "carry_items"}
)


@dataclass(frozen=True)
class Fact:
    value: str | int | bool | tuple[str | dict, ...]
    observed_at: float
    source: str


@dataclass(frozen=True)
class ChaseHoldings(Fact):
    value: int
    reference: str
    purchase: tuple[str, int] | None = None


@dataclass
class AugmentPanels:
    latest: Fact | None = None
    previous: list[Fact] = field(default_factory=list)

    def refresh(self):
        if self.latest is not None:
            self.previous = [*self.previous[-7:], self.latest]
            self.latest = None


class MatchContext:
    def __init__(self, name_key: NameKey = canonical_name):
        self.name_key = name_key
        self._facts: dict[str, Fact] = {}
        self._chase: dict[str, Fact] = {}
        self._round: str | None = None
        self._number_conflicts: dict[str, int] = {}
        self._shop_changed_at: float | None = None
        self._star_update_at: float | None = None
        self._equipment_changed_at: float | None = None
        self._augment_panel_changed_at: float | None = None
        self._augment_panels: dict[str, AugmentPanels] = {}
        self._equipment_topic: tuple[dict, float] | None = None
        self.review = MatchReview()

    @property
    def current_round(self) -> str | None:
        return self._round

    def is_earlier_round(self, reported_round: str | None) -> bool:
        return bool(reported_round and self._round and round_key(reported_round) < round_key(self._round))

    def round_recorded_after(self, observed_at: float) -> bool:
        round_fact = self._facts.get("round")
        return round_fact is not None and round_fact.observed_at > observed_at

    def clear(self):
        self._facts.clear()
        self._chase.clear()
        self._round = None
        self._number_conflicts.clear()
        self._shop_changed_at = None
        self._star_update_at = None
        self._equipment_changed_at = None
        self._augment_panel_changed_at = None
        self._augment_panels.clear()
        self._equipment_topic = None
        self.review.clear()

    def equipment_request(self, request: dict, now: float) -> tuple[dict, str]:
        topic, timestamp = self._equipment_topic or ({}, float("-inf"))
        if now - timestamp > TOPIC_LIFETIME:
            topic = {}
        return resolve_follow_up(request, topic)

    def remember_equipment(self, request: dict, reference: dict, called_at: float):
        if self._equipment_topic and called_at < self._equipment_topic[1]:
            return
        if topic := equipment_topic(request, reference, self.name_key):
            self._equipment_topic = topic, called_at

    def _update_chase(self, changes: dict, source: str, now: float):
        if changes.get("clear"):
            if source != "screen":
                self._chase.clear()
            return
        previous_champion = self._chase.get("champion")
        champion = changes.get("champion")
        if source == "screen" and champion is None:
            return
        if champion is not None and (
            previous_champion is None or self.name_key(champion) != self.name_key(previous_champion.value)
        ):
            if source == "screen":
                return
            self._chase.clear()
        elif previous_champion is None:
            return

        for key, value in changes.items():
            if source == "screen" and key not in ("own", "opponents"):
                continue
            previous = self._chase.get(key)
            if source == "screen" and previous and previous.source == "player" and now - previous.observed_at < 35:
                continue
            if value is None:
                self._chase.pop(key, None)
            elif key == "own":
                self._chase[key] = ChaseHoldings(value, now, source, token_hex(6))
            else:
                self._chase[key] = Fact(value, now, source)

    def record_chase_purchase(self, snapshot: dict, source: str, now: float) -> str:
        changes = snapshot["chase"]
        purchase = changes["purchase"]
        own = self._chase.get("own")
        target = self._chase.get("champion")
        requested = changes.get("champion")
        reported_round = snapshot.get("round")
        if (source == "player" and snapshot.get("round_corrected") is True
                and reported_round and reported_round != self._round):
            update = {key: value for key, value in changes.items() if key != "purchase"}
            self.update({**snapshot, "chase": update}, source, now)
            self._chase.pop("own", None)
            return "new_round"
        if (source != "player" or not purchase or not isinstance(own, ChaseHoldings) or not target
                or (requested and self.name_key(requested) != self.name_key(target.value))):
            return "recount"

        basis, copies = purchase["basis"], purchase["copies"]
        receipt = (basis, copies)
        if reported_round and reported_round != self._round:
            if basis == own.reference and self._round and round_key(reported_round) > round_key(self._round):
                update = {key: value for key, value in changes.items() if key != "purchase"}
                self.update({**snapshot, "chase": update}, source, now)
                return "new_round"
            return "recount"
        if own.purchase == receipt:
            return "already_recorded"
        if basis != own.reference or own.value + copies > 128:
            return "recount"

        update = {key: value for key, value in changes.items() if key != "purchase"}
        update["own"] = own.value + copies
        self.update({**snapshot, "chase": update, "shop_changed": True}, source, now)
        if isinstance(confirmed := self._chase.get("own"), ChaseHoldings):
            self._chase["own"] = replace(confirmed, purchase=receipt)
        if "gold" not in snapshot:
            self._facts.pop("gold", None)
            self._number_conflicts.pop("gold", None)
        if "pairs" not in snapshot and (pairs := self._facts.get("pairs")):
            tracked = self.name_key(target.value)
            remaining = tuple(name for name in pairs.value if self.name_key(name) != tracked)
            self._facts["pairs"] = replace(pairs, value=remaining)
        return "recorded"

    def _remember_augments(self, picks: tuple[str, ...], source: str, now: float,
                           panel_round: str | None, pick_round: str | None):
        previous = self._facts.get("augment_picks")
        known = {augment_name_key(name): name for name in previous.value} if previous else {}
        new_picks = {augment_name_key(name): name for name in picks}
        if source == "player":
            if pick_round and (self._round is None or round_key(pick_round) <= round_key(self._round)):
                self.review.selected_augments(pick_round, list(new_picks.values()))
            elif not pick_round and panel_round and len(new_picks) == 1 and not (new_picks.keys() & known.keys()):
                self.review.selected_augments(panel_round, list(new_picks.values()))
        known.update(new_picks)
        self._facts["augment_picks"] = Fact(tuple(known.values())[-12:], now, source)

        pending = self._facts.get("augment_options")
        if ((not pick_round or pick_round == panel_round) and pending
                and any(augment_name_key(option["name"]) in new_picks for option in pending.value)):
            self._facts.pop("augment_options", None)
            self._facts.pop("augment_need", None)
            self._augment_panel_changed_at = now

    def correct_augment(self, round_: str, previous: str, replacement: str, now: float) -> bool:
        if not self.review.correct_augment(round_, previous, replacement):
            return False
        previous_key = augment_name_key(previous)
        still_selected = any(
            augment_name_key(pick) == previous_key
            for entry in self.review.entries(topic="augment") for pick in entry.get("selected_augments", ())
        )
        current = self._facts.get("augment_picks")
        known = {
            augment_name_key(name): name for name in (current.value if current else ())
            if still_selected or augment_name_key(name) != previous_key
        }
        known[augment_name_key(replacement)] = replacement
        self._facts["augment_picks"] = Fact(tuple(known.values())[-12:], now, "player")
        return True

    def augment_observations(self, round_: str, active_round: str | None) -> list[dict]:
        panels = self._augment_panels.get(round_)
        if panels is None:
            return []
        active = self._facts.get("augment_options") if round_ == active_round else None
        history = [*panels.previous, panels.latest] if panels.latest is not None else panels.previous
        return [
            {**option, "source": panel.source, "panel_state": "current" if panel is active else "seen_in_round"}
            for panel in reversed(history) for option in panel.value
        ]

    def _matching_members(self, update: dict) -> list[tuple[str, int, dict]]:
        name = self.name_key(update["name"])
        form = normalize(update.get("form", ""))
        return [
            (location, index, member) for location in MEMBER_LIMITS
            if (not update.get("location") or location == update["location"]) and (fact := self._facts.get(location))
            for index, member in enumerate(fact.value)
            if self.name_key(member["name"]) == name
            and (not form or not member.get("form") or normalize(member["form"]) == form)
        ]

    def _replace_member(self, location: str, index: int, member: dict):
        fact = self._facts[location]
        members = list(fact.value)
        members[index] = member
        self._facts[location] = replace(fact, value=tuple(members))

    def update_stars(self, updates: tuple[dict, ...], now: float) -> str:
        question = ""
        for update in updates:
            name, stars = update["name"], update["stars"]
            matches = self._matching_members(update)
            if len(matches) != 1:
                if not question:
                    question = (
                        f"目前有几只{name}，哪只现在是 {stars} 星？" if matches
                        else f"能报一下{name}现在所在的场上或备战席名单吗？"
                    )
                continue
            location, index, member = matches[0]
            updated = {**member, "stars": stars}
            if update.get("form"):
                updated["form"] = update["form"]
            if updated != member:
                self._replace_member(location, index, updated)
                self._star_update_at = now
        return question

    def update_equipment(self, updates: tuple[dict, ...], *, carry_reported: bool) -> str:
        question = ""
        targets = self._facts.get("targets")
        carry = self.name_key(targets.value[0]) if targets and len(targets.value) == 1 else ""
        for update in updates:
            matches = self._matching_members(update)
            if len(matches) != 1:
                if not question:
                    name = update["name"]
                    question = (
                        f"哪只{name}换了装备？可以说场上、备战席或具体形态。"
                        if matches else f"能报一下{name}的位置和现在穿着的装备吗？"
                    )
                continue
            location, index, member = matches[0]
            updated = member.copy()
            if "equipment" in update:
                for key in WORN_FIELDS:
                    updated.pop(key, None)
            elif "equipment" in updated:
                updated["equipment"] = [name for name in updated["equipment"] if not is_emblem(name)]
            updated.update((key, update[key]) for key in WORN_FIELDS if key in update)
            if "form" in update:
                updated["form"] = update["form"]
            self._replace_member(location, index, updated)
            if location == "board" and not carry_reported and carry in (
                self.name_key(member["name"]), normalize(updated.get("form", "") + member["name"]),
            ):
                if "equipment" in update:
                    self._facts.pop("carry_items", None)
                elif worn := self._facts.get("carry_items"):
                    ordinary = tuple(name for name in worn.value if not is_emblem(name))
                    self._facts["carry_items"] = replace(worn, value=(*ordinary, *update["emblems"])[:3])
        return question

    def update(self, snapshot: dict, source: str, now: float, *,
               confirm_augment_round: bool = False, preserve_board: bool = False) -> bool:
        if source == "screen" and any(
            fact.observed_at > now for fact in (*self._facts.values(), *self._chase.values())
        ):
            return False
        prior_shop_changed = self._shop_changed_at is not None and now < self._shop_changed_at
        if source == "screen" and "shop" in snapshot and prior_shop_changed:
            snapshot = {key: value for key, value in snapshot.items() if key != "shop"}
        if (source == "screen" and self._star_update_at is not None and now <= self._star_update_at
                and MEMBER_LIMITS.keys() & snapshot.keys()):
            return False
        if (source == "screen" and self._equipment_changed_at is not None and now <= self._equipment_changed_at
                and EQUIPMENT_FACTS & snapshot.keys()):
            return False
        if (source == "screen" and self._augment_panel_changed_at is not None and now <= self._augment_panel_changed_at
                and {"augment_options", "augment_need", "augment_offer_rarity"}.intersection(snapshot)):
            return False
        if source == "screen" and preserve_board:
            snapshot = {key: value for key, value in snapshot.items() if key not in ("board", "board_complete")}
        current_round = snapshot.get("round")
        if current_round and self._round and current_round != self._round:
            if self.is_earlier_round(current_round):
                if source != "player" or snapshot.get("round_corrected") is not True:
                    return False
                self._augment_panels = {
                    round_: panel for round_, panel in self._augment_panels.items()
                    if round_key(round_) <= round_key(current_round)
                }
                discarded_picks = self.review.remove_later_rounds(current_round)
                if discarded_picks and (picks := self._facts.get("augment_picks")):
                    remaining = tuple(name for name in picks.value if augment_name_key(name) not in discarded_picks)
                    self._facts["augment_picks"] = replace(picks, value=remaining)
            elif source == "player" and (damage := snapshot.get("last_loss_damage")):
                self.review.following_battle(self._round, current_round, damage)
            for key in ROUND_BOUND_FACTS:
                self._facts.pop(key, None)
            for key in ROUND_BOUND_CHASE_FACTS:
                self._chase.pop(key, None)
            self._number_conflicts.clear()
        round_fact = self._facts.get("round")
        if (confirm_augment_round and current_round and self._round in (None, current_round) and "augment_options" not in snapshot
                and not snapshot.get("augment_refreshed")):
            pending = self._facts.get("augment_options")
            if pending and pending.value:
                self._augment_panels.setdefault(current_round, AugmentPanels()).latest = pending
        self._round = current_round or self._round
        panel_round = current_round
        if panel_round is None and round_fact and now - round_fact.observed_at <= FACT_TTL["round"]:
            panel_round = round_fact.value
        pick_round = snapshot.get("augment_pick_round")
        if pick_round and pick_round != panel_round and snapshot.get("augment_options") == ():
            snapshot = {key: value for key, value in snapshot.items() if key != "augment_options"}
        if source == "player":
            if snapshot.get("augment_options") == ():
                self._augment_panel_changed_at = now
            if snapshot.get("augment_refreshed"):
                self._augment_panel_changed_at = now
                for key in ("augment_options", "augment_need", "augment_offer_rarity"):
                    self._facts.pop(key, None)
                if panels := self._augment_panels.get(panel_round):
                    panels.refresh()
        if source == "player" and (review := snapshot.get("review")):
            review_round = review.get("round") or current_round
            if review_round is None and (round_fact := self._facts.get("round")):
                if now - round_fact.observed_at <= FACT_TTL["round"]:
                    review_round = round_fact.value
            if review_round and (self._round is None or round_key(review_round) <= round_key(self._round)):
                self.review.report(review_round, {key: value for key, value in review.items() if key != "round"})
        if source == "player" and (snapshot.get("shop_changed") or "upgraded" in snapshot or "shop" in snapshot):
            self._facts.pop("shop", None)
            self._shop_changed_at = now
        targeted_equipment = snapshot.get("equipment_updates")
        if source == "player" and (snapshot.get("equipment_changed") or targeted_equipment):
            self._equipment_changed_at = now
            for key in (("items", "components") if targeted_equipment else INVENTORY_FIELDS):
                self._facts.pop(key, None)
            if not targeted_equipment:
                for key in MEMBER_LIMITS:
                    if (fact := self._facts.get(key)) and key not in snapshot:
                        members = tuple({
                            field: value for field, value in member.items() if field not in WORN_FIELDS
                        } for member in fact.value)
                        self._facts[key] = replace(fact, value=members)
        if source == "player" and snapshot.get("upgraded"):
            upgraded_names = {self.name_key(name) for name in snapshot["upgraded"]}
            if (pairs := self._facts.get("pairs")) and "pairs" not in snapshot:
                remaining = tuple(name for name in pairs.value if self.name_key(name) not in upgraded_names)
                self._facts["pairs"] = Fact(remaining, pairs.observed_at, pairs.source)
            if (target := self._chase.get("champion")) and self.name_key(target.value) in upgraded_names:
                self._chase.pop("own", None)
        previous_board = self._facts.get("board")
        keep_player_board = (
            source == "screen" and previous_board and previous_board.source == "player"
            and now - previous_board.observed_at < 35
        )
        if "board" in snapshot and "open_slots" not in snapshot and not keep_player_board:
            self._facts.pop("open_slots", None)
        if source != "screen" and (picks := snapshot.get("augment_picks")):
            self._remember_augments(picks, source, now, panel_round, pick_round)
        if "augment_options" in snapshot and not snapshot["augment_options"]:
            self._facts.pop("augment_need", None)
        for key, value in snapshot.items():
            if key in (
                "round_corrected", "shop_changed", "equipment_changed", "equipment_updates", "star_updates",
                "review", "augment_picks", "augment_pick_round", "augment_refreshed", "augment_pick_replaces",
            ):
                continue
            if key == "chase":
                self._update_chase(value, source, now)
                continue
            previous = self._facts.get(key)
            if (
                source == "screen" and key not in ("shop", "augment_options")
                and previous and previous.source == "player" and now - previous.observed_at < 35
            ):
                if key in CONFLICT_LABELS and value != previous.value:
                    self._number_conflicts[key] = value
                else:
                    self._number_conflicts.pop(key, None)
                continue
            if key == "targets":
                old_targets = previous.value if previous else ()
                if tuple(map(self.name_key, value)) != tuple(map(self.name_key, old_targets)):
                    self._facts.pop("carry_items", None)
            fact = Fact(value, now, source)
            self._facts[key] = fact
            if key == "augment_options" and panel_round and value:
                self._augment_panels.setdefault(panel_round, AugmentPanels()).latest = fact
                if len(self._augment_panels) > 8:
                    self._augment_panels.pop(min(self._augment_panels, key=round_key))
            self._number_conflicts.pop(key, None)
        if (health := self._facts.get("health")) and health.value == 0:
            self._chase.clear()
            self._equipment_topic = None
        return True

    def number_conflicts(self) -> dict[str, int]:
        return {key: value for key, value in self._number_conflicts.items() if key in self._facts}

    def view(self, now: float) -> tuple[dict, dict]:
        self._facts = {
            key: fact for key, fact in self._facts.items()
            if key in FACT_TTL and ((lifetime := FACT_TTL[key]) is None or now - fact.observed_at <= lifetime)
        }
        self._chase = {
            key: fact for key, fact in self._chase.items()
            if (lifetime := CHASE_TTL[key]) is None or now - fact.observed_at <= lifetime
        }
        if "champion" not in self._chase:
            self._chase.clear()
        self._number_conflicts = self.number_conflicts()
        if self._equipment_topic and now - self._equipment_topic[1] > TOPIC_LIFETIME:
            self._equipment_topic = None
        if not self._facts and not self._chase and not self.review and not self._augment_panels and self._equipment_topic is None:
            self._round = None
        values = {
            key: list(fact.value) if isinstance(fact.value, tuple) else fact.value
            for key, fact in self._facts.items()
        }
        provenance = {
            key: {"source": fact.source, "age_seconds": max(0, int(now - fact.observed_at))}
            for key, fact in self._facts.items()
        }
        if self._chase:
            values["chase"] = {key: fact.value for key, fact in self._chase.items()}
            if isinstance(own := self._chase.get("own"), ChaseHoldings):
                values["chase"]["own_reference"] = own.reference
            provenance["chase"] = {
                key: {"source": fact.source, "age_seconds": max(0, int(now - fact.observed_at))}
                for key, fact in self._chase.items()
            }
        return values, provenance
