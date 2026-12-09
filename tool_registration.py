"""Register the companion's chat tools with N.E.K.O."""

from __future__ import annotations

from typing import TYPE_CHECKING

from .advisor import TOOL_PARAMETERS as ADVISOR_PARAMETERS
from .augment_pool import TOOL_PARAMETERS as AUGMENT_POOL_PARAMETERS
from .game_chat import CHAT_GAME_PARAMETER, CHAT_MODE_PARAMETER
from .knowledge import TOOL_PARAMETERS as KNOWLEDGE_PARAMETERS
from .live_dialogue import READ_ONLY_BUDGET_SECONDS
from .match_input import TOOL_PARAMETERS as COACH_PARAMETERS
from .personas import PERSONA_PARAMETER
from .pool import TOOL_PARAMETERS as POOL_PARAMETERS
from .reactions import OUTCOME_PARAMETER
from .tool_copy import (
    ADVISOR_TOOL_DESCRIPTION,
    AUGMENT_POOL_TOOL_DESCRIPTION,
    COACH_TOOL_DESCRIPTION,
    COMPANION_ACTION_DESCRIPTION,
    COMPANION_DETAILS_DESCRIPTION,
    COMPANION_REVIEW_TOPIC_DESCRIPTION,
    COMPANION_ROUND_DESCRIPTION,
    COMPANION_TOOL_DESCRIPTION,
    KNOWLEDGE_TOOL_DESCRIPTION,
    POOL_TOOL_DESCRIPTION,
)

if TYPE_CHECKING:
    from plugin.sdk.plugin import NekoPluginBase

    from .coach import MatchCoach
    from .companion import CompanionSession
    from .reference_queries import ReferenceQueries

TOOL_NAME = "jcc_companion"
KNOWLEDGE_TOOL = "jcc_knowledge"
COACH_TOOL = "jcc_coach"
POOL_TOOL = "jcc_pool"
AUGMENT_POOL_TOOL = "jcc_augment_pool"
ADVISOR_TOOL = "jcc_advisor"

TOOL_PARAMETERS = {
    "type": "object",
    "properties": {
        "action": {
            "type": "string",
            "enum": [
                "start", "new_match", "resume_match", "look", "watch", "quiet", "review", "finish", "stop", "status",
                "persona", "game_mode", "restore_mouse", "pass_mouse", "reaction",
            ],
            "description": COMPANION_ACTION_DESCRIPTION,
        },
        "details": {
            "type": "string",
            "description": COMPANION_DETAILS_DESCRIPTION,
            "maxLength": 240,
        },
        "confirm_vision": {
            "type": "boolean",
            "description": "首次单次看图时，已告知截图去向且玩家明确同意后才填 true。使用原来的 look 请求。",
        },
        "round": {
            "type": "string",
            "description": COMPANION_ROUND_DESCRIPTION,
        },
        "review_topic": {
            "type": "string",
            "enum": ["augment", "equipment"],
            "description": COMPANION_REVIEW_TOPIC_DESCRIPTION,
        },
        "persona": PERSONA_PARAMETER,
        "game_mode": CHAT_MODE_PARAMETER,
        "game": CHAT_GAME_PARAMETER,
        "outcome": OUTCOME_PARAMETER,
    },
    "required": ["action"],
    "additionalProperties": False,
}


def register_tools(
    plugin: NekoPluginBase, session: CompanionSession, references: ReferenceQueries, match_coach: MatchCoach,
):
    live = session.live
    plugin.register_llm_tool(
        name=TOOL_NAME,
        description=COMPANION_TOOL_DESCRIPTION,
        parameters=TOOL_PARAMETERS,
        handler=live.wrap(TOOL_NAME, session.companion),
        timeout=5,
        role=session.role,
    )
    plugin.register_llm_tool(
        name=KNOWLEDGE_TOOL,
        description=KNOWLEDGE_TOOL_DESCRIPTION,
        parameters=KNOWLEDGE_PARAMETERS,
        handler=live.wrap(
            KNOWLEDGE_TOOL, references.knowledge, budget=READ_ONLY_BUDGET_SECONDS, parameters=KNOWLEDGE_PARAMETERS,
        ),
        timeout=14,
        role=session.role,
    )
    plugin.register_llm_tool(
        name=COACH_TOOL,
        description=COACH_TOOL_DESCRIPTION,
        parameters=COACH_PARAMETERS,
        handler=live.wrap(COACH_TOOL, match_coach.coach),
        timeout=14,
        role=session.role,
    )
    plugin.register_llm_tool(
        name=POOL_TOOL,
        description=POOL_TOOL_DESCRIPTION,
        parameters=POOL_PARAMETERS,
        handler=live.wrap(POOL_TOOL, references.pool, budget=READ_ONLY_BUDGET_SECONDS, parameters=POOL_PARAMETERS),
        timeout=14,
        role=session.role,
    )
    plugin.register_llm_tool(
        name=AUGMENT_POOL_TOOL,
        description=AUGMENT_POOL_TOOL_DESCRIPTION,
        parameters=AUGMENT_POOL_PARAMETERS,
        # Reads and may record this match's panel, so it always answers with the current match.
        handler=live.wrap(AUGMENT_POOL_TOOL, match_coach.augment_pool),
        timeout=14,
        role=session.role,
    )
    plugin.register_llm_tool(
        name=ADVISOR_TOOL,
        description=ADVISOR_TOOL_DESCRIPTION,
        parameters=ADVISOR_PARAMETERS,
        # Read-only: it never changes the match, so a slow catalogue can answer with a short holding line.
        handler=live.wrap(
            ADVISOR_TOOL, references.advise, budget=READ_ONLY_BUDGET_SECONDS, parameters=ADVISOR_PARAMETERS,
        ),
        timeout=14,
        role=session.role,
    )
