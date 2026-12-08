import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from plugin.plugins.jcc_yui_companion import capture, companion, observation
from plugin.plugins.jcc_yui_companion.capture import Frame, MouseBusy, Window
from plugin.plugins.jcc_yui_companion.look_feedback import LOOK_ACK_SECONDS, VISION_NOTICE, LookStatus

BOARD = Window(1, 11)
NEXT_BOARD = Window(2, 22)


def test_board_hidden_during_upload_no_longer_qualifies_for_delivery(monkeypatch):
    api = Mock()
    api.window.return_value = BOARD
    api.foreground.return_value = None
    api.is_visible.side_effect = [True, False]
    monkeypatch.setattr(capture, "windows_api", lambda: api)

    assert capture.is_current_board_window(BOARD, "")
    assert not capture.is_current_board_window(BOARD, "")


def setup_observation(monkeypatch, captures):
    clock = SimpleNamespace(now=100.0)
    fake_time = SimpleNamespace(monotonic=lambda: clock.now)
    monkeypatch.setattr(companion, "time", fake_time)
    monkeypatch.setattr(observation, "time", fake_time)
    monkeypatch.setattr(observation, "check_launch_invitation", AsyncMock())
    monkeypatch.setattr(observation, "capture_game", captures)
    monkeypatch.setattr(observation, "is_current_board_window", Mock(return_value=True))
    host = Mock()
    host.ctx.images.upload = AsyncMock(return_value={"type": "image", "url": "/temporary-image"})
    host.push_message.return_value = {"submitted": True}
    session = companion.CompanionSession(host)
    monkeypatch.setattr(session, "_capture_problem", lambda: "")
    return clock, host, session, observation.BoardObservation(host, session)


def test_automatic_watch_skips_small_changes_and_explicit_look_sends_anyway(monkeypatch):
    original = Frame(b"first-frame", bytes([50] * 336), BOARD)
    similar = Frame(b"slight-change", bytes([52] * 336), BOARD)
    changed = Frame(b"different-board", bytes([95] * 336), BOARD)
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
    captures = Mock(return_value=Frame(b"board", bytes([50] * 336), BOARD))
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


def test_look_timeout_preserves_the_cause_without_starting_a_character_turn(monkeypatch):
    captures = Mock(side_effect=[MouseBusy(LookStatus.MOUSE_BUSY), None])
    clock, host, session, board = setup_observation(monkeypatch, captures)

    async def check():
        await session.companion(action="look", from_panel=True)
        await board.observe_board()
        waiting = await session.companion(action="status")
        assert waiting["look_status"] == "mouse_busy"
        assert waiting["look_failed"] is False
        clock.now += 2
        await board.observe_board()
        clock.now += companion.LOOK_WINDOW_SECONDS + 1
        await board.observe_board()
        timeout = await session.companion(action="status")
        assert timeout["look_status"] == "mouse_busy"
        assert timeout["look_failed"] is True
        host.ctx.images.upload.assert_not_awaited()
        notice = host.push_message.call_args.kwargs
        assert notice["ai_behavior"] == "blind" and "chat" in notice["visibility"]
        assert "松开鼠标" in notice["parts"][0]["text"]

    asyncio.run(check())


@pytest.mark.parametrize("switch_at", ["capture", "upload"])
def test_board_switch_cannot_deliver_a_frame_to_the_old_match(monkeypatch, switch_at):
    window = NEXT_BOARD if switch_at == "capture" else BOARD
    captures = Mock(return_value=Frame(b"board", bytes([50] * 336), window))
    _, host, session, board = setup_observation(monkeypatch, captures)
    observation.is_current_board_window.side_effect = [True, False]

    async def check():
        await session.companion(action="watch")
        session.match_board_pid = BOARD.process_id
        await session.companion(action="look", from_panel=True)
        await board.observe_board()
        assert host.ctx.images.upload.await_count == (switch_at == "upload")
        host.push_message.assert_not_called()
        assert session.screen_observation is None
        assert session.pending_look is not None

    asyncio.run(check())
