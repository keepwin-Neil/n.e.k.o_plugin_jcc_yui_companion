import re
from inspect import signature
from string import Formatter
from unittest.mock import Mock

from plugin.plugins.jcc_yui_companion import prompts, tool_copy
from plugin.plugins.jcc_yui_companion.coach import MatchCoach
from plugin.plugins.jcc_yui_companion.companion import CompanionSession
from plugin.plugins.jcc_yui_companion.personas import PERSONAS
from plugin.plugins.jcc_yui_companion.reference_queries import ReferenceQueries
from plugin.plugins.jcc_yui_companion.tool_registration import register_tools


def test_registered_tools_match_their_descriptions_and_handler_parameters():
    host = Mock()
    session = CompanionSession(host)
    references = ReferenceQueries(session)
    coach = MatchCoach(session, references, host.logger)
    register_tools(host, session, references, coach)
    tools = {call.kwargs["name"]: call.kwargs for call in host.register_llm_tool.call_args_list}
    descriptions = {
        "jcc_companion": tool_copy.COMPANION_TOOL_DESCRIPTION,
        "jcc_knowledge": tool_copy.KNOWLEDGE_TOOL_DESCRIPTION,
        "jcc_coach": tool_copy.COACH_TOOL_DESCRIPTION,
        "jcc_pool": tool_copy.POOL_TOOL_DESCRIPTION,
        "jcc_augment_pool": tool_copy.AUGMENT_POOL_TOOL_DESCRIPTION,
        "jcc_advisor": tool_copy.ADVISOR_TOOL_DESCRIPTION,
    }
    assert set(tools) == set(descriptions)
    for name, tool in tools.items():
        assert tool["description"] == descriptions[name]
        schema = tool["parameters"]
        handler_parameters = signature(tool["handler"]).parameters
        assert set(schema["properties"]) <= handler_parameters.keys()
        assert set(schema.get("required", ())) == {
            key for key in schema["properties"] if handler_parameters[key].default is handler_parameters[key].empty
        }

    companion = tools["jcc_companion"]["parameters"]["properties"]
    actions = re.findall(r"([a-z_]+)=", companion["action"]["description"])
    assert set(actions) == set(companion["action"]["enum"])
    assert set(companion["persona"]["enum"]) == set(PERSONAS)
    coach_schema = tools["jcc_coach"]["parameters"]["properties"]
    copy = tool_copy.COACH_TOOL_DESCRIPTION + prompts.OBSERVATION_GUIDE
    for parent, key in re.findall(r"(snapshot|equipment)\.([a-z_]+)", copy):
        assert key in coach_schema[parent]["properties"], f"{parent}.{key}"
    assert set(re.findall(r"source=([a-z_]+)", copy)) <= set(coach_schema["source"]["enum"])

    model_copy = " ".join(
        text for module in (prompts, tool_copy) for name, text in vars(module).items()
        if name.isupper() and isinstance(text, str)
    )
    assert {"jcc_coach", "jcc_augment_pool"} <= set(re.findall(r"jcc_[a-z_]+", model_copy)) <= tools.keys()
    assert {field for _, field, _, _ in Formatter().parse(prompts.PERSONA_REPLY_GUIDE) if field} == {"label", "guidance"}
    assert PERSONAS["reroll"].guidance in session.reply_guide(persona=PERSONAS["reroll"])
