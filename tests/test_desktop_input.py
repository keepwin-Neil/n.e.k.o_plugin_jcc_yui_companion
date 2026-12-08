import asyncio
import ctypes
import sys
from ctypes import wintypes
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from plugin.plugins.jcc_yui_companion.capture import Window, windows_api
from plugin.plugins.jcc_yui_companion.companion import CompanionSession
from plugin.plugins.jcc_yui_companion.desktop_input import (
    MOUSE_PASSTHROUGH,
    WS_EX_LAYERED,
    WS_EX_TOPMOST,
    DesktopWindows,
    GameInputMonitor,
    GameMousePassthrough,
    desktop_executable,
)

BOARD = Window(1, 11)
PET = Window(2, 21)
TOUCH = Window(3, 21)
UNRELATED = Window(4, 31)
APP_WINDOW = 0x00040000


class Desktop:
    def __init__(self):
        self.capture = SimpleNamespace(
            foreground=lambda: self.foreground,
            title=lambda _: "jkchess_hd",
            executable=lambda _: r"C:\Games\jkchess_hd.exe",
        )
        self.foreground = BOARD
        self.styles = {PET: WS_EX_TOPMOST, TOUCH: WS_EX_LAYERED, UNRELATED: APP_WINDOW}
        self.visible = {PET, TOUCH}

    def visible_overlays(self, _board):
        return self.visible.copy()

    def style(self, window):
        return self.styles.get(window)

    def set_style(self, window, style):
        self.styles[window] = style
        return True


@pytest.mark.parametrize("exit_path", ["switch_window", "end_companion", "shutdown"])
def test_restore_clears_only_bits_added_by_the_plugin(exit_path):
    desktop = Desktop()
    guard = GameMousePassthrough(desktop, "")

    assert guard.update(True, 1.0)
    assert desktop.styles[PET] == WS_EX_TOPMOST | MOUSE_PASSTHROUGH
    assert desktop.styles[TOUCH] == MOUSE_PASSTHROUGH
    desktop.styles[PET] |= APP_WINDOW

    if exit_path == "shutdown":
        guard.restore()
    else:
        desktop.foreground = None if exit_path == "switch_window" else BOARD
        assert not guard.update(exit_path == "switch_window", 2.0)

    assert desktop.styles == {PET: WS_EX_TOPMOST | APP_WINDOW, TOUCH: WS_EX_LAYERED, UNRELATED: APP_WINDOW}
    assert guard.overlays == {}


def test_hidden_overlay_restores_and_reused_window_handle_stays_untouched():
    desktop = Desktop()
    guard = GameMousePassthrough(desktop, "")
    assert guard.update(True, 1.0)

    replacement = Window(TOUCH.handle, UNRELATED.process_id)
    del desktop.styles[TOUCH]
    desktop.styles[replacement] = APP_WINDOW
    desktop.visible.clear()

    assert not guard.update(True, 2.0)
    assert desktop.styles[PET] == WS_EX_TOPMOST
    assert desktop.styles[replacement] == APP_WINDOW
    assert guard.overlays == {}


def test_unrecognized_host_layout_is_visible_and_chat_still_works(tmp_path, monkeypatch):
    renamed_worker = tmp_path / "custom" / "worker.exe"
    assert desktop_executable(str(renamed_worker)) is None
    session = CompanionSession(Mock())
    monkeypatch.setattr(GameMousePassthrough, "for_current_host", lambda _: None)
    GameInputMonitor(session, session.host.logger)._watch_game_input()

    assert asyncio.run(session.companion(action="start"))["mode"] == "quiet"
    state = asyncio.run(session.companion(action="status"))
    assert state["mouse_passthrough_issue"] == "host_layout"
    assert "mouse_passthrough" not in state


def test_mouse_monitor_recovers_after_a_temporary_window_failure(monkeypatch):
    session = CompanionSession(Mock())
    session.input_enabled = True
    guard = Mock(game=BOARD)
    guard.update.side_effect = [OSError("window is being recreated"), True]
    monkeypatch.setattr(GameMousePassthrough, "for_current_host", lambda _: guard)
    monitor = GameInputMonitor(session, session.host.logger)

    def advance(_seconds):
        state = asyncio.run(session.companion(action="status"))
        if guard.update.call_count == 1:
            assert state["mouse_passthrough_issue"] == "failed"
            assert "mouse_passthrough" not in state
        else:
            assert "mouse_passthrough_issue" not in state
            assert state["mouse_passthrough"] is True
            monitor._shutdown.set()

    monkeypatch.setattr(monitor._shutdown, "wait", advance)
    monitor._watch_game_input()
    assert guard.update.call_count == 2
    guard.restore.assert_called_once()


def test_desktop_interaction_returns_when_the_same_window_is_no_longer_a_board():
    desktop = Desktop()
    guard = GameMousePassthrough(desktop, "")
    assert guard.update(True, 1.0)

    desktop.capture.title = lambda _: "A different window title"
    assert not guard.update(True, 2.0)
    assert desktop.styles == {PET: WS_EX_TOPMOST, TOUCH: WS_EX_LAYERED, UNRELATED: APP_WINDOW}


def test_panel_can_restore_pet_interaction_without_losing_match_or_stopping_watch(monkeypatch):
    session = CompanionSession(Mock())
    monkeypatch.setattr(session, "_capture_problem", lambda: "")
    desktop = Desktop()
    guard = GameMousePassthrough(desktop, "")

    async def check():
        await session.companion(action="watch")
        session.match.update({"round": "4-2", "opening_encounter": "黄金终章"}, "player", 0)
        assert guard.update(session.input_enabled, 1)
        await session.companion(action="restore_mouse")
        assert not guard.update(session.input_enabled, 2)
        assert desktop.styles[PET] == WS_EX_TOPMOST
        assert session.mode == "watching"
        assert session.match.current_round == "4-2"

        await session.companion(action="pass_mouse")
        assert guard.update(session.input_enabled, 3)
        await session.companion(action="quiet")
        assert not guard.update(session.input_enabled, 4)
        assert session.mode == "quiet"
        assert desktop.styles[TOUCH] == WS_EX_LAYERED

    asyncio.run(check())


@pytest.mark.skipif(sys.platform != "win32", reason="Uses a local test window and the Windows style API")
def test_native_style_restore_touches_only_passthrough_bits():
    api = windows_api()
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    create = user32.CreateWindowExW
    create.argtypes = [
        wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
    ]
    create.restype = wintypes.HWND
    destroy = user32.DestroyWindow
    destroy.argtypes = [wintypes.HWND]
    destroy.restype = wintypes.BOOL
    handle = create(WS_EX_TOPMOST, "Static", "Mouse style test", 0x80000000, 0, 0, 100, 100, None, None, None, None)
    assert handle
    try:
        window = api.window(handle)
        assert window is not None
        native = DesktopWindows(api, Path(sys.executable))
        desktop = Desktop()
        desktop.visible_overlays = lambda _: {window}
        desktop.style = native.style
        desktop.set_style = native.set_style
        guard = GameMousePassthrough(desktop, "")
        before = native.style(window)
        assert before is not None
        assert guard.update(True, 1)
        assert native.style(window) == before | MOUSE_PASSTHROUGH
        assert not guard.update(False, 2)
        assert native.style(window) == before
    finally:
        destroy(handle)
