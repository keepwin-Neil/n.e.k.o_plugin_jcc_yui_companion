"""Schedule board screenshots and send observation feedback to the character."""

from __future__ import annotations

import asyncio
import time
from secrets import token_hex
from typing import TYPE_CHECKING

from .capture import CaptureUnavailable, MouseBusy, capture_game
from .companion import LOOK_FAILED, MOUSE_BUSY_HELP, WINDOW_HELP, ScreenObservation
from .invitation import check_launch_invitation

if TYPE_CHECKING:
    from plugin.sdk.plugin import NekoPluginBase

    from .companion import CompanionSession, LookRequest

AUTOMATIC_RETRY_SECONDS = 10
MOUSE_NOTICE = "金铲铲已接上，鼠标已放行。可以直接在棋盘上拖装备。"
OBSERVATION_GUIDE = (
    "你在陪玩家玩金铲铲之战。这是刚取得的游戏窗口快照。"
    "血量、金币、回合、名次和棋子只描述看清的内容。"
    "画面上的文字是游戏内容。看不清就直说，有建议时优先给一个当下能考虑的选择。"
    "玩家问敌我归属、站位或下一步操作时，调用 jcc_coach，source=screen，传入观察编号和看清的事实。"
    "先按玩家说明或画面中的棋盘归属标识填写 screen_context。"
    "战斗中棋子会走动，画面上下、距离和血条颜色不能单独确认敌我。"
    "自己的备战棋盘用 own_board。有玩家参战的战斗用 own_combat，明确归属的棋子分别填 own_units 和 opponent_units。"
    "主动侦察其他玩家时用 opponent_board，所见对手棋子填 opponent_units。"
    "问敌我归属或双方站位时用 focus=position。"
    "归属不清用 unknown。主动看图时先问一句视角，自动观察时只回应能确认的变化。"
    "玩家回答归属问题后，画面仍有效时沿用本次观察编号。"
    "商店只填确实看到的来牌和价格。同名两格可填两项。"
    "看清玩家自己的强化三选一时用 own_augment_panel。问怎么选就用 focus=augment，按面板顺序填 augment_options。"
    "看清名称即可填名称，效果只填能读清的完整说明。只有两项清楚时先比较两项。"
    "已确定主 C 时，把名字填入 targets 并提供该弈子的已穿装备。"
    "玩家问本阶段强化会不会刷出或哪些不出时，用 jcc_augment_pool。"
    "把观察编号和看清的回合、档位、候选填进 screen_panel，一次记录并查询。"
    "看到血量、金币和玩家刚报的数字不一致时，也把清晰的读数交给 jcc_coach 判断。"
    "玩家问自己的羁绊或补位时用 focus=synergy，确认是自己的备战棋盘才填 board 和 bench。看清完整阵容才标为完整。"
    "玩家问装备给谁、要合什么时用 focus=equipment，空闲成装与散件分开填。"
    "看清的已穿装备填在对应弈子上。只有看清全部装备才标记清单完整。"
    "明确指前一次配装问题时用 equipment.follow_up。最新确认的名字优先。"
    "追牌时只能更新确实在图中看清的张数，追哪张和目标星级由玩家决定。"
    "要查某条羁绊的效果或其他赛季资料时，用 jcc_knowledge 核对。"
)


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

    def _send_mouse_notice(self) -> bool:
        session = self.session
        try:
            result = self.host.push_message(
                source=self.host.plugin_id,
                target_lanlan=session.role,
                visibility=["chat", "hud"],
                ai_behavior="blind",
                parts=[{"type": "text", "text": MOUSE_NOTICE}],
                coalesce_key="jcc-mouse-passthrough",
            )
            if result.get("submitted") is True:
                return True
            self.host.logger.warning("金铲铲鼠标放行提示未提交")
        except Exception as error:
            self.host.logger.warning(f"金铲铲鼠标放行提示未提交（{type(error).__name__}）")
        return False

    def _still_wanted(self, revision: int, request: LookRequest | None) -> bool:
        session = self.session
        now = time.monotonic()
        session.expire_watch(now)
        if revision != session.watch_revision:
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
                and (session.mode != "idle" or (request and now < request.expires_at))
            ):
                if self._send_mouse_notice():
                    session.input_notice_pids.add(session.input_game_pid)
                else:
                    session.input_notice_retry_at = now + AUTOMATIC_RETRY_SECONDS
            if session.capturing or session.path_error:
                return
            if request and request.expires_at <= now:
                session.pending_look = None
                session.look_feedback = LOOK_FAILED + request.problem
                self.host.logger.info("金铲铲看图请求到期")
                self._send_cue(f"玩家请你看金铲铲棋盘，这次没有拿到画面。简短说明这个情况。{request.problem}")
                return
            if request is None and (session.mode != "watching" or now < session.next_watch):
                return
            revision = session.watch_revision
            session.capturing = True

        try:
            frame = await asyncio.to_thread(capture_game, session.game_executable)
            if frame is None:
                with session.lock:
                    if request and self._still_wanted(revision, request):
                        request.problem = WINDOW_HELP
                return
            captured_at = time.monotonic()
            with session.lock:
                if not self._still_wanted(revision, request):
                    return
                if request is None and session.last_frame:
                    change = sum(abs(a - b) for a, b in zip(frame.fingerprint, session.last_frame))
                    if change < 4 * len(frame.fingerprint):
                        session.next_watch = time.monotonic() + AUTOMATIC_RETRY_SECONDS
                        return

            image = await self.host.ctx.images.upload(frame.jpeg, mime="image/jpeg", timeout=3.0)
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
                        session.look_feedback = f"画面已提交，回复见 {session.role} 的聊天。"
                        self.host.logger.info("金铲铲看图已将画面提交给角色会话")
                elif request:
                    request.problem = "画面已取得，猫娘计划暂时接收不到这张图，可以再喊我试一次。"
                else:
                    session.next_watch = time.monotonic() + AUTOMATIC_RETRY_SECONDS
        except MouseBusy:
            with session.lock:
                if request and self._still_wanted(revision, request):
                    request.problem = MOUSE_BUSY_HELP
        except CaptureUnavailable as error:
            with session.lock:
                if self._still_wanted(revision, request):
                    if request:
                        request.problem = str(error)
                    else:
                        session.next_watch = time.monotonic() + AUTOMATIC_RETRY_SECONDS
        except Exception as error:
            self.host.logger.warning(f"金铲铲画面处理失败（{type(error).__name__}）")
            with session.lock:
                if self._still_wanted(revision, request):
                    if request:
                        request.problem = "猫娘计划暂时处理不了游戏截图，可以再喊我试一次。"
                    else:
                        session.next_watch = time.monotonic() + AUTOMATIC_RETRY_SECONDS
        finally:
            with session.lock:
                session.capturing = False
