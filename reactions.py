"""Player-confirmed outcomes for the companion and tactics panel."""

from dataclasses import asdict, dataclass

OUTCOMES = ("battle_win", "battle_loss", "match_win", "match_loss")
MATCH_OUTCOMES = OUTCOMES[2:]
OUTCOME_LABELS = {
    "battle_win": "赢了这一轮战斗",
    "battle_loss": "输掉了这一轮战斗",
    "match_win": "赢得了整局（吃鸡）",
    "match_loss": "输掉了整局",
}
OUTCOME_PARAMETER = {
    "type": "string",
    "enum": list(OUTCOMES),
    "description": "仅在玩家明确报出结果时填写。"
    + "、".join(f"{key} 表示{label}" for key, label in OUTCOME_LABELS.items())
    + "。",
}
REACTION_GUIDE = (
    "玩家已确认这条结果。赢了就为这一轮或这局庆祝一句。"
    "输了先接住心情，不责备玩家。区分单轮战斗和整局。"
    "先回应情绪，玩家想盘原因时再聊。没有明确报出的名次和战斗细节留空。"
)


@dataclass(frozen=True)
class MatchReaction:
    outcome: str
    persona: str
    round: str | None = None

    def view(self) -> dict:
        return asdict(self)
