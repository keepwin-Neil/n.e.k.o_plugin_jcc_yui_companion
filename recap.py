"""Small in-memory record of the decisions and outcomes in the current match."""

from .knowledge import augment_name_key, clean, normalize

REVIEW_SCHEMA = {
    "type": "object",
    "description": "只记录玩家明确做过的关键行动和实际结果，round 填这项决定发生的回合。",
    "properties": {
        "round": {"type": "string", "description": "实际做决定的回合，例如 4-2。默认用当前回合。"},
        "action": {"type": "string", "maxLength": 120, "description": "玩家确认实际做了什么。"},
        "outcome": {"type": "string", "maxLength": 120, "description": "玩家确认实际发生的结果。"},
        "spent": {"type": "integer", "minimum": 0, "maximum": 999, "description": "本次行动已确认实际花掉的金币。"},
    },
    "additionalProperties": False,
}
GENERAL_ADVICE = {
    "buy_upgrade", "bench_upgrade", "level_for_trait", "survive", "stabilize",
    "recheck_after_upgrade", "bounded_roll", "stop_chasing", "stabilize_first",
    "hold_shop_offer", "hold_gold", "avoid_forcing",
}
TOPIC_ADVICE = {
    "augment": {"augment_pick", "compare_augments"},
    "equipment": {"equipment_pick"},
}


def clean_review(value: object) -> dict:
    if not isinstance(value, dict):
        return {}
    review = {}
    for field in ("action", "outcome"):
        raw = value.get(field)
        text = clean(raw)[:120] if isinstance(raw, str) else ""
        if normalize(text):
            review[field] = text
    spent = value.get("spent")
    if type(spent) is int and 0 <= spent <= 999:
        review["spent"] = spent
    return review


class MatchReview:
    def __init__(self):
        self._rounds: dict[str, dict] = {}

    def __bool__(self) -> bool:
        return bool(self._rounds)

    def clear(self):
        self._rounds.clear()

    def remove_later_rounds(self, match_round: str) -> set[str]:
        cutoff = self._round_order(match_round)
        discarded = set()
        for key in tuple(self._rounds):
            if self._round_order(key) > cutoff:
                discarded.update(map(augment_name_key, self._rounds.pop(key).get("selected_augments", ())))
        kept = {
            augment_name_key(name)
            for record in self._rounds.values() for name in record.get("selected_augments", ())
        }
        return discarded - kept

    def update(self, match_round: str, values: dict):
        self._rounds.setdefault(match_round, {"round": match_round}).update(values)
        if len(self._rounds) > 12:
            del self._rounds[min(self._rounds, key=self._round_order)]

    @staticmethod
    def _round_order(value: str) -> tuple[int, int]:
        stage, step = value.split("-")
        return int(stage), int(step)

    def report(self, match_round: str, values: dict):
        record = self._rounds.get(match_round, {})
        if "action" in record and "action" in values and values["action"] != record["action"]:
            record.pop("spent", None)
            record.pop("outcome", None)
        self.update(match_round, values)

    def selected_augments(self, match_round: str, names: list[str]):
        previous = self._rounds.get(match_round, {}).get("selected_augments", ())
        selected = {augment_name_key(name): name for name in (*previous, *names)}
        self.update(match_round, {"selected_augments": list(selected.values())[-12:]})

    def correct_augment(self, match_round: str, previous: str, replacement: str) -> bool:
        record = self._rounds.get(match_round, {})
        picks = record.get("selected_augments", [])
        previous_key = augment_name_key(previous)
        if not any(augment_name_key(name) == previous_key for name in picks):
            return any(augment_name_key(name) == augment_name_key(replacement) for name in picks)
        corrected = {
            augment_name_key(name): name
            for name in (replacement if augment_name_key(pick) == previous_key else pick for pick in picks)
        }
        record["selected_augments"] = list(corrected.values())
        return True

    def advice(self, facts: dict, rules: dict, *, persona_name: str = ""):
        match_round = facts.get("round")
        priority = rules.get("priority")
        topic = next((name for name, priorities in TOPIC_ADVICE.items() if priority in priorities), "")
        if not match_round or (not topic and priority not in GENERAL_ADVICE) or not rules.get("next"):
            return
        decisions = self._rounds.get(match_round, {}).get("advice", []).copy()
        item = {key: facts[key] for key in ("health", "gold", "level") if key in facts}
        item["topic"] = topic
        if persona_name:
            item["persona_name"] = persona_name
        for key in ("next", "reason", "recheck", "spend_gold", "first_search_gold", "reserve_for_purchases",
                    "stop_gold", "option", "contenders", "partial_panel", "unresolved_options"):
            if key in rules:
                item[key] = rules[key]
        previous = [index for index, decision in enumerate(decisions) if decision.get("topic", "") == topic]
        if previous and decisions[previous[-1]] == item:
            return
        if len(previous) >= 2:
            decisions.pop(previous[0])
        self.update(match_round, {"advice": [*decisions, item]})

    def following_battle(self, prior_round: str, match_round: str, damage: int):
        prior_stage, prior_step = self._round_order(prior_round)
        stage, step = self._round_order(match_round)
        if prior_round in self._rounds and stage == prior_stage and step == prior_step + 1:
            self.update(prior_round, {"reported_next_loss": damage})

    def entries(self, match_round: str | None = None, topic: str = "") -> list[dict]:
        rounds = [match_round] if match_round else sorted(self._rounds, key=self._round_order)
        entries = []
        for round_ in rounds:
            row = self._rounds.get(round_)
            if row is None:
                continue
            if topic:
                advice = [item for item in row.get("advice", ()) if item.get("topic") == topic]
                if not advice and not (topic == "augment" and row.get("selected_augments")):
                    continue
                row = {**row, "advice": advice}
            entries.append(row)
        return entries
