"""Bind the companion's lifecycle, panel, and timer to N.E.K.O."""

from __future__ import annotations

from plugin.sdk.plugin import (
    Err,
    NekoPluginBase,
    Ok,
    SdkError,
    lifecycle,
    neko_plugin,
    plugin_entry,
    timer_interval,
    ui,
)

from .coach import MatchCoach
from .companion import CompanionSession
from .desktop_input import GameInputMonitor
from .invitation import INVITE_ACTION, INVITE_DECISIONS, answer_launch_invitation
from .observation import BoardObservation
from .personas import PERSONA_PARAMETER
from .reference_queries import ReferenceQueries
from .tool_registration import register_tools

PANEL_ACTIONS = ("start", "look", "watch", "quiet", "stop", "new_match", "resume_match", "restore_mouse", "pass_mouse")


@neko_plugin
class YuiJccCompanion(NekoPluginBase):
    def __init__(self, ctx):
        super().__init__(ctx)
        self.session = CompanionSession(self)
        self.references = ReferenceQueries(self.session)
        self.match_coach = MatchCoach(self.session, self.references, self.logger)
        self.observation = BoardObservation(self, self.session)
        self.game_input = GameInputMonitor(self.session, self.logger)

    @lifecycle(id="startup")
    async def startup(self, **_):
        await self.session.load_settings()
        register_tools(self, self.session, self.references, self.match_coach)
        self.game_input.start()
        return Ok({"role": self.session.role})

    @lifecycle(id="shutdown")
    async def shutdown(self, **_):
        await self.game_input.stop()
        with self.session.lock:
            self.session.set_mode("idle")
            self.session.reset_match()
        return Ok({"status": "stopped"})

    @timer_interval(id="observe_board", seconds=2)
    async def observe_board(self, **_):
        await self.observation.observe_board()

    @ui.context(id="companion_state")
    async def companion_state(self):
        status = await self.session.companion(action="status")
        status["catalogue"] = self.references.catalogue.season_status()
        return status

    @ui.action(label="切换陪伴状态", refresh_context=True)
    @plugin_entry(
        id="companion_control",
        name="陪伴面板操作",
        description="执行玩家在陪伴面板选择的操作。",
        input_schema={
            "type": "object",
            "properties": {"action": {"type": "string", "enum": list(PANEL_ACTIONS)}},
            "required": ["action"],
            "additionalProperties": False,
        },
        persist=False,
        timeout=5,
    )
    async def companion_control(self, action: str, **_):
        if action not in PANEL_ACTIONS:
            return Err(SdkError("请在陪伴面板选择一个操作。"))
        result = await self.session.companion(action=action, from_panel=True)
        if "mode" not in result and result.get("status") != "waiting_for_window":
            return Err(SdkError(result["message"]))
        return Ok(result)

    @ui.action(label="打开金铲铲时邀请我", refresh_context=True)
    @plugin_entry(
        id="set_launch_invitation",
        name="设置开游戏邀请",
        input_schema={
            "type": "object",
            "properties": {"enabled": {"type": "boolean"}},
            "required": ["enabled"],
            "additionalProperties": False,
        },
        persist=False,
        timeout=6,
    )
    async def set_launch_invitation(self, enabled: bool, **_):
        return await self.session.set_launch_invitation(enabled)

    @ui.action(label="切换陪玩人设", refresh_context=True)
    @plugin_entry(
        id="set_companion_persona",
        name="切换陪玩人设",
        input_schema={
            "type": "object",
            "properties": {"persona": PERSONA_PARAMETER},
            "required": ["persona"],
            "additionalProperties": False,
        },
        persist=False,
        timeout=6,
    )
    async def set_companion_persona(self, persona: str, **_):
        result = await self.session.companion(action="persona", persona=persona)
        return Ok(result) if result["status"] == "ok" else Err(SdkError(result["message"]))

    @ui.action(id=INVITE_ACTION, label="回应金铲铲邀请", refresh_context=True)
    @plugin_entry(
        id=INVITE_ACTION,
        name="回应金铲铲邀请",
        input_schema={
            "type": "object",
            "properties": {
                "token": {"type": "string", "minLength": 24, "maxLength": 24},
                "decision": {"type": "string", "enum": list(INVITE_DECISIONS)},
            },
            "required": ["token", "decision"],
            "additionalProperties": False,
        },
        persist=False,
        timeout=5,
    )
    async def answer_launch_invitation(self, token: str, decision: str, **_):
        return await answer_launch_invitation(self.session, token, decision)
