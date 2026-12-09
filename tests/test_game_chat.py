import asyncio
import ntpath
import os
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from plugin.plugins.jcc_yui_companion import YuiJccCompanion, game_chat, game_process
from plugin.plugins.jcc_yui_companion.capture import RENDERER_EXECUTABLE, normalize_executable, windows_api
from plugin.plugins.jcc_yui_companion.companion import CompanionSession
from plugin.plugins.jcc_yui_companion.game_profiles import JCC_PROFILE
from plugin.plugins.jcc_yui_companion.prompts import DAILY_CHAT_GUIDE, GAME_CHAT_GUIDE
from plugin.sdk.plugin import SdkError

JCC_GUIDE = game_chat.game_guide(JCC_PROFILE)
ANY_GAME_GUIDE = game_chat.game_guide(game_chat.ANY_GAME)


def test_process_detection_ignores_launcher_and_checks_configured_full_paths(monkeypatch):
    custom = r"D:\Games\Other Game\Play.exe"
    paths = game_process.configured_game_paths([custom, custom.lower(), "play.exe", 17, r"D:\Games\settings.txt"])
    assert paths == {normalize_executable(custom)}
    processes = {13: "金铲铲之战pc版（beta测试）.exe", 27: "play.exe"}
    snapshot = Mock(matching=lambda names: {pid: name for pid, name in processes.items() if name in names})
    paths_by_pid = Mock(return_value=r"C:\Unrelated\Play.exe")
    monkeypatch.setattr(game_process, "windows_processes", lambda: snapshot)
    monkeypatch.setattr(game_process, "windows_api", lambda: SimpleNamespace(process_executable=paths_by_pid))

    assert game_process.game_process_running(frozenset()) is False
    paths_by_pid.assert_not_called()
    assert game_process.game_process_running(paths) is False
    paths_by_pid.return_value = ""
    assert game_process.game_process_running(paths) is None
    paths_by_pid.return_value = custom.upper()
    assert game_process.game_process_running(paths) is True

    processes[42] = RENDERER_EXECUTABLE
    paths_by_pid.reset_mock()
    assert game_process.game_process_running(paths) is True
    paths_by_pid.assert_not_called()


@pytest.mark.skipif(sys.platform != "win32", reason="Uses the Windows process list and image path API")
def test_native_process_lookup_checks_name_and_image_path(monkeypatch):
    monkeypatch.setattr(game_process, "JCC_PROFILE", game_process.GameProfile("jcc", "unused", frozenset({"jcc-unused.exe"})))
    executable = windows_api().process_executable(os.getpid())
    assert executable
    name = ntpath.basename(executable).casefold()
    assert game_process.windows_processes().matching({name})[os.getpid()] == name
    assert game_process.game_process_running(game_process.configured_game_paths([executable])) is True
    wrong_path = ntpath.join(ntpath.dirname(executable), "different-test-directory", name)
    assert game_process.game_process_running(game_process.configured_game_paths([wrong_path])) is not True


def game_chat_session(monkeypatch):
    clock = SimpleNamespace(now=0.0, running=False)
    host = Mock()
    host.push_message.return_value = {"submitted": True}
    host.config.set = AsyncMock()
    host.config.dump = AsyncMock(return_value={})
    monkeypatch.setattr(game_chat, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(game_chat, "time", SimpleNamespace(monotonic=lambda: clock.now))
    monkeypatch.setattr(game_chat, "running_game", lambda _: running_result(clock.running))
    return clock, CompanionSession(host)


def running_result(running):
    if running is None:
        return None, False
    if running is True:
        return "jcc", True
    return (running or None), True


def pushed(session, key):
    return [
        call.kwargs["parts"][0]["text"] for call in session.host.push_message.call_args_list
        if call.kwargs["coalesce_key"] == key
    ]


def submitted_guides(session):
    return pushed(session, "jcc-game-chat")


def timer_plugin(session):
    return SimpleNamespace(
        session=session, references=SimpleNamespace(warm=AsyncMock()), push_message=Mock(),
        plugin_id="jcc_yui_companion", logger=Mock(),
    )


def test_timer_follows_process_with_invitations_off_and_recovers_after_a_reconnect(monkeypatch):
    clock, session = game_chat_session(monkeypatch)
    session.invite_on_launch = False
    plugin = timer_plugin(session)

    async def poll(now, running):
        clock.now, clock.running = now, running
        await YuiJccCompanion.detect_game_chat(plugin)
        return (await session.companion(action="status"))["game_chat"]

    async def check():
        assert not (await poll(0, False))["active"]
        assert (await poll(2, True))["active"]
        assert (await poll(4, True))["active"]
        assert (await poll(6, False))["active"]
        assert (await poll(10, True))["active"]
        assert not (await poll(12, None))["detection_available"]
        assert (await poll(22, False))["active"]
        assert (await poll(27, False))["active"]
        assert not (await poll(28, False))["active"]

    asyncio.run(check())
    assert submitted_guides(session) == [DAILY_CHAT_GUIDE, JCC_GUIDE, DAILY_CHAT_GUIDE]
    assert pushed(session, "jcc-game-chat-notice") == ["已切到游戏聊天（金铲铲之战）。", "游戏已关闭，回到日常聊天。"]
    plugin.references.warm.assert_awaited_once()
    plugin.push_message.assert_not_called()
    assert session.mode == "idle" and session.pending_look is None and not session.vision_acknowledged
    for call in session.host.push_message.call_args_list:
        if call.kwargs["coalesce_key"] != "jcc-game-chat":
            assert call.kwargs["ai_behavior"] == "blind" and call.kwargs["visibility"] == ["hud"]
            continue
        assert call.kwargs["ai_behavior"] == "read"
        assert call.kwargs["visibility"] == [] and call.kwargs["target_lanlan"] == "YUI"
    session.host.ctx.images.upload.assert_not_called()


def test_panel_and_chat_overrides_keep_match_and_watch_state(monkeypatch):
    clock, session = game_chat_session(monkeypatch)
    plugin = SimpleNamespace(session=session)
    monkeypatch.setattr(session, "_capture_problem", lambda: "")

    async def check():
        await session.companion(action="watch")
        watch_revision = session.watch_revision
        match_generation = session.match_generation
        session.match.update({"round": "4-2", "gold": 29}, "player", clock.now)
        clock.running = True
        await session.game_chat.refresh(session.role)

        result = (await YuiJccCompanion.set_game_chat_mode(plugin, "daily")).unwrap()
        assert result["game_chat"]["preference"] == "daily"
        assert not result["game_chat"]["active"]
        await session.game_chat.refresh(session.role)
        assert GAME_CHAT_GUIDE not in session.reply_guide()

        automatic = await session.companion(action="game_mode", game_mode="auto")
        assert automatic["game_chat"]["active"]
        manual = await session.companion(action="game_mode", game_mode="game")
        assert manual["game_chat"]["active"] and manual["game_chat"]["preference"] == "game"
        clock.running = False
        await session.game_chat.refresh(session.role)
        clock.now = 8
        await session.game_chat.refresh(session.role)
        assert GAME_CHAT_GUIDE in session.reply_guide()
        assert session.watch_revision == watch_revision and session.match_generation == match_generation
        assert session.vision_acknowledged and session.mode == "watching"
        assert session.match.view(clock.now)[0]["gold"] == 29
        automatic = await session.companion(action="game_mode", game_mode="auto")
        assert not automatic["game_chat"]["active"]

    asyncio.run(check())
    assert [call.args[1] for call in session.host.config.set.await_args_list] == ["daily", "auto", "game", "auto"]
    # Manual game chat keeps going after the game closes, now without naming a game.
    assert submitted_guides(session) == [JCC_GUIDE, DAILY_CHAT_GUIDE, JCC_GUIDE, ANY_GAME_GUIDE, DAILY_CHAT_GUIDE]
    # Only the automatic switch shows a notice; the player's own choices do not.
    assert pushed(session, "jcc-game-chat-notice") == ["已切到游戏聊天（金铲铲之战）。"]


def test_config_reload_and_failed_save_preserve_the_selected_mode(monkeypatch):
    _, session = game_chat_session(monkeypatch)
    session.host.config.dump.return_value = {"companion": {"game_chat_mode": "game"}}
    session.host.config.set.side_effect = SdkError("unavailable")

    async def check():
        await session.load_settings()
        await session.game_chat.refresh(session.role)
        rejected = await session.companion(action="game_mode", game_mode="daily")
        assert rejected["status"] == "save_failed"
        assert session.game_chat.view()["preference"] == "game"
        invalid = await session.companion(action="game_mode", game_mode="unknown")
        assert invalid["status"] == "invalid_game_mode"

    asyncio.run(check())
    session.host.config.set.assert_awaited_once()
    assert submitted_guides(session) == [ANY_GAME_GUIDE]


def test_submission_retry_and_shutdown_do_not_start_a_reply(monkeypatch):
    clock, session = game_chat_session(monkeypatch)
    clock.running = True
    session.host.push_message.side_effect = [
        {"submitted": False}, {"submitted": True}, {"submitted": True},
    ]

    async def check():
        await session.game_chat.refresh(session.role)
        clock.now = 2
        await session.game_chat.refresh(session.role)
        assert submitted_guides(session) == [JCC_GUIDE]
        clock.now = game_chat.DELIVERY_RETRY_SECONDS
        await session.game_chat.refresh(session.role)
        session.game_chat.close(session.role)
        await session.game_chat.refresh(session.role)
        session.game_chat.close(session.role)

    asyncio.run(check())
    assert submitted_guides(session) == [JCC_GUIDE, JCC_GUIDE, DAILY_CHAT_GUIDE]
    assert all(
        call.kwargs["ai_behavior"] == "read" for call in session.host.push_message.call_args_list
        if call.kwargs["coalesce_key"] == "jcc-game-chat"
    )
