import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from plugin.plugins.jcc_yui_companion import invitation
from plugin.plugins.jcc_yui_companion.capture import Window
from plugin.plugins.jcc_yui_companion.companion import CompanionSession
from plugin.plugins.jcc_yui_companion.look_feedback import VISION_NOTICE

LOBBY = Window(1, 11)
BOARD = Window(2, 21)


class GameWindows:
    def __init__(self, window=LOBBY):
        self.current = window

    def foreground(self):
        return self.current

    def visible_windows(self):
        return [self.current] if self.current else []

    def title(self, window):
        return "jkchess_hd" if window == BOARD else "金铲铲之战 PC版"

    def executable(self, window):
        return r"C:\Game\jkchess_hd.exe" if window == BOARD else r"C:\Game\金铲铲之战PC版.exe"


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
