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
    tr,
    ui,
)

from .coach import MatchCoach
from .companion import CompanionSession
from .desktop_input import GameInputMonitor
from .equipment import REQUEST_SCHEMA as EQUIPMENT_REQUEST_SCHEMA
from .game_chat import CHAT_MODE_PARAMETER
from .invitation import INVITE_ACTION, INVITE_DECISIONS, answer_launch_invitation
from .observation import BoardObservation
from .personas import PERSONA_PARAMETER
from .reactions import OUTCOME_PARAMETER
from .reference_queries import ReferenceQueries
from .tactics import LINEUP_MODES, SEARCH_CATEGORIES, TacticsPanel
from .tool_registration import register_tools

PANEL_ACTIONS = ("start", "look", "watch", "quiet", "stop", "new_match", "resume_match", "restore_mouse", "pass_mouse")


@neko_plugin
class YuiJccCompanion(NekoPluginBase):
    def __init__(self, ctx):
        super().__init__(ctx)
        self.session = CompanionSession(self)
        self.references = ReferenceQueries(self.session)
        self.match_coach = MatchCoach(self.session, self.references, self.logger)
        self.tactics = TacticsPanel(self.session, self.references)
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
        self.session.game_chat.close(self.session.role)
        await self.game_input.stop()
        with self.session.lock:
            self.session.set_mode("idle")
            self.session.reset_match()
        return Ok({"status": "stopped"})

    @timer_interval(id="observe_board", seconds=2)
    async def observe_board(self, **_):
        await self.observation.observe_board()

    @timer_interval(id="detect_game_chat", seconds=2)
    async def detect_game_chat(self, **_):
        await self.session.game_chat.refresh(self.session.role)

    @timer_interval(id="refresh_equipment_catalogue", seconds=15)
    async def refresh_equipment_catalogue(self, **_):
        await self.references.catalogue.tables(("equipurl",))
        await self.tactics.refresh_equipment()

    @ui.context(id="companion_state")
    async def companion_state(self):
        status = await self.session.companion(action="status")
        status["catalogue"] = self.references.catalogue.season_status()
        status["equipment_catalogue"] = self.references.catalogue.resource_status("equipurl")
        return status

    @ui.context(id="tactics_state")
    async def tactics_state(self):
        return self.tactics.state()

    @ui.action(label=tr("tactics.lineups", default="Lineups"), refresh_context=True)
    @plugin_entry(
        id="tactics_lineups",
        input_schema={
            "type": "object",
            "properties": {
                "mode": {"type": "string", "enum": list(LINEUP_MODES)},
                "query": {"type": "string", "maxLength": 30},
            },
            "required": ["mode"],
            "additionalProperties": False,
        },
        persist=False,
        timeout=14,
    )
    async def tactics_lineups(self, mode: str, query: str = "", **_):
        if mode not in LINEUP_MODES:
            return Err(SdkError("请选择按本局推荐、按主C或羁绊找，或浏览攻略。"))
        result = await self.tactics.load_lineups(mode, query)
        if result["status"] == "query_required":
            return Err(SdkError("请输入想玩的主C、羁绊或阵容名。"))
        return Ok(result)

    @ui.action(label=tr("tactics.pickLineup", default="Set target lineup"), refresh_context=True)
    @plugin_entry(
        id="tactics_pick_lineup",
        input_schema={
            "type": "object",
            "properties": {"lineup_id": {"type": "string", "maxLength": 40}},
            "additionalProperties": False,
        },
        persist=False,
        timeout=5,
    )
    async def tactics_pick_lineup(self, lineup_id: str = "", **_):
        if not lineup_id:
            return Ok(self.tactics.clear_target())
        result = self.tactics.pick_lineup(lineup_id)
        if result["status"] != "ok":
            return Err(SdkError("这套阵容已经不在列表里了，请重新查一次。"))
        return Ok(result)

    @ui.action(label=tr("tactics.askLineup", default="Ask about this lineup"), refresh_context=True)
    @plugin_entry(
        id="tactics_ask_lineup",
        input_schema={
            "type": "object",
            "properties": {
                "lineup_id": {"type": "string", "maxLength": 40},
                "question": {"type": "string", "maxLength": 80},
            },
            "additionalProperties": False,
        },
        persist=False,
        timeout=5,
    )
    async def tactics_ask_lineup(self, lineup_id: str = "", question: str = "", **_):
        result = self.tactics.ask_about_lineup(lineup_id, question)
        if result["status"] == "not_found":
            return Err(SdkError("先查出或选定一套阵容，再来问。"))
        if result["status"] != "ok":
            return Err(SdkError("这次没有把问题送到角色聊天，可以稍后再试。"))
        return Ok(result)

    @ui.action(label=tr("tactics.videos", default="Bilibili videos"), refresh_context=True)
    @plugin_entry(
        id="tactics_videos",
        input_schema={
            "type": "object",
            "properties": {"query": {"type": "string", "minLength": 1, "maxLength": 40}},
            "required": ["query"],
            "additionalProperties": False,
        },
        persist=False,
        timeout=14,
    )
    async def tactics_videos(self, query: str, **_):
        if not isinstance(query, str) or not query.strip():
            return Err(SdkError("请输入要找的阵容、弈子或问题。"))
        return Ok(await self.tactics.search_videos(query))

    @ui.action(label=tr("tactics.matchup", default="Matchups and builds"), refresh_context=True)
    @plugin_entry(
        id="tactics_matchup",
        input_schema={"type": "object", "additionalProperties": False},
        persist=False,
        timeout=14,
    )
    async def tactics_matchup(self, **_):
        result = await self.tactics.load_matchup()
        if result["status"] == "match_confirmation":
            return Err(SdkError("请先确认已经开了新一局，还是继续刚才那局。"))
        return Ok(result)

    @ui.action(label=tr("tactics.equipment", default="Equipment fit"), refresh_context=True)
    @plugin_entry(
        id="tactics_equipment",
        input_schema={
            "type": "object",
            "properties": {
                key: EQUIPMENT_REQUEST_SCHEMA["properties"][key] for key in ("champion", "form", "options")
            },
            "additionalProperties": False,
        },
        persist=False,
        timeout=14,
    )
    async def tactics_equipment(self, champion: str = "", form: str = "", options: list | None = None, **_):
        result = await self.tactics.load_equipment({"champion": champion, "form": form, "options": options})
        if result["status"] == "match_confirmation":
            return Err(SdkError("请先确认已经开了新一局，还是继续刚才那局。"))
        return Ok(result)

    @ui.action(label=tr("tactics.search", default="Search the catalogue"), refresh_context=True)
    @plugin_entry(
        id="tactics_search",
        input_schema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "minLength": 1, "maxLength": 60},
                "category": {"type": "string", "enum": list(SEARCH_CATEGORIES)},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
        persist=False,
        timeout=14,
    )
    async def tactics_search(self, query: str, category: str = "auto", **_):
        if not isinstance(query, str) or not query.strip():
            return Err(SdkError("请输入要查的弈子、羁绊、装备或强化名称。"))
        return Ok(await self.tactics.search_catalogue(query, category))

    @ui.action(label=tr("tactics.refreshCatalogue", default="Refresh catalogue"), refresh_context=True)
    @plugin_entry(
        id="tactics_refresh_catalogue",
        input_schema={"type": "object", "additionalProperties": False},
        persist=False,
        timeout=14,
    )
    async def tactics_refresh_catalogue(self, **_):
        result = await self.tactics.refresh_catalogue()
        if result["status"] == "too_soon":
            return Err(SdkError("刚刚刷新过官网资料，请半分钟后再试。"))
        return Ok(result)

    @ui.action(label=tr("tactics.report", default="Report outcome"), refresh_context=True)
    @plugin_entry(
        id="tactics_reaction",
        input_schema={
            "type": "object",
            "properties": {"outcome": OUTCOME_PARAMETER},
            "required": ["outcome"],
            "additionalProperties": False,
        },
        persist=False,
        timeout=5,
    )
    async def tactics_reaction(self, outcome: str, **_):
        result = await self.session.companion(action="reaction", outcome=outcome)
        if result["status"] != "ok":
            return Err(SdkError(result["message"]))
        submitted = self.tactics.ask_for_reaction()
        return Ok({"reaction": result["reaction"], "response_submitted": submitted})

    @ui.action(label=tr("tactics.ask", default="Ask the companion to react"), refresh_context=True)
    @plugin_entry(id="tactics_ask_reaction", input_schema={"type": "object", "additionalProperties": False}, persist=False, timeout=5)
    async def tactics_ask_reaction(self, **_):
        if not self.tactics.ask_for_reaction():
            return Err(SdkError("这次没有把结果送到角色聊天，可以稍后再试。"))
        return Ok({"submitted": True})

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

    @ui.action(label=tr("gameChat.title", default="Chat mode"), refresh_context=True)
    @plugin_entry(
        id="set_game_chat_mode",
        input_schema={
            "type": "object",
            "properties": {"game_mode": CHAT_MODE_PARAMETER},
            "required": ["game_mode"],
            "additionalProperties": False,
        },
        persist=False,
        timeout=6,
    )
    async def set_game_chat_mode(self, game_mode: str, **_):
        result = await self.session.change_game_chat_mode(game_mode)
        return Ok(result) if result["status"] == "ok" else Err(SdkError(result["message"]))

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
