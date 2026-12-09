"""Select the current chat mode and quietly pass changes to the character."""

from __future__ import annotations

import asyncio
import sys
import time
from threading import Lock
from typing import TYPE_CHECKING

from .game_process import configured_game_paths, game_process_running
from .prompts import DAILY_CHAT_GUIDE, GAME_CHAT_GUIDE

if TYPE_CHECKING:
    from plugin.sdk.plugin import NekoPluginBase

CHAT_MODES = ("auto", "game", "daily")
CHAT_MODE_SETTING = "companion.game_chat_mode"
CHAT_MODE_PARAMETER = {"type": "string", "enum": list(CHAT_MODES)}
EXIT_GRACE_SECONDS = 6.0
DELIVERY_RETRY_SECONDS = 10.0


class GameChat:
    def __init__(self, host: NekoPluginBase):
        self.host = host
        self.preference = "auto"
        self.extra_paths: frozenset[str] = frozenset()
        self.process_detected = False
        self.check_unavailable = False
        self._missing_since: float | None = None
        self._submitted: bool | None = None
        self._retry_at = 0.0
        self._closed = False
        self._lock = Lock()

    def configure(self, settings: dict) -> None:
        preference = settings.get("game_chat_mode")
        if preference in CHAT_MODES:
            self.preference = preference
        self.extra_paths = configured_game_paths(settings.get("game_chat_executables"))

    @property
    def active(self) -> bool:
        return self.preference == "game" or (self.preference == "auto" and self.process_detected)

    def reply_guidance(self) -> str:
        with self._lock:
            return GAME_CHAT_GUIDE if self.active else ""

    def view(self) -> dict:
        with self._lock:
            return {
                "preference": self.preference,
                "active": self.active,
                "detection_available": sys.platform == "win32" and not self.check_unavailable,
            }

    def select(self, preference: str, role: str) -> dict:
        with self._lock:
            if self.preference != preference:
                self.preference = preference
                self._retry_at = 0.0
            self._sync(role, time.monotonic())
        state = self.view()
        labels = {"auto": "自动", "game": "游戏", "daily": "日常"}
        effective = "游戏聊天" if state["active"] else "日常聊天"
        return {
            "game_chat": state,
            "message": f"已选择「{labels[preference]}」，当前是{effective}。",
            "answer_guide": GAME_CHAT_GUIDE if state["active"] else DAILY_CHAT_GUIDE,
        }

    def _observe(self, running: bool | None, now: float) -> None:
        self.check_unavailable = running is None
        if running is not False:
            self._missing_since = None
            if running:
                self.process_detected = True
        elif self.process_detected:
            if self._missing_since is None:
                self._missing_since = now
            elif now - self._missing_since >= EXIT_GRACE_SECONDS:
                self.process_detected = False
                self._missing_since = None

    async def refresh(self, role: str) -> None:
        running = None
        check_failure = None
        if sys.platform == "win32":
            try:
                running = await asyncio.to_thread(game_process_running, self.extra_paths)
            except OSError as error:
                check_failure = type(error).__name__
        with self._lock:
            if self._closed:
                return
            if check_failure and not self.check_unavailable:
                self.host.logger.warning(f"游戏进程暂时无法检查（{check_failure}）")
            now = time.monotonic()
            was_active = self.active
            self._observe(running, now)
            if self.active != was_active:
                self._retry_at = 0.0
            self._sync(role, now)

    def close(self, role: str) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            if self._submitted is True:
                self._send(role, DAILY_CHAT_GUIDE)

    def _sync(self, role: str, now: float) -> None:
        active = self.active
        if self._closed or self._submitted == active or now < self._retry_at:
            return
        if self._send(role, GAME_CHAT_GUIDE if active else DAILY_CHAT_GUIDE):
            self._submitted = active
        else:
            self._retry_at = now + DELIVERY_RETRY_SECONDS

    def _send(self, role: str, guide: str) -> bool:
        try:
            result = self.host.push_message(
                source=self.host.plugin_id,
                target_lanlan=role,
                visibility=[],
                ai_behavior="read",
                coalesce_key="jcc-game-chat",
                parts=[{"type": "text", "text": guide}],
            )
            if result.get("submitted") is True:
                return True
        except Exception as error:
            self.host.logger.warning(f"游戏聊天模式提示提交失败（{type(error).__name__}）")
            return False
        self.host.logger.warning("游戏聊天模式提示提交失败")
        return False
