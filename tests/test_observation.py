import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from plugin.plugins.jcc_yui_companion import companion, observation
from plugin.plugins.jcc_yui_companion.capture import Frame, MouseBusy
from plugin.plugins.jcc_yui_companion.look_feedback import LOOK_ACK_SECONDS, VISION_NOTICE, LookStatus


def setup_observation(monkeypatch, captures):
    clock = SimpleNamespace(now=100.0)
    fake_time = SimpleNamespace(monotonic=lambda: clock.now)
    monkeypatch.setattr(companion, "time", fake_time)
    monkeypatch.setattr(observation, "time", fake_time)
    monkeypatch.setattr(observation, "check_launch_invitation", AsyncMock())
    monkeypatch.setattr(observation, "capture_game", captures)
    host = Mock()
    host.ctx.images.upload = AsyncMock(return_value={"type": "image", "url": "/temporary-image"})
    host.push_message.return_value = {"submitted": True}
    session = companion.CompanionSession(host)
    monkeypatch.setattr(session, "_capture_problem", lambda: "")
    return clock, host, session, observation.BoardObservation(host, session)


def test_automatic_watch_skips_small_changes_and_explicit_look_sends_anyway(monkeypatch):
    original = Frame(b"first-frame", bytes([50] * 336))
    similar = Frame(b"slight-change", bytes([52] * 336))
    changed = Frame(b"different-board", bytes([95] * 336))
    captures = Mock(side_effect=[original, similar, changed, changed])
    clock, host, session, board = setup_observation(monkeypatch, captures)

    async def check():
        assert (await session.companion(action="status"))["vision_acknowledged"] is False
        assert VISION_NOTICE in (await session.companion(action="watch"))["message"]
        assert VISION_NOTICE not in (await session.companion(action="watch"))["message"]
        await board.observe_board()
        assert host.ctx.images.upload.await_count == 1

        clock.now += session.watch_interval - 1
        await board.observe_board()
        assert captures.call_count == 1
        clock.now += 1
        await board.observe_board()
        assert captures.call_count == 2
        assert host.ctx.images.upload.await_count == 1
        assert host.push_message.call_count == 1

        clock.now += observation.AUTOMATIC_RETRY_SECONDS
        await board.observe_board()
        assert host.ctx.images.upload.await_count == 2
        assert host.ctx.images.upload.await_args.args[0] == changed.jpeg

        await session.companion(action="look", from_panel=True)
        await board.observe_board()
        assert host.ctx.images.upload.await_count == 3
        assert (await session.companion(action="status"))["look_status"] == "sent"

    asyncio.run(check())


def test_first_chat_look_waits_for_permission_and_reports_if_read_is_unconfirmed(monkeypatch):
    captures = Mock(return_value=Frame(b"board", bytes([50] * 336)))
    clock, host, session, board = setup_observation(monkeypatch, captures)

    async def check():
        offered = await session.companion(action="look", details="帮我看前排")
        assert offered["status"] == "vision_confirmation" and VISION_NOTICE in offered["message"]
        await board.observe_board()
        captures.assert_not_called()
        host.ctx.images.upload.assert_not_awaited()

        assert (await session.companion(action="look", confirm_vision=True))["status"] == "waiting_for_window"
        assert session.pending_look.question == "帮我看前排"
        await board.observe_board()
        assert (await session.companion(action="status"))["look_status"] == "sent"
        clock.now += LOOK_ACK_SECONDS
        waiting = await session.companion(action="status")
        assert waiting["look_status"] == "ack_timeout" and not waiting["look_failed"]
        session.mark_look_read(session.screen_observation)
        assert (await session.companion(action="status"))["look_status"] == "read"

    asyncio.run(check())


def test_wording_is_shown_again_if_the_first_confirmation_expires(monkeypatch):
    clock, host, session, board = setup_observation(monkeypatch, Mock())

    async def check():
        await session.companion(action="look", details="看看羁绊")
        clock.now += companion.LOOK_CONFIRM_SECONDS + 1
        stale = await session.companion(action="look", confirm_vision=True)
        assert stale["status"] == "vision_confirmation"
        await board.observe_board()
        host.ctx.images.upload.assert_not_awaited()

    asyncio.run(check())


def test_look_feedback_preserves_the_cause_of_a_timeout(monkeypatch):
    captures = Mock(side_effect=MouseBusy(LookStatus.MOUSE_BUSY))
    clock, host, session, board = setup_observation(monkeypatch, captures)

    async def check():
        await session.companion(action="look", from_panel=True)
        await board.observe_board()
        waiting = await session.companion(action="status")
        assert waiting["look_status"] == "mouse_busy"
        assert waiting["look_failed"] is False
        clock.now += companion.LOOK_WINDOW_SECONDS + 1
        await board.observe_board()
        timeout = await session.companion(action="status")
        assert timeout["look_status"] == "mouse_busy"
        assert timeout["look_failed"] is True
        host.ctx.images.upload.assert_not_awaited()

    asyncio.run(check())
