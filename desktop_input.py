"""Let mouse input reach the game through the N.E.K.O. desktop overlays."""

from __future__ import annotations

import asyncio
import ctypes
import sys
import time
from collections.abc import Collection
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from threading import Event, Thread
from typing import TYPE_CHECKING

from .capture import Window, Windows, is_board_target, normalize_executable, windows_api

if TYPE_CHECKING:
    from .companion import CompanionSession

PET_CLASS = "Chrome_WidgetWin_1"
PET_TITLE = "Project N.E.K.O."
CHAT_TITLE_SUFFIX = " Terminal - Project N.E.K.O."
TOUCH_CLASS = "Static"
TOUCH_TITLE = "N.E.K.O. touch input"
GW_OWNER = 4
GWL_EXSTYLE = -20
WS_EX_TOPMOST = 0x00000008
WS_EX_TRANSPARENT = 0x00000020
WS_EX_LAYERED = 0x00080000
MOUSE_PASSTHROUGH = WS_EX_LAYERED | WS_EX_TRANSPARENT
ERROR_INVALID_WINDOW_HANDLE = 1400
INPUT_RETRY_SECONDS = 0.5
HWND_BOTTOM = 1
HWND_TOPMOST = -1
POSITION_WITHOUT_ACTIVATING = 0x0001 | 0x0002 | 0x0010 | 0x0200


def desktop_executable(worker: str) -> Path | None:
    path = Path(worker).resolve()
    if (
        path.name.casefold() != "projectneko_server.exe"
        or path.parent.name.casefold() != "bin"
        or path.parent.parent.name.casefold() != "resources"
    ):
        return None
    desktop = path.parents[2] / "N.E.K.O.exe"
    return desktop if desktop.is_file() else None


class DesktopWindows:
    def __init__(self, capture: Windows, executable: Path):
        self.capture = capture
        self.executable = normalize_executable(str(executable))
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.find_window = user32.FindWindowExW
        self.find_window.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
        self.find_window.restype = wintypes.HWND
        self.get_window = user32.GetWindow
        self.get_window.argtypes = [wintypes.HWND, wintypes.UINT]
        self.get_window.restype = wintypes.HWND
        self.is_visible = user32.IsWindowVisible
        self.is_visible.argtypes = [wintypes.HWND]
        self.is_visible.restype = wintypes.BOOL
        self.get_rect = user32.GetWindowRect
        self.get_rect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        self.get_rect.restype = wintypes.BOOL
        self.get_window_long = user32.GetWindowLongW
        self.get_window_long.argtypes = [wintypes.HWND, ctypes.c_int]
        self.get_window_long.restype = wintypes.LONG
        self.set_window_long = user32.SetWindowLongW
        self.set_window_long.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.LONG]
        self.set_window_long.restype = wintypes.LONG
        self.set_window_pos = user32.SetWindowPos
        self.set_window_pos.argtypes = [
            wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT,
        ]
        self.set_window_pos.restype = wintypes.BOOL

    def style(self, window: Window) -> int | None:
        if self.capture.window(window.handle) != window:
            return None
        ctypes.set_last_error(0)
        style = self.get_window_long(window.handle, GWL_EXSTYLE)
        if not style and (code := ctypes.get_last_error()):
            if code == ERROR_INVALID_WINDOW_HANDLE:
                return None
            raise ctypes.WinError(code)
        return style

    def set_style(self, window: Window, style: int) -> bool:
        if self.capture.window(window.handle) != window:
            return False
        ctypes.set_last_error(0)
        previous = self.set_window_long(window.handle, GWL_EXSTYLE, style)
        if not previous and (code := ctypes.get_last_error()):
            if code == ERROR_INVALID_WINDOW_HANDLE:
                return False
            raise ctypes.WinError(code)
        return True

    def overlaps(self, pet: Window, game: Window) -> bool:
        pet_bounds, game_bounds = wintypes.RECT(), wintypes.RECT()
        return (
            self.is_visible(pet.handle)
            and self.get_rect(pet.handle, ctypes.byref(pet_bounds))
            and self.get_rect(game.handle, ctypes.byref(game_bounds))
            and max(pet_bounds.left, game_bounds.left) < min(pet_bounds.right, game_bounds.right)
            and max(pet_bounds.top, game_bounds.top) < min(pet_bounds.bottom, game_bounds.bottom)
        )

    def _position(self, window: Window, after: int) -> bool:
        if self.capture.window(window.handle) != window:
            return False
        if not self.set_window_pos(window.handle, after, 0, 0, 0, 0, POSITION_WITHOUT_ACTIVATING):
            code = ctypes.get_last_error()
            if code == ERROR_INVALID_WINDOW_HANDLE:
                return False
            raise ctypes.WinError(code)
        return True

    def lower_chat(self, window: Window) -> bool:
        return self.capture.title(window).endswith(CHAT_TITLE_SUFFIX) and self._position(window, HWND_BOTTOM)

    def restore_chat(self, window: Window):
        self._position(window, HWND_TOPMOST)

    def windows_by_class(self, window_class: str, title: str | None = None):
        handle = None
        while handle := self.find_window(None, handle, window_class, title):
            if window := self.capture.window(handle):
                yield window

    def belongs_to_host(self, window: Window) -> bool:
        path = self.capture.executable(window)
        return bool(path and normalize_executable(str(Path(path).resolve())) == self.executable)

    def visible_overlays(self, game: Window, managed: Collection[Window] = ()) -> set[Window]:
        owners: set[Window] = set()
        for window in self.windows_by_class(PET_CLASS):
            title = self.capture.title(window)
            if title != PET_TITLE and not title.endswith(CHAT_TITLE_SUFFIX):
                continue
            if not self.overlaps(window, game):
                continue
            if ((self.style(window) or 0) & WS_EX_TOPMOST or window in managed) and self.belongs_to_host(window):
                owners.add(window)

        overlays = set(owners)
        for touch in self.windows_by_class(TOUCH_CLASS, TOUCH_TITLE):
            if not self.overlaps(touch, game):
                continue
            owner = self.capture.window(self.get_window(touch.handle, GW_OWNER))
            if owner is not None and owner in owners and owner.process_id == touch.process_id:
                overlays.add(touch)
        return overlays


@dataclass
class OverlayStyle:
    original_passthrough: int | None = None
    lowered: bool = False


class GameMousePassthrough:
    def __init__(self, desktop: DesktopWindows, game_executable: str):
        self.desktop = desktop
        self.game_executable = game_executable
        self.foreground: Window | None = None
        self.game: Window | None = None
        self.overlays: dict[Window, OverlayStyle] = {}
        self.rescan_at = 0.0

    @classmethod
    def for_current_host(cls, game_executable: str) -> GameMousePassthrough | None:
        if sys.platform == "win32" and (executable := desktop_executable(sys.executable)):
            return cls(DesktopWindows(windows_api(), executable), game_executable)
        return None

    def _restore_overlay(self, window: Window):
        previous = self.overlays[window]
        if previous.original_passthrough is not None and (style := self.desktop.style(window)) is not None:
            restored = (style & ~MOUSE_PASSTHROUGH) | previous.original_passthrough
            if restored != style:
                self.desktop.set_style(window, restored)
        if previous.lowered:
            self.desktop.restore_chat(window)
        self.overlays.pop(window)

    def restore(self):
        failure = None
        for overlay in tuple(self.overlays):
            try:
                self._restore_overlay(overlay)
            except OSError as error:
                failure = error
        if failure is not None:
            raise failure

    def update(self, enabled: bool, now: float) -> bool:
        api = self.desktop.capture
        foreground = api.foreground() if enabled else None
        if foreground != self.foreground:
            self.restore()
            self.foreground = foreground
            self.game = None
            self.rescan_at = 0.0
        if foreground is None:
            return False
        if now >= self.rescan_at:
            self.rescan_at = now + 0.25
            # The board can acquire its title after its foreground window is created.
            if not is_board_target(api, foreground, self.game_executable):
                self.restore()
                self.game = None
                return False
            self.game = foreground
            visible = self.desktop.visible_overlays(foreground, self.overlays.keys())
            for disappeared in self.overlays.keys() - visible:
                self._restore_overlay(disappeared)
            for overlay in visible:
                self.overlays.setdefault(overlay, OverlayStyle())
        if self.game is None or api.foreground() != self.game:
            return False
        protected = bool(self.overlays)
        for overlay in tuple(self.overlays):
            style = self.desktop.style(overlay)
            if style is None:
                self.overlays.pop(overlay)
                protected = False
                continue
            previous = self.overlays[overlay]
            if previous.original_passthrough is None:
                previous.original_passthrough = style & MOUSE_PASSTHROUGH
            if not previous.lowered or style & WS_EX_TOPMOST:
                if self.desktop.lower_chat(overlay):
                    previous.lowered = True
                    style = self.desktop.style(overlay)
                    if style is None:
                        self.overlays.pop(overlay)
                        protected = False
                        continue
            added = MOUSE_PASSTHROUGH & ~style
            if added:
                if not self.desktop.set_style(overlay, style | added):
                    protected = False
                    continue
        return protected


class GameInputMonitor:
    def __init__(self, session: CompanionSession, logger):
        self.session = session
        self.logger = logger
        self._shutdown = Event()
        self._thread: Thread | None = None

    def start(self):
        if sys.platform == "win32" and not self.session.path_error:
            if self._thread is not None and self._thread.is_alive():
                # A thread left over from a slow stop would otherwise resume once the event clears.
                return
            self._shutdown.clear()
            self._thread = Thread(target=self._watch_game_input, name="jcc-desktop-input", daemon=True)
            self._thread.start()

    async def stop(self):
        self._shutdown.set()
        if self._thread is not None:
            await asyncio.to_thread(self._thread.join, 2.0)
            if not self._thread.is_alive():
                self._thread = None

    def _watch_game_input(self):
        session = self.session
        guard = None
        protected = False
        try:
            guard = GameMousePassthrough.for_current_host(session.game_executable)
            if guard is None:
                with session.lock:
                    session.input_issue = "host_layout"
                self.logger.info("猫娘计划版本或安装目录与桌宠鼠标放行不匹配")
                return
            self.logger.info("金铲铲桌宠鼠标穿透已就绪")
            while not self._shutdown.is_set():
                now = time.monotonic()
                with session.lock:
                    active = session.input_enabled
                try:
                    current = guard.update(active, now)
                except OSError as error:
                    with session.lock:
                        first_failure = session.input_issue != "failed"
                        session.input_issue = "failed"
                        session.input_game_pid = None
                    if first_failure:
                        detail = getattr(error, "winerror", None) or type(error).__name__
                        self.logger.warning(f"金铲铲桌宠鼠标放行遇到临时错误，正在重试（{detail}）")
                    protected = False
                    self._shutdown.wait(INPUT_RETRY_SECONDS)
                    continue
                if current != protected:
                    self.logger.info("金铲铲桌宠正在放行鼠标" if current else "金铲铲桌宠已恢复鼠标交互")
                    protected = current
                with session.lock:
                    session.input_game_pid = guard.game.process_id if current and guard.game else None
                    session.input_issue = ""
                self._shutdown.wait(0.05 if active else 0.25)
        except OSError as error:
            with session.lock:
                session.input_issue = "failed"
            detail = getattr(error, "winerror", None) or type(error).__name__
            self.logger.warning(f"金铲铲桌宠鼠标穿透不可用（{detail}）")
        except Exception as error:
            # Any other failure ends the thread, so the panel must not keep showing protection as active.
            with session.lock:
                session.input_issue = "failed"
            self.logger.warning(f"金铲铲桌宠鼠标穿透意外停止（{type(error).__name__}）")
        finally:
            with session.lock:
                session.input_game_pid = None
            if guard is not None:
                for _ in range(3):
                    try:
                        guard.restore()
                        break
                    except OSError:
                        # The shutdown event is usually already set here, so waiting on it would not pause.
                        time.sleep(0.05)
                else:
                    with session.lock:
                        session.input_issue = "failed"
                    self.logger.warning("金铲铲未能恢复桌宠鼠标设置")
