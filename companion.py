"""Own the active companion session and its shared state."""

from __future__ import annotations

import asyncio
import ntpath
import sys
import time
from dataclasses import dataclass
from threading import Lock
from typing import TYPE_CHECKING

from plugin.sdk.plugin import Err, Ok, SdkError

from .capture import normalize_executable
from .game_chat import CHAT_GAME_SETTING, CHAT_MODE_SETTING, CHAT_MODES, GameChat
from .invitation import GameLaunch, LaunchInvitation
from .live_dialogue import LiveDialogue
from .look_feedback import (
    LOOK_ACK_SECONDS,
    LOOK_CONFIRM_SECONDS,
    LOOK_FAILED,
    LOOK_TEXT,
    LOOK_WINDOW_SECONDS,
    VISION_NOTICE,
    LookStatus,
)
from .match_input import clean_round
from .match_state import MatchContext
from .personas import DEFAULT_PERSONA, PERSONAS, Persona
from .prompts import (
    LIVE_REPLY_GUIDE,
    PERSONA_CHANGED_GUIDE,
    PERSONA_REPLY_GUIDE,
    QUIET_REPLY_GUIDE,
    REVIEW_GUIDE,
    ROLE_GUIDE,
)
from .reactions import MATCH_OUTCOMES, OUTCOMES, REACTION_GUIDE, MatchReaction

if TYPE_CHECKING:
    from plugin.sdk.plugin import NekoPluginBase

WATCH_DURATION_SECONDS = 90 * 60
INVITE_SETTING = "companion.invite_on_launch"
PERSONA_SETTING = "companion.persona"


@dataclass
class LookRequest:
    question: str
    expires_at: float
    status: LookStatus = LookStatus.WINDOW


@dataclass
class ScreenObservation:
    token: str
    observed_at: float
    requested: bool = False
    screen: dict | None = None
    match_round: str | None = None


class CompanionSession:
    def __init__(self, host: NekoPluginBase):
        self.host = host
        self.role = "YUI"
        self.persona_id = DEFAULT_PERSONA
        self.watch_interval = 90
        self.game_executable = ""
        self.path_error = False
        # Shared by chat tools, the observation timer, and the Windows mouse monitor.
        self.lock = Lock()
        self.mode = "idle"
        self.pending_look: LookRequest | None = None
        self.look_result: LookStatus | None = None
        self.look_confirmation: tuple[str, float] | None = None
        self.look_ack_deadline = 0.0
        self.vision_acknowledged = False
        self.watch_until = 0.0
        self.next_watch = 0.0
        self.last_frame: bytes | None = None
        self.watch_revision = 0
        self.capturing = False
        self.match = MatchContext()
        self.match_generation = 0
        self.match_revision = 0
        self.screen_observation: ScreenObservation | None = None
        self.match_launch = 0
        self.match_board_pid: int | None = None
        self.match_needs_confirmation = False
        self.match_confirmation_round: str | None = None
        self.waiting_for_board = False
        self.reaction: MatchReaction | None = None
        self.input_enabled = True
        self.input_game_pid: int | None = None
        self.input_issue = ""
        self.input_notice_pids: set[int] = set()
        self.input_notice_retry_at = 0.0
        self.invite_on_launch = True
        self.game_chat = GameChat(host)
        self.live = LiveDialogue()
        self._settings_lock = asyncio.Lock()
        self.launch = GameLaunch()
        self.handled_launch = 0
        self.invitation: LaunchInvitation | None = None

    async def load_settings(self):
        config = await self.host.config.dump()
        settings = config.get("companion")
        if isinstance(settings, dict):
            self.game_chat.configure(settings)
            self.invite_on_launch = settings.get("invite_on_launch") is not False
            persona = settings.get("persona")
            if isinstance(persona, str) and persona in PERSONAS:
                self.persona_id = persona
            role = settings.get("role_name")
            if isinstance(role, str) and role.strip():
                self.role = role.strip()
            interval = settings.get("watch_interval_seconds")
            if type(interval) is int:
                self.watch_interval = max(45, min(300, interval))
            path = settings.get("game_executable")
            if isinstance(path, str) and path.strip():
                self.game_executable = normalize_executable(path)
                drive, tail = ntpath.splitdrive(self.game_executable)
                if not (drive and tail.startswith("\\") and tail.endswith(".exe")):
                    self.path_error = True

    def reply_guide(self, *, live: bool = False, persona: Persona | None = None) -> str:
        guide = ROLE_GUIDE + (LIVE_REPLY_GUIDE if live else "")
        guide += self.game_chat.reply_guidance()
        if persona is None:
            persona = PERSONAS[self.persona_id]
        if persona.guidance:
            guide += PERSONA_REPLY_GUIDE.format(label=persona.label, guidance=persona.guidance)
        return guide

    def set_mode(self, mode: str):
        if mode == "idle":
            self.input_enabled = False
        else:
            self.mark_launch_handled("陪伴已开启。")
            if self.mode == "idle":
                self.input_enabled = True
        self.mode = mode
        self.clear_observation()
        self.last_frame = None
        self.watch_until = 0.0
        self.next_watch = 0.0

    def clear_observation(self):
        self.watch_revision += 1
        self.pending_look = None
        self.look_confirmation = None
        self.look_result = None
        self.look_ack_deadline = 0.0
        self.screen_observation = None

    def reset_match(self):
        self.match.clear()
        self.match_generation += 1
        self.match_revision += 1
        self.confirm_match()
        self.reaction = None
        self.input_notice_pids.clear()
        self.input_notice_retry_at = 0.0

    def confirm_match(self):
        self.match_launch = self.launch.number if self.launch.is_open else 0
        self.match_board_pid = self.launch.board_pid
        self.waiting_for_board = False
        self.clear_match_confirmation()

    def clear_match_confirmation(self):
        self.match_needs_confirmation = False
        self.match_confirmation_round = None

    def require_match_confirmation(self, *, reported_round: str | None = None):
        if not self.match_needs_confirmation:
            self.match_needs_confirmation = True
            self.match_confirmation_round = reported_round
            self.clear_observation()
            if reported_round is None:
                self.waiting_for_board = False
                self.last_frame = None
                self.next_watch = 0.0
            self.match_generation += 1
            self.match_revision += 1

    def observe_launch(self) -> bool:
        if self.mode == "idle" or self.match_needs_confirmation:
            return False
        if not self.match_launch:
            if self.launch.is_open:
                self.confirm_match()
            return False
        board_pid = self.launch.board_pid
        new_launch = self.launch.is_open and self.launch.number != self.match_launch
        new_board = board_pid is not None and self.match_board_pid not in (None, board_pid)
        if new_launch or new_board:
            self.require_match_confirmation()
            return True
        if board_pid is not None:
            self.match_board_pid = board_pid
            self.waiting_for_board = False
        elif self.match_board_pid is not None and not self.waiting_for_board:
            self.waiting_for_board = True
            # Expire the old image and any upload underway. A pending look can still use the returning board.
            self.watch_revision += 1
            self.screen_observation = None
            self.last_frame = None
            if self.look_result in (LookStatus.SENT, LookStatus.READ, LookStatus.ACK_TIMEOUT):
                self.look_result = None
                self.look_ack_deadline = 0.0
        return False

    def start_quiet(self, *, new_match: bool) -> dict:
        if new_match:
            self.reset_match()
        self.set_mode("quiet")
        return {
            "mode": self.mode,
            "message": PERSONAS[self.persona_id].welcome,
            "answer_guide": self.reply_guide() + QUIET_REPLY_GUIDE,
        }

    def start_watching(self, now: float, *, new_match: bool = False) -> dict:
        if problem := self._capture_problem():
            return {"message": problem}
        if self.mode != "watching" or new_match:
            if new_match:
                self.reset_match()
            self.set_mode("watching")
            self.watch_until = now + WATCH_DURATION_SECONDS
        message = f"边看边聊已开启。切回游戏后我会看一眼，有变化时两次点评至少间隔 {self.watch_interval} 秒。"
        if not self.vision_acknowledged:
            self.vision_acknowledged = True
            message += VISION_NOTICE
        return {"mode": self.mode, "message": message}

    def request_look(self, details: str, now: float, *, from_panel: bool, confirmed: bool) -> dict:
        if problem := self._capture_problem():
            return {"message": problem}
        if self.match_needs_confirmation:
            return {"message": "请先确认已经开了新一局，还是继续刚才那局。"}
        if not self.vision_acknowledged and not from_panel:
            if not (confirmed and self.look_confirmation and now < self.look_confirmation[1]):
                self.look_confirmation = (details, now + LOOK_CONFIRM_SECONDS)
                return {
                    "status": "vision_confirmation",
                    "message": VISION_NOTICE + " 确认后我再看这一张。",
                    "answer_guide": "把截图去向告诉玩家并等明确同意。玩家确认后再次调用 look 并传 confirm_vision=true。",
                }
            details = details or self.look_confirmation[0]
        self.vision_acknowledged = True
        self.mark_launch_handled("已开始处理看图请求。")
        self.clear_observation()
        self.pending_look = LookRequest(details, now + LOOK_WINDOW_SECONDS)
        self.host.logger.info("金铲铲看图收到主动请求")
        return {"status": "waiting_for_window", "message": "切回游戏，我抓到画面就回答你。"}

    def mark_look_sent(self, now: float):
        self.look_result = LookStatus.SENT
        self.look_ack_deadline = now + LOOK_ACK_SECONDS

    def mark_look_read(self, observation: ScreenObservation):
        if observation.requested and self.look_result in (LookStatus.SENT, LookStatus.ACK_TIMEOUT):
            self.look_result = LookStatus.READ

    def _capture_problem(self) -> str:
        if sys.platform != "win32":
            return "棋盘截图需要在 Windows 上运行猫娘计划。可以继续文字陪聊。"
        if self.path_error:
            return "请在插件设置填写游戏程序的 .exe 完整路径，或清空该设置后重启插件。"
        return ""

    def expire_watch(self, now: float):
        if self.mode == "watching" and now >= self.watch_until:
            self.mode = "quiet"
            self.last_frame = None
            if self.screen_observation and not self.screen_observation.requested:
                self.screen_observation = None

    def mark_launch_handled(self, message: str):
        self.handled_launch = self.launch.number
        if self.invitation and not self.invitation.resolution:
            self.invitation.resolution = message

    async def set_launch_invitation(self, enabled: bool):
        if type(enabled) is not bool:
            return Err(SdkError("请选择开启或关闭邀请。"))
        async with self._settings_lock:
            try:
                await self.host.config.set(INVITE_SETTING, enabled, timeout=3.0)
            except SdkError:
                return Err(SdkError("这次没能保存邀请设置，请再试一次。"))
            with self.lock:
                self.invite_on_launch = enabled
                if not enabled and self.invitation and not self.invitation.resolution:
                    self.mark_launch_handled("已关闭开游戏邀请。")
        return Ok({"invite_on_launch": enabled})

    async def _change_persona(self, persona: str) -> dict:
        if not isinstance(persona, str) or persona not in PERSONAS:
            labels = "、".join(choice.label for choice in PERSONAS.values())
            return {"status": "invalid_persona", "message": f"可以选{labels}。"}
        async with self._settings_lock:
            if persona != self.persona_id:
                try:
                    await self.host.config.set(PERSONA_SETTING, persona, timeout=3.0)
                except SdkError:
                    return {"status": "save_failed", "message": "这次没能保存陪玩人设，请再试一次。"}
                with self.lock:
                    self.persona_id = persona
            label = PERSONAS[persona].label
            return {
                "status": "ok",
                "persona": persona,
                "message": f"陪玩已切换为「{label}」。",
                "answer_guide": self.reply_guide() + PERSONA_CHANGED_GUIDE,
            }

    async def change_game_chat_mode(self, preference: str, game: str = "") -> dict:
        if preference not in CHAT_MODES:
            return {"status": "invalid_game_mode", "message": "请选择自动、游戏或日常。"}
        profile = self.game_chat.resolve_game(game) if preference == "game" else None
        async with self._settings_lock:
            try:
                if preference != self.game_chat.preference:
                    await self.host.config.set(CHAT_MODE_SETTING, preference, timeout=3.0)
                if profile is not None and profile != self.game_chat.manual_game:
                    await self.host.config.set(CHAT_GAME_SETTING, profile.name, timeout=3.0)
            except SdkError:
                return {"status": "save_failed", "message": "这次没能保存聊天模式，请再试一次。"}
            return {"status": "ok", **self.game_chat.select(preference, self.role, profile)}

    def pause_for_game_exit(self) -> str:
        """Stop screenshots after 金铲铲之战 closes; keep the match record for a relaunch."""
        with self.lock:
            if self.mode != "watching":
                return ""
            self.mode = "quiet"
            self.clear_observation()
            self.last_frame = None
            self.watch_until = 0.0
            self.next_watch = 0.0
        return "金铲铲已关闭，先停下看图，本局记录还在。重新打开后说「继续本局」或「开新一局」就能接着聊。"

    async def companion(self, *, action: str, details: str = "", round: str | None = None, outcome: str | None = None,
                        review_topic: str = "", persona: str = "", confirm_vision: bool = False,
                        from_panel: bool = False, game_mode: str = "", game: str = "", **_):
        if action == "persona":
            return await self._change_persona(persona)
        if action == "game_mode":
            return await self.change_game_chat_mode(game_mode, game)
        now = time.monotonic()
        details = details.strip()[:240] if isinstance(details, str) else ""

        with self.lock:
            self.expire_watch(now)
            if self.match_needs_confirmation and action in ("start", "watch"):
                return {"mode": self.mode, "message": "请先确认是继续本局，还是新开一局。"}
            if action == "start":
                if self.mode != "idle":
                    return {"mode": self.mode, "message": "陪伴已经开启。"}
                return self.start_quiet(new_match=True)
            if action == "new_match":
                if self.mode == "watching":
                    return self.start_watching(now, new_match=True)
                return self.start_quiet(new_match=True)
            if action == "resume_match":
                if self.match_confirmation_round is not None:
                    self.clear_match_confirmation()
                elif self.match_needs_confirmation:
                    self.confirm_match()
                if self.waiting_for_board:
                    return {"mode": self.mode, "message": "本局记录还在，等棋盘窗口回来就能继续。"}
                return {"mode": self.mode, "message": "已继续刚才这局，记录还在。"}
            if action in ("restore_mouse", "pass_mouse"):
                self.input_enabled = action == "pass_mouse"
                if self.input_enabled:
                    self.input_notice_pids.clear()
                    self.input_notice_retry_at = 0.0
                return {"mode": self.mode, "mouse_assist": self.input_enabled}
            if action == "quiet":
                return self.start_quiet(new_match=False)
            if action == "watch":
                return self.start_watching(now, new_match=from_panel and self.mode == "idle")
            if action == "look":
                return self.request_look(details, now, from_panel=from_panel, confirmed=confirm_vision is True)
            if action == "reaction":
                if outcome not in OUTCOMES:
                    return {"status": "invalid_outcome", "message": "请确认是刚打完一轮，还是已经打完整局。"}
                if self.match_needs_confirmation:
                    return {"status": "match_confirmation", "message": "请先确认是继续本局，还是新开一局。"}
                match_round = self.match.view(now)[0].get("round") if outcome not in MATCH_OUTCOMES else None
                self.reaction = MatchReaction(outcome, self.persona_id, match_round)
                return {
                    "status": "ok", "reaction": self.reaction.view(),
                    "answer_guide": self.reply_guide(live=True) + REACTION_GUIDE,
                }
            if action == "review":
                match_round = clean_round(round)
                if round is not None and match_round is None:
                    return {"status": "invalid_round", "question": "你想回看哪个回合？可以说 4-2。"}
                topic = review_topic if review_topic in ("augment", "equipment") else ""
                records = self.match.review.entries(match_round, topic)
                return {
                    "mode": self.mode,
                    "status": "ok" if records else "no_review",
                    "key_rounds": records[-1:] if topic else records[-2:],
                    "message": "" if records else "这局暂时没有对应的回合记录。",
                    "answer_guide": self.reply_guide() + REVIEW_GUIDE,
                }
            if action in ("finish", "stop"):
                if action == "finish" and outcome is not None and outcome not in MATCH_OUTCOMES:
                    return {"status": "invalid_outcome", "message": "结束本局时请选择整局结果，也可以省略结果。"}
                facts, _ = self.match.view(now)
                review = self.match.review.entries() if action == "finish" else []
                reaction = self.reaction
                self.mark_launch_handled("这次陪伴已结束。")
                self.reset_match()
                self.set_mode("idle")
                if action == "finish":
                    if outcome is not None:
                        self.reaction = MatchReaction(outcome, self.persona_id)
                    elif reaction and reaction.outcome in MATCH_OUTCOMES:
                        self.reaction = reaction
                    return {
                        "mode": self.mode,
                        "player_report": details,
                        "last_reported_board": facts,
                        "key_rounds": review,
                        "message": "本局陪伴已结束。从关键回合记录里挑一两轮复盘。",
                        "answer_guide": self.reply_guide() + (REACTION_GUIDE if self.reaction else "") + REVIEW_GUIDE,
                        **({"reaction": self.reaction.view()} if self.reaction else {}),
                    }
                return {"mode": self.mode, "message": "金铲铲陪伴已结束。"}
            if action == "status":
                pending = self.pending_look if self.pending_look and now < self.pending_look.expires_at else None
                match_facts, _ = self.match.view(now)
                if self.look_result == LookStatus.SENT and now >= self.look_ack_deadline:
                    self.look_result = LookStatus.ACK_TIMEOUT
                result = {
                    "mode": self.mode,
                    "look_pending": pending is not None,
                    "role": self.role,
                    "persona": self.persona_id,
                    "persona_name": PERSONAS[self.persona_id].label,
                    "persona_choices": [persona.label for persona in PERSONAS.values()],
                    "personas": [
                        {"id": key, "label": persona.label, "approach": persona.approach, "preview": persona.preview}
                        for key, persona in PERSONAS.items()
                    ],
                    "invite_on_launch": self.invite_on_launch,
                    "game_chat": self.game_chat.view(),
                    "live": self.live.view(now),
                    "vision_acknowledged": self.vision_acknowledged,
                    "match_needs_confirmation": self.match_needs_confirmation,
                    "match_confirmation_round": self.match_confirmation_round,
                    "waiting_for_board": self.waiting_for_board,
                    "mouse_assist": self.input_enabled,
                    "game_detected": self.launch.is_open,
                    "board_window_available": self.launch.board_pid is not None,
                    "match_facts": {
                        key: match_facts[key]
                        for key in ("round", "health", "gold", "level")
                        if key in match_facts and not self.match_needs_confirmation
                    },
                }
                invitation = self.invitation
                if (
                    self.mode == "idle" and pending is None and self.invite_on_launch and self.launch.is_open
                    and not self.match_needs_confirmation
                    and invitation and not invitation.resolution and invitation.launch == self.launch.number
                ):
                    result["launch_invitation"] = invitation.token
                if self.input_game_pid is not None and self.input_enabled:
                    result["mouse_passthrough"] = True
                if self.input_issue:
                    result["mouse_passthrough_issue"] = self.input_issue
                look_status = self.pending_look.status if self.pending_look else self.look_result
                if look_status is not None:
                    failed = pending is None and look_status not in (
                        LookStatus.SENT, LookStatus.READ, LookStatus.ACK_TIMEOUT,
                    )
                    result["look_status"] = look_status.value
                    result["look_failed"] = failed
                    result["look_feedback"] = (LOOK_FAILED if failed else "") + LOOK_TEXT[look_status].format(role=self.role)
                return result

        return {"status": "unknown_action", "message": "请选一种金铲铲陪伴操作。"}
