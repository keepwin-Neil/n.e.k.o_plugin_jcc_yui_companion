"""Capture a verified foreground window using the Windows window handle."""

from __future__ import annotations

import ctypes
import io
import ntpath
import re
import sys
from ctypes import wintypes
from dataclasses import dataclass
from functools import cache

from .look_feedback import LOOK_TEXT, LookStatus

RENDERER_TITLE = "jkchess_hd"
RENDERER_EXECUTABLE = RENDERER_TITLE + ".exe"
GAME_TITLE = re.compile(
    r"^(?:金铲铲之战|金鏟鏟之戰)(?:$|[\s（(\[【\-—_:：]|PC|电脑版|電腦版|端游)",
    re.IGNORECASE,
)
GAME_PATH_NAME = re.compile(r"金[铲鏟][铲鏟]|spatula|^jcc(?:client|game|pc|[_.-]|$)", re.IGNORECASE)
PC_LAUNCHER_NAME = re.compile(
    r"^(?:金铲铲之战|金鏟鏟之戰)\s*(?:pc\s*版|电脑版|電腦版)(?:$|[\s（(\[【\-—_:：])",
    re.IGNORECASE,
)


class CaptureUnavailable(Exception):
    def __init__(self, status: LookStatus):
        self.status = status
        super().__init__(LOOK_TEXT[status])


class MouseBusy(CaptureUnavailable):
    pass


@dataclass(frozen=True)
class Window:
    handle: int
    process_id: int


@dataclass(frozen=True)
class Frame:
    jpeg: bytes
    fingerprint: bytes
    window: Window


class Windows:
    def __init__(self):
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.foreground_window = user32.GetForegroundWindow
        self.foreground_window.argtypes = []
        self.foreground_window.restype = wintypes.HWND
        self.is_iconic = user32.IsIconic
        self.is_iconic.argtypes = [wintypes.HWND]
        self.is_iconic.restype = wintypes.BOOL
        self.is_visible = user32.IsWindowVisible
        self.is_visible.argtypes = [wintypes.HWND]
        self.is_visible.restype = wintypes.BOOL
        self.enum_window_callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        self.enum_windows = user32.EnumWindows
        self.enum_windows.argtypes = [self.enum_window_callback, wintypes.LPARAM]
        self.enum_windows.restype = wintypes.BOOL
        self.get_pid = user32.GetWindowThreadProcessId
        self.get_pid.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        self.get_pid.restype = wintypes.DWORD
        self.get_title = user32.GetWindowTextW
        self.get_title.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        self.get_title.restype = ctypes.c_int
        self.get_key_state = user32.GetAsyncKeyState
        self.get_key_state.argtypes = [ctypes.c_int]
        self.get_key_state.restype = wintypes.SHORT
        self.open_process = kernel32.OpenProcess
        self.open_process.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        self.open_process.restype = wintypes.HANDLE
        self.query_process_path = kernel32.QueryFullProcessImageNameW
        self.query_process_path.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
        ]
        self.query_process_path.restype = wintypes.BOOL
        self.close_handle = kernel32.CloseHandle
        self.close_handle.argtypes = [wintypes.HANDLE]
        self.close_handle.restype = wintypes.BOOL

    def window(self, hwnd: int) -> Window | None:
        if not hwnd:
            return None
        pid = wintypes.DWORD()
        if not self.get_pid(hwnd, ctypes.byref(pid)) or not pid.value:
            return None
        return Window(hwnd, pid.value)

    def foreground(self) -> Window | None:
        hwnd = self.foreground_window()
        return self.window(hwnd) if hwnd and not self.is_iconic(hwnd) else None

    def visible_windows(self) -> list[Window]:
        windows = []

        @self.enum_window_callback
        def collect(hwnd, _):
            if self.is_visible(hwnd) and (window := self.window(hwnd)) is not None:
                windows.append(window)
            return True

        ctypes.set_last_error(0)
        if not self.enum_windows(collect, 0) and (error := ctypes.get_last_error()):
            raise ctypes.WinError(error)
        return windows

    def mouse_button_down(self) -> bool:
        return any(self.get_key_state(button) & 0x8000 for button in (1, 2, 4))

    def title(self, window: Window) -> str:
        title = ctypes.create_unicode_buffer(512)
        self.get_title(window.handle, title, len(title))
        return title.value

    def executable(self, window: Window) -> str:
        return self.process_executable(window.process_id)

    def process_executable(self, process_id: int) -> str:
        process = self.open_process(0x1000, False, process_id)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not process:
            return ""
        try:
            path = ctypes.create_unicode_buffer(32768)
            size = wintypes.DWORD(len(path))
            if self.query_process_path(process, 0, path, ctypes.byref(size)):
                return path.value
            return ""
        finally:
            self.close_handle(process)


@cache
def windows_api() -> Windows:
    return Windows()


def normalize_executable(path: str) -> str:
    return ntpath.normcase(ntpath.normpath(path.strip().strip('"')))


def is_pc_launcher(executable: str) -> bool:
    name = ntpath.splitext(ntpath.basename(executable))[0]
    return bool(PC_LAUNCHER_NAME.match(name))


def is_launcher_renderer(path: str, launcher_path: str) -> bool:
    if not is_pc_launcher(launcher_path):
        return False
    launcher_folder = ntpath.dirname(launcher_path)
    renderer = ntpath.join("game", "x64", "package", RENDERER_EXECUTABLE)
    return path in (
        ntpath.join(launcher_folder, renderer),
        ntpath.join(ntpath.dirname(launcher_folder), renderer),
    )


def is_game_window(title: str, executable: str, configured_path: str = "") -> bool:
    if not executable:
        return False
    path = normalize_executable(executable)
    is_renderer = ntpath.basename(path) == RENDERER_EXECUTABLE
    if configured_path:
        if path == configured_path:
            return True
        if not (is_renderer and is_launcher_renderer(path, configured_path)):
            return False
    title = title.strip()
    if title.casefold() == RENDERER_TITLE:
        return is_renderer
    if not GAME_TITLE.match(title):
        return False
    return is_renderer or any(GAME_PATH_NAME.search(part) for part in path.split("\\")[-6:])


def game_window_executable(api: Windows, window: Window, configured_path: str) -> str:
    title = api.title(window).strip()
    if not configured_path and title.casefold() != RENDERER_TITLE and not GAME_TITLE.match(title):
        return ""
    executable = api.executable(window)
    return normalize_executable(executable) if is_game_window(title, executable, configured_path) else ""


def is_board_target(api: Windows, window: Window, configured_path: str) -> bool:
    executable = game_window_executable(api, window, configured_path)
    return bool(executable and not is_pc_launcher(executable))


def is_current_board_window(window: Window, configured_path: str) -> bool:
    api = windows_api()
    if api.window(window.handle) != window or not api.is_visible(window.handle):
        return False
    foreground = api.foreground()
    # Switching back to chat is fine. A different game window supersedes the capture.
    return foreground in (None, window) or not game_window_executable(api, foreground, configured_path)


def capture_game(configured_path: str = "") -> Frame | None:
    if sys.platform != "win32":
        raise CaptureUnavailable(LookStatus.WINDOWS_REQUIRED)

    api = windows_api()
    window = api.foreground()
    executable = game_window_executable(api, window, configured_path) if window else ""
    if not executable:
        return None
    if is_pc_launcher(executable):
        raise CaptureUnavailable(LookStatus.LAUNCHER)

    from PIL import Image, ImageGrab

    if api.foreground() != window:
        return None
    if api.mouse_button_down():
        raise MouseBusy(LookStatus.MOUSE_BUSY)
    try:
        with ImageGrab.grab(window=window.handle) as screenshot:
            if api.foreground() != window:
                return None
            if api.mouse_button_down():
                raise MouseBusy(LookStatus.MOUSE_BUSY)
            if screenshot.width < 320 or screenshot.height < 180:
                raise CaptureUnavailable(LookStatus.SMALL_WINDOW)
            screenshot.thumbnail((1280, 1280), Image.Resampling.LANCZOS)
            with screenshot.convert("RGB") as image, io.BytesIO() as output:
                with image.resize((24, 14), Image.Resampling.BOX).convert("L") as sample:
                    low, high = sample.getextrema()
                    if high - low < 12:
                        raise CaptureUnavailable(LookStatus.DARK_FRAME)
                    fingerprint = sample.tobytes()
                image.save(output, "JPEG", quality=84)
                return Frame(jpeg=output.getvalue(), fingerprint=fingerprint, window=window)
    except (OSError, TypeError, ValueError) as error:
        raise CaptureUnavailable(LookStatus.CAPTURE_ERROR) from error
