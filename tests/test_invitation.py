import asyncio
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from plugin.plugins.jcc_yui_companion import YuiJccCompanion, companion, invitation, observation
from plugin.plugins.jcc_yui_companion.capture import Frame, Window
from plugin.plugins.jcc_yui_companion.companion import CompanionSession, ScreenObservation
from plugin.plugins.jcc_yui_companion.look_feedback import VISION_NOTICE

LOBBY = Window(1, 11)
BOARD = Window(2, 21)
NEXT_BOARD = Window(3, 31)


class GameWindows:
    def __init__(self, window=LOBBY):
        self.current = window
        self.background = []
        self.hidden = []

    def foreground(self):
        return self.current

    def visible_windows(self):
        return [*self.background, self.current] if self.current else self.background

    def window(self, handle):
        return next((window for window in [*self.visible_windows(), *self.hidden] if window.handle == handle), None)

    def title(self, window):
        return "金铲铲之战 PC版" if window == LOBBY else "jkchess_hd"

    def executable(self, window):
        return r"C:\Game\金铲铲之战PC版.exe" if window == LOBBY else r"C:\Game\jkchess_hd.exe"


def test_lobby_to_board_keeps_launch_identity_and_waits_for_stable_foreground():
    windows = GameWindows()
    launch = invitation.GameLaunch()

    assert not launch.poll(windows, "", 0.0, enabled=True)
    assert launch.poll(windows, "", 2.0, enabled=True)
    assert launch.number == 1
    windows.current = None
    assert not launch.poll(windows, "", 3.0, enabled=True)
    windows.current = BOARD
    assert not launch.poll(windows, "", 4.0, enabled=True)
    assert launch.poll(windows, "", 6.0, enabled=True)
    assert launch.number == 1


def test_game_reopened_after_handoff_window_gets_new_launch_identity():
    windows = GameWindows(BOARD)
    launch = invitation.GameLaunch()
    launch.poll(windows, "", 0.0, enabled=True)
    windows.current = None
    launch.poll(windows, "", 3.0, enabled=True)
    windows.current = LOBBY

    assert not launch.poll(windows, "", 3.0 + invitation.HANDOFF_SECONDS, enabled=True)
    assert launch.number == 2


def test_existing_hidden_window_keeps_launch_identity_after_the_handoff_timeout():
    windows = GameWindows(BOARD)
    launch = invitation.GameLaunch()
    launch.poll(windows, "", 1.0, enabled=True)
    windows.current, windows.hidden = None, [BOARD]
    launch.poll(windows, "", 3.0, enabled=True)
    launch.poll(windows, "", 25.0, enabled=True)

    assert not launch.is_open and launch.tracking
    windows.current, windows.hidden = BOARD, []
    assert not launch.poll(windows, "", 27.0, enabled=True)
    assert launch.poll(windows, "", 29.0, enabled=True)
    assert launch.number == 1 and launch.board_pid == BOARD.process_id


def test_watching_waits_for_the_same_board_and_preserves_an_explicit_look(monkeypatch):
    windows = GameWindows(BOARD)
    clock = SimpleNamespace(now=100.0)
    fake_time = SimpleNamespace(monotonic=lambda: clock.now)
    for module in (companion, invitation, observation):
        monkeypatch.setattr(module, "time", fake_time)
    monkeypatch.setattr(invitation, "windows_api", lambda: windows)
    monkeypatch.setattr(invitation, "sys", SimpleNamespace(platform="win32"))
    capture = Mock(return_value=Frame(b"fresh-board", bytes([64] * 336), BOARD))
    monkeypatch.setattr(observation, "capture_game", capture)
    monkeypatch.setattr(observation, "is_current_board_window", lambda *_: True)
    host = Mock()
    host.ctx.images.upload = AsyncMock(return_value={"type": "image", "url": "/test"})
    host.push_message.return_value = {"submitted": True}
    session = CompanionSession(host)
    monkeypatch.setattr(session, "_capture_problem", lambda: "")
    board = observation.BoardObservation(host, session)

    async def check():
        await session.companion(action="watch")
        await board.observe_board()
        assert session.screen_observation is not None
        session.match.update({"round": "4-2", "gold": 32}, "player", clock.now)
        prior_watch = session.next_watch
        capture.reset_mock()
        host.ctx.images.upload.reset_mock()
        host.push_message.reset_mock()
        windows.current, windows.hidden = None, [BOARD]
        clock.now = 102
        await board.observe_board()
        assert (await session.companion(action="status"))["waiting_for_board"]
        assert session.screen_observation is None
        assert session.next_watch == prior_watch
        await session.companion(action="look", from_panel=True)
        request = session.pending_look

        clock.now = 124
        await board.observe_board()
        assert session.pending_look is request
        capture.assert_not_called()

        windows.current, windows.hidden = BOARD, []
        clock.now = 125
        await board.observe_board()
        status = await session.companion(action="status")
        assert not status["waiting_for_board"] and not status["match_needs_confirmation"]
        assert status["look_status"] == "sent"
        assert session.match.view(clock.now)[0]["gold"] == 32
        host.ctx.images.upload.assert_awaited_once()
        assert host.push_message.call_count == 1
        assert host.push_message.call_args.kwargs["ai_behavior"] == "respond"

    asyncio.run(check())


def test_invitation_card_retry_reuses_token_then_removes_actions_after_accepting(monkeypatch):
    windows = GameWindows(BOARD)
    clock = SimpleNamespace(now=0.0)
    monkeypatch.setattr(invitation, "windows_api", lambda: windows)
    monkeypatch.setattr(invitation, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(invitation, "time", SimpleNamespace(monotonic=lambda: clock.now))
    card = SimpleNamespace(update=AsyncMock())
    host = Mock()
    host.ctx.create_card = AsyncMock(side_effect=[OSError("test card transport error"), card])
    session = CompanionSession(host)

    async def poll(now):
        clock.now = now
        await invitation.check_launch_invitation(host, session, now)

    async def check():
        await poll(0)
        await poll(2)
        token = session.invitation.token
        assert (await session.companion(action="status"))["launch_invitation"] == token
        await poll(4)
        assert host.ctx.create_card.await_count == 1
        await poll(2 + invitation.CARD_RETRY_SECONDS)
        actions = host.ctx.create_card.await_args.kwargs["actions"]
        assert {action["args"]["token"] for action in actions.values()} == {token}
        assert VISION_NOTICE in host.ctx.create_card.await_args.kwargs["html"]

        await invitation.answer_launch_invitation(session, token, "accept")
        assert session.mode == "quiet"
        await poll(13)
        assert card.update.await_args.kwargs["actions"] == {}
        assert session.invitation is None
        assert (await invitation.answer_launch_invitation(session, token, "watch")).unwrap()["message"] == "这张邀请已结束。"

    asyncio.run(check())


def test_second_board_asks_once_while_launcher_remains_open(monkeypatch):
    windows = GameWindows()
    monkeypatch.setattr(invitation, "windows_api", lambda: windows)
    monkeypatch.setattr(invitation, "sys", SimpleNamespace(platform="win32"))
    host = Mock()
    session = CompanionSession(host)
    panel = SimpleNamespace(session=session)

    async def check():
        await session.companion(action="start")
        await invitation.check_launch_invitation(host, session, 1)
        windows.current, windows.background = BOARD, [LOBBY]
        await invitation.check_launch_invitation(host, session, 3)
        assert session.match_board_pid == BOARD.process_id
        assert not session.match_needs_confirmation
        session.match.update({"round": "4-7", "gold": 10}, "player", time.monotonic())
        session.screen_observation = ScreenObservation("old", time.monotonic(), True)

        windows.current, windows.background = LOBBY, []
        await invitation.check_launch_invitation(host, session, 5)
        assert not session.match_needs_confirmation
        assert session.waiting_for_board
        await YuiJccCompanion.companion_control(panel, "resume_match")
        assert session.match_board_pid == BOARD.process_id
        windows.current, windows.background = NEXT_BOARD, [LOBBY]
        await invitation.check_launch_invitation(host, session, 7)
        await invitation.check_launch_invitation(host, session, 9)
        assert session.launch.number == 1
        assert session.match_needs_confirmation and session.screen_observation is None
        assert not session.waiting_for_board
        assert session.match.current_round == "4-7"
        assert host.push_message.call_count == 1
        assert host.ctx.create_card.call_count == 0

        await YuiJccCompanion.companion_control(panel, "new_match")
        await invitation.check_launch_invitation(host, session, 11)
        assert not session.match_needs_confirmation
        assert session.match_board_pid == NEXT_BOARD.process_id
        assert session.match.current_round is None
        assert host.push_message.call_count == 1

    asyncio.run(check())


def test_reopened_window_holds_old_facts_until_panel_selects_resume_or_new_match(monkeypatch):
    windows = GameWindows(BOARD)
    monkeypatch.setattr(invitation, "windows_api", lambda: windows)
    monkeypatch.setattr(invitation, "sys", SimpleNamespace(platform="win32"))
    host = Mock()
    session = CompanionSession(host)
    session.invite_on_launch = False
    panel = SimpleNamespace(session=session)

    async def reopen(missing_at, reopens_at):
        windows.current = None
        await invitation.check_launch_invitation(host, session, missing_at)
        windows.current = LOBBY if reopens_at == 30 else BOARD
        await invitation.check_launch_invitation(host, session, reopens_at)
        assert (await session.companion(action="status"))["match_needs_confirmation"] is True

    async def check():
        await session.companion(action="start")
        await invitation.check_launch_invitation(host, session, 1)
        session.match.update({"round": "4-2", "gold": 32}, "player", time.monotonic())
        session.screen_observation = ScreenObservation("old", time.monotonic(), True)
        await reopen(3, 30)
        assert session.screen_observation is None
        assert session.match.view(time.monotonic())[0]["gold"] == 32
        await YuiJccCompanion.companion_control(panel, "resume_match")
        assert session.match_needs_confirmation is False
        assert session.match.view(time.monotonic())[0]["gold"] == 32

        await reopen(35, 60)
        await YuiJccCompanion.companion_control(panel, "new_match")
        assert session.match_needs_confirmation is False
        assert session.mode == "quiet"
        assert session.match.view(time.monotonic())[0] == {}
        host.push_message.assert_not_called()

    asyncio.run(check())
