"""Schedule board screenshots and send observation feedback to the character."""

from __future__ import annotations

import asyncio
import time
from secrets import token_hex
from typing import TYPE_CHECKING

from .capture import CaptureUnavailable, MouseBusy, capture_game, is_current_board_window
from .companion import ScreenObservation
from .invitation import check_launch_invitation
from .look_feedback import LOOK_FAILED, LOOK_TEXT, LookStatus
from .prompts import OBSERVATION_GUIDE

if TYPE_CHECKING:
    from plugin.sdk.plugin import NekoPluginBase

    from .companion import CompanionSession, LookRequest

AUTOMATIC_RETRY_SECONDS = 10
MOUSE_NOTICE = "金铲铲棋盘已放行鼠标，聊天浮窗会退到游戏后面。切出游戏后恢复点按。"


class BoardObservation:
    def __init__(self, host: NekoPluginBase, session: CompanionSession):
        self.host = host
        self.session = session

    def _send_cue(self, text: str, *, image: dict | None = None, automatic: bool = False) -> bool:
        session = self.session
        parts = [{"type": "text", "text": session.reply_guide(live=True) + text}]
        if image is not None:
            parts.append(image)
        result = self.host.push_message(
            source=self.host.plugin_id,
            target_lanlan=session.role,
            visibility=[],
            ai_behavior="respond",
            parts=parts,
            coalesce_key="jcc-watch" if automatic else "jcc-look",
        )
        return result.get("submitted") is True

    def _send_notice(self, text: str, coalesce_key: str) -> bool:
        session = self.session
        try:
            result = self.host.push_message(
                source=self.host.plugin_id,
                target_lanlan=session.role,
                visibility=["chat", "hud"],
                ai_behavior="blind",
                parts=[{"type": "text", "text": text}],
                coalesce_key=coalesce_key,
            )
            if result.get("submitted") is True:
                return True
            self.host.logger.warning("金铲铲状态提示未提交")
        except Exception as error:
            self.host.logger.warning(f"金铲铲状态提示未提交（{type(error).__name__}）")
        return False

    def _still_wanted(self, revision: int, request: LookRequest | None) -> bool:
        session = self.session
        now = time.monotonic()
        session.expire_watch(now)
        if revision != session.watch_revision or session.match_needs_confirmation or session.waiting_for_board:
            return False
        if request is not None:
            return now < request.expires_at
        return session.mode == "watching"

    async def observe_board(self):
        session = self.session
        now = time.monotonic()
        try:
            await check_launch_invitation(self.host, session, now)
        except OSError as error:
            self.host.logger.warning(f"金铲铲窗口检查失败（{type(error).__name__}）")
        now = time.monotonic()
        with session.lock:
            session.expire_watch(now)
            request = session.pending_look
            if (
                session.input_game_pid is not None
                and session.input_game_pid not in session.input_notice_pids
                and now >= session.input_notice_retry_at
                and session.input_enabled
                and not session.waiting_for_board
            ):
                if self._send_notice(MOUSE_NOTICE, "jcc-mouse-passthrough"):
                    session.input_notice_pids.add(session.input_game_pid)
                else:
                    session.input_notice_retry_at = now + AUTOMATIC_RETRY_SECONDS
            if session.capturing or session.path_error or session.match_needs_confirmation:
                return
            if request and request.expires_at <= now:
                session.pending_look = None
                session.look_result = request.status
                self.host.logger.info("金铲铲看图请求到期")
                self._send_notice(LOOK_FAILED + LOOK_TEXT[request.status], "jcc-look-failure")
                return
            if session.waiting_for_board:
                return
            if request is None and (session.mode != "watching" or now < session.next_watch):
                return
            if request is None and session.live.player_recently_spoke(now):
                # Let Yui finish answering the player before an automatic comment starts a new turn.
                session.live.note_deferred()
                session.next_watch = now + AUTOMATIC_RETRY_SECONDS
                return
            revision = session.watch_revision
            session.capturing = True

        try:
            frame = await asyncio.to_thread(capture_game, session.game_executable)
            if frame is None:
                return
            captured_at = time.monotonic()
            with session.lock:
                if not self._still_wanted(revision, request):
                    return
                if session.match_board_pid not in (None, frame.window.process_id):
                    return
                if request is None and session.last_frame:
                    change = sum(abs(a - b) for a, b in zip(frame.fingerprint, session.last_frame))
                    if change < 4 * len(frame.fingerprint):
                        session.next_watch = time.monotonic() + AUTOMATIC_RETRY_SECONDS
                        return

            if not is_current_board_window(frame.window, session.game_executable):
                return
            image = await self.host.ctx.images.upload(frame.jpeg, mime="image/jpeg", timeout=3.0)
            if not is_current_board_window(frame.window, session.game_executable):
                return
            with session.lock:
                if not self._still_wanted(revision, request):
                    return
                observation = ScreenObservation(token_hex(6), captured_at, requested=request is not None)
                prompt = OBSERVATION_GUIDE + f"本次观察编号是 {observation.token}。"
                if request is None:
                    prompt += (
                        "这是边看边聊的一次观察。优先简短回应确认属于玩家的升星、关键变化或结算。"
                        "平稳回合和加载时可以陪聊一句，把操作建议留给玩家发问或确实需要处理的局势。"
                    )
                elif request.question:
                    prompt += f"玩家想确认的棋盘问题是「{request.question}」。请先回答这个问题。"
                else:
                    prompt += "玩家请你看一下这轮，指出画面上最值得关注的一件事。"
                accepted = self._send_cue(prompt, image=image, automatic=request is None)
                if accepted:
                    session.pending_look = None
                    session.last_frame = frame.fingerprint
                    session.next_watch = time.monotonic() + session.watch_interval
                    session.screen_observation = observation
                    if request is not None:
                        session.mark_look_sent(time.monotonic())
                        self.host.logger.info("金铲铲看图已将画面提交给角色会话")
                elif request:
                    request.status = LookStatus.DELIVERY_ERROR
                else:
                    session.next_watch = time.monotonic() + AUTOMATIC_RETRY_SECONDS
        except MouseBusy:
            with session.lock:
                if request and self._still_wanted(revision, request):
                    request.status = LookStatus.MOUSE_BUSY
        except CaptureUnavailable as error:
            with session.lock:
                if self._still_wanted(revision, request):
                    if request:
                        request.status = error.status
                    else:
                        session.next_watch = time.monotonic() + AUTOMATIC_RETRY_SECONDS
        except Exception as error:
            self.host.logger.warning(f"金铲铲画面处理失败（{type(error).__name__}）")
            with session.lock:
                if self._still_wanted(revision, request):
                    if request:
                        request.status = LookStatus.PROCESSING_ERROR
                    else:
                        session.next_watch = time.monotonic() + AUTOMATIC_RETRY_SECONDS
        finally:
            with session.lock:
                session.capturing = False
