"""Track a game launch across the lobby, board, and foreground changes."""

from __future__ import annotations

import sys
import time
from dataclasses import dataclass
from secrets import token_hex
from typing import TYPE_CHECKING

from plugin.sdk.plugin import ChatCard, Err, Ok, SdkError

from .capture import Window, Windows, game_window_executable, is_pc_launcher, windows_api
from .look_feedback import VISION_NOTICE

if TYPE_CHECKING:
    from plugin.sdk.plugin import NekoPluginBase

    from .companion import CompanionSession

CARD_RETRY_SECONDS = 10
INVITE_ACTION = "answer_launch_invitation"
INVITE_DECISIONS = ("watch", "accept", "skip")
FOREGROUND_SECONDS = 1.5
HANDOFF_SECONDS = 20.0
INVITATION_TEXT = "要一起玩金铲铲吗？"
MATCH_CHANGE_TEXT = "检测到新的金铲铲游戏窗口。可以在陪伴面板选择「新一局」或「继续本局」。"
INVITATION_HTML = f"""
<strong>要一起玩金铲铲吗？</strong>
<p>{VISION_NOTICE}</p>
<div class="choices">
  <button type="button" data-neko-action="watch">边看边聊</button>
  <button type="button" data-neko-action="accept">安静陪聊</button>
  <button type="button" data-neko-action="skip">这次跳过</button>
</div>
"""
INVITATION_CSS = """
.choices { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 8px; }
button { color: inherit; font: inherit; background: transparent; border: 1px solid currentColor;
         border-radius: 8px; padding: 5px 12px; cursor: pointer; }
button[data-neko-action="watch"] { color: white; background: #5550a3; border-color: #5550a3; }
button:focus-visible { outline: 2px solid currentColor; outline-offset: 2px; }
"""


class GameLaunch:
    def __init__(self):
        self.number = 0
        self.is_open = False
        self._windows: dict[Window, bool] = {}
        self._missing_since: float | None = None
        self._foreground: Window | None = None
        self._foreground_since = 0.0
        self._board_pid: int | None = None

    @property
    def tracking(self) -> bool:
        return bool(self._windows)

    @property
    def board_pid(self) -> int | None:
        return self._board_pid

    def poll(self, api: Windows, configured_path: str, now: float, *, enabled: bool) -> bool:
        foreground = api.foreground() if enabled else None
        executable = game_window_executable(api, foreground, configured_path) if foreground else ""
        windows: dict[Window, bool] = {}
        if executable or self.tracking:
            for window in api.visible_windows():
                path = executable if window == foreground else game_window_executable(api, window, configured_path)
                if path:
                    windows[window] = not is_pc_launcher(path)

        verified_foreground = foreground if executable and api.foreground() == foreground else None
        if verified_foreground:
            windows[verified_foreground] = not is_pc_launcher(executable)
        self._update_windows(api, windows, now)
        boards = {window.process_id for window, is_board in windows.items() if is_board}
        if verified_foreground and verified_foreground.process_id in boards:
            self._board_pid = verified_foreground.process_id
        elif len(boards) == 1:
            self._board_pid = next(iter(boards))
        elif self._board_pid not in boards:
            self._board_pid = None

        if verified_foreground is None:
            self._foreground = None
            return False
        if verified_foreground != self._foreground:
            self._foreground = verified_foreground
            self._foreground_since = now
            return False
        return now - self._foreground_since >= FOREGROUND_SECONDS

    def _update_windows(self, api: Windows, windows: dict[Window, bool], now: float) -> None:
        self.is_open = bool(windows)
        if self._missing_since is not None and now - self._missing_since >= HANDOFF_SECONDS:
            # A hidden window can still belong to the same launch after the handoff grace period.
            self._windows = {window: kind for window, kind in self._windows.items() if api.window(window.handle) == window}
            if not self._windows:
                self._missing_since = None
        if not windows:
            if self.tracking and self._missing_since is None:
                self._missing_since = now
            return

        previous_pids = {window.process_id for window in self._windows}
        same_process = any(window.process_id in previous_pids for window in windows)
        # The lobby and the board can replace one another between samples.
        handoff = self.tracking and set(self._windows.values()).isdisjoint(windows.values())
        if not (same_process or handoff):
            self.number += 1
            self._foreground = None
            self._board_pid = None
        self._windows = windows
        self._missing_since = None


@dataclass
class LaunchInvitation:
    token: str
    launch: int
    card: ChatCard | None = None
    resolution: str = ""
    card_retry_at: float = 0.0
    # Set while create_card is awaited, so an overlapping check cannot post a second card.
    card_pending: bool = False


async def answer_launch_invitation(session: CompanionSession, token: str, decision: str):
    with session.lock:
        invitation = session.invitation
        if (
            not session.invite_on_launch or session.mode != "idle" or session.pending_look is not None
            or session.match_needs_confirmation
            or invitation is None or invitation.token != token or invitation.resolution
            or decision not in INVITE_DECISIONS
        ):
            return Ok({"message": "这张邀请已结束。"})
        now = time.monotonic()
        try:
            session.launch.poll(windows_api(), session.game_executable, now, enabled=False)
        except OSError:
            return Ok({"message": "暂时读不到游戏窗口，请稍后再点一次。"})
        if invitation.launch != session.launch.number or not session.launch.tracking:
            invitation.resolution = "这次游戏邀请已结束。"
            return Ok({"message": invitation.resolution})
        if not session.launch.is_open:
            return Ok({"message": "游戏窗口正在切换。等窗口出现后可以再点一次。"})
        if decision == "skip":
            message = "这次先跳过。想一起玩时，随时喊我。"
            session.mark_launch_handled(message)
            return Ok({"message": message})
        if decision == "watch":
            result = session.start_watching(now, new_match=True)
            if "mode" not in result:
                return Err(SdkError(result["message"]))
            invitation.resolution = result["message"]
        else:
            session.start_quiet(new_match=True)
            invitation.resolution = "安静陪聊已开启。想聊这局，随时喊我。"
        return Ok({"message": invitation.resolution})


async def check_launch_invitation(host: NekoPluginBase, session: CompanionSession, now: float):
    if sys.platform != "win32" or session.path_error:
        return
    finished = None
    with session.lock:
        enabled = session.invite_on_launch or session.mode != "idle"
        ready = session.launch.poll(windows_api(), session.game_executable, now, enabled=enabled)
        match_changed = session.observe_launch() and session.invite_on_launch
        invitation = session.invitation
        if invitation and (invitation.launch != session.launch.number or not session.launch.tracking):
            invitation.resolution = invitation.resolution or "这次游戏邀请已结束。"
        if session.mode != "idle" or session.pending_look is not None or session.match_needs_confirmation:
            session.mark_launch_handled("陪伴已开启。")
        if invitation and invitation.resolution:
            finished = invitation
            invitation = None
            session.invitation = None
        if ready and session.invite_on_launch and invitation is None and session.handled_launch != session.launch.number:
            invitation = LaunchInvitation(token_hex(12), session.launch.number)
            session.invitation = invitation
            session.handled_launch = invitation.launch
        offer = (
            invitation if ready and invitation and invitation.card is None and not invitation.card_pending
            and now >= invitation.card_retry_at else None
        )
        if offer is not None:
            offer.card_pending = True

    if match_changed:
        try:
            host.push_message(
                source=host.plugin_id,
                target_lanlan=session.role,
                visibility=["chat", "hud"],
                ai_behavior="blind",
                parts=[{"type": "text", "text": MATCH_CHANGE_TEXT}],
                coalesce_key="jcc-match-change",
            )
        except Exception as error:
            host.logger.warning(f"金铲铲换局提示未提交（{type(error).__name__}）")
    if finished and finished.card:
        try:
            await finished.card.update(
                html=f"<p>{finished.resolution}</p>", summary=finished.resolution, actions={},
            )
        except Exception as error:
            host.logger.warning(f"金铲铲邀请卡片未更新（{type(error).__name__}）")
    if offer is None:
        return
    with session.lock:
        if offer.resolution:
            offer.card_pending = False
            return

    try:
        card = await host.ctx.create_card(
            target_lanlan=session.role,
            summary=INVITATION_TEXT,
            html=INVITATION_HTML,
            css=INVITATION_CSS,
            actions={
                decision: {"entry": INVITE_ACTION, "args": {"token": offer.token, "decision": decision}}
                for decision in INVITE_DECISIONS
            },
        )
    except BaseException as error:
        with session.lock:
            offer.card_retry_at = time.monotonic() + CARD_RETRY_SECONDS
            offer.card_pending = False
        if not isinstance(error, Exception):
            raise
        host.logger.warning(f"金铲铲邀请未提交（{type(error).__name__}）")
        return

    with session.lock:
        offer.card = card
        offer.card_pending = False
        if offer.resolution:
            return
        try:
            host.push_message(
                source=host.plugin_id,
                target_lanlan=session.role,
                visibility=["hud"],
                ai_behavior="blind",
                parts=[{"type": "text", "text": INVITATION_TEXT + "可以在角色聊天或陪伴面板里回应。"}],
                coalesce_key="jcc-launch-invitation",
            )
        except Exception as error:
            host.logger.warning(f"金铲铲邀请提示未提交（{type(error).__name__}）")
    host.logger.info("金铲铲陪伴邀请已提交给角色聊天")
