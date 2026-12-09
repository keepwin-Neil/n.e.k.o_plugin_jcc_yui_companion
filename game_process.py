"""Read Windows process identity for automatic game-chat switching."""

from __future__ import annotations

import ctypes
import ntpath
import os
from ctypes import wintypes
from functools import cache

from .capture import normalize_executable, windows_api
from .game_profiles import JCC_PROFILE, GameProfile


class ProcessEntry(ctypes.Structure):
    _fields_ = (
        ("session_id", wintypes.DWORD),
        ("process_id", wintypes.DWORD),
        ("name", wintypes.LPWSTR),
        ("user_sid", wintypes.LPVOID),
    )


class WindowsProcesses:
    def __init__(self):
        wts = ctypes.WinDLL("wtsapi32", use_last_error=True)
        self.enumerate = wts.WTSEnumerateProcessesW
        self.enumerate.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD,
            ctypes.POINTER(ctypes.POINTER(ProcessEntry)), ctypes.POINTER(wintypes.DWORD),
        ]
        self.enumerate.restype = wintypes.BOOL
        self.release = wts.WTSFreeMemory
        self.release.argtypes = [wintypes.LPVOID]
        self.release.restype = None
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        session_id = kernel.ProcessIdToSessionId
        session_id.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
        session_id.restype = wintypes.BOOL
        session = wintypes.DWORD()
        if not session_id(os.getpid(), ctypes.byref(session)):
            raise ctypes.WinError(ctypes.get_last_error())
        self.own_session = session.value

    def matching(self, names: set[str]) -> dict[int, str]:
        entries = ctypes.POINTER(ProcessEntry)()
        count = wintypes.DWORD()
        if not self.enumerate(None, 0, 1, ctypes.byref(entries), ctypes.byref(count)):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            matches = {}
            for index in range(count.value):
                entry = entries[index]
                if entry.session_id == self.own_session and (name := (entry.name or "").casefold()) in names:
                    matches[entry.process_id] = name
            return matches
        finally:
            self.release(entries)


@cache
def windows_processes() -> WindowsProcesses:
    return WindowsProcesses()


def configured_game_paths(value: object) -> frozenset[str]:
    paths = set()
    for item in value if isinstance(value, list) else []:
        if not isinstance(item, str) or not item.strip():
            continue
        path = normalize_executable(item)
        drive, tail = ntpath.splitdrive(path)
        if drive and tail.startswith("\\") and tail.endswith(".exe"):
            paths.add(path)
    return frozenset(paths)


def running_game(profiles: tuple[GameProfile, ...]) -> tuple[str | None, bool]:
    """Return the first running game in profile order and whether the answer is certain.

    ``(None, False)`` means a candidate process exists but its image path could not be read.
    """
    names = set()
    for profile in profiles:
        names |= profile.executables
        names |= {ntpath.basename(path) for path in profile.paths}
    if not names:
        return None, True
    processes = windows_processes().matching(names)
    running_names = set(processes.values())
    image_paths: dict[int, str] = {}
    uncertain = False
    for profile in profiles:
        if profile.executables & running_names:
            return profile.id, True
        wanted = {ntpath.basename(path) for path in profile.paths}
        for pid, name in processes.items():
            if name not in wanted:
                continue
            if pid not in image_paths:
                image_paths[pid] = windows_api().process_executable(pid) or ""
            if not image_paths[pid]:
                uncertain = True
            elif normalize_executable(image_paths[pid]) in profile.paths:
                return profile.id, True
    return None, not uncertain


def game_process_running(extra_paths: frozenset[str]) -> bool | None:
    profiles = (JCC_PROFILE, GameProfile("paths", "", paths=frozenset(extra_paths)))
    game, certain = running_game(profiles)
    if game:
        return True
    return False if certain else None
