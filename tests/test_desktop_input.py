import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from plugin.plugins.jcc_yui_companion.capture import Window
from plugin.plugins.jcc_yui_companion.companion import CompanionSession
from plugin.plugins.jcc_yui_companion.desktop_input import (
    MOUSE_PASSTHROUGH,
    WS_EX_LAYERED,
    WS_EX_TOPMOST,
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
