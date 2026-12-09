"""Select the current chat mode and quietly pass changes to the character."""

from __future__ import annotations

import asyncio
import sys
import time
from dataclasses import dataclass
from threading import Lock
from typing import TYPE_CHECKING

from .game_process import running_game
from .game_profiles import JCC_PROFILE, GameProfile, configured_profiles, find_profile
from .prompts import (
    DAILY_CHAT_GUIDE,
    GAME_CHAT_GUIDE,
    JCC_GAME_CHAT_GUIDE,
    LIVE_DIALOGUE_GUIDE,
    OTHER_GAME_CHAT_GUIDE,
)

if TYPE_CHECKING:
    from plugin.sdk.plugin import NekoPluginBase

CHAT_MODES = ("auto", "game", "daily")
CHAT_MODE_SETTING = "companion.game_chat_mode"
CHAT_GAME_SETTING = "companion.game_chat_game"
CHAT_MODE_PARAMETER = {"type": "string", "enum": list(CHAT_MODES)}
CHAT_GAME_PARAMETER = {
    "type": "string",
    "maxLength": 40,
    "description": "game_mode=game 时可填玩家说的游戏名，例如 金铲铲之战、英雄联盟、原神。没说时省略。",
}
EXIT_GRACE_SECONDS = 6.0
# If the process list stays unreadable this long, stop assuming the game is still open.
UNKNOWN_EXIT_SECONDS = 60.0
DELIVERY_RETRY_SECONDS = 10.0
# Used for manual game chat when the player has not named a game and none is running.
ANY_GAME = GameProfile("game", "游戏")


@dataclass(frozen=True)
class ChatTransition:
    before: str | None
    after: str | None

    def left(self, game: str) -> bool:
        return self.before == game and self.after != game

    def entered(self, game: str) -> bool:
        return self.after == game and self.before != game


def game_guide(profile: GameProfile | None) -> str:
    if profile is None:
        return DAILY_CHAT_GUIDE
    guide = GAME_CHAT_GUIDE
    if profile.id == JCC_PROFILE.id:
        guide += JCC_GAME_CHAT_GUIDE
    elif profile is not ANY_GAME:
        guide += OTHER_GAME_CHAT_GUIDE.format(name=profile.name)
    return guide + LIVE_DIALOGUE_GUIDE


class GameChat:
    def __init__(self, host: NekoPluginBase):
        self.host = host
        self.preference = "auto"
        self.profiles: tuple[GameProfile, ...] = configured_profiles({})
        self.manual_game: GameProfile | None = None
        self.detected_game: str | None = None
        self.check_unavailable = False
        self.notices = True
        self._missing_since: float | None = None
        self._unknown_since: float | None = None
        self._submitted: str | None = None
        self._retry_at = 0.0
        self._closed = False
        self._lock = Lock()

    def configure(self, settings: dict) -> None:
        preference = settings.get("game_chat_mode")
        if preference in CHAT_MODES:
            self.preference = preference
        self.profiles = configured_profiles(settings)
        self.manual_game = find_profile(self.profiles, settings.get("game_chat_game"))
        self.notices = settings.get("game_chat_notice") is not False

    @property
    def process_detected(self) -> bool:
        return self.detected_game is not None

    def _profile(self, game_id: str | None) -> GameProfile | None:
        return next((profile for profile in self.profiles if profile.id == game_id), None)

    @property
    def current(self) -> GameProfile | None:
        if self.preference == "daily":
            return None
        detected = self._profile(self.detected_game)
        if self.preference == "game":
            return self.manual_game or detected or ANY_GAME
        return detected

    @property
    def active(self) -> bool:
        return self.current is not None

    def _key(self) -> str:
        current = self.current
        return current.id if current else "daily"

    def resolve_game(self, value: object) -> GameProfile | None:
        return find_profile(self.profiles, value)

    def reply_guidance(self) -> str:
        with self._lock:
            return game_guide(self.current) if self.active else ""

    def playing_jcc(self) -> bool:
        with self._lock:
            current = self.current
            return current is not None and current.id == JCC_PROFILE.id

    def view(self) -> dict:
        with self._lock:
            current = self.current
            detected = self._profile(self.detected_game)
            return {
                "preference": self.preference,
                "active": current is not None,
                "detection_available": sys.platform == "win32" and not self.check_unavailable,
                "game": current.view() if current else None,
                "detected_game": detected.view() if detected else None,
                "manual_game": self.manual_game.view() if self.manual_game else None,
                "games": [profile.view() for profile in self.profiles],
            }

    def select(self, preference: str, role: str, game: GameProfile | None = None) -> dict:
        with self._lock:
            if self.preference != preference or (game is not None and game != self.manual_game):
                self.preference = preference
                if game is not None:
                    self.manual_game = game
                self._retry_at = 0.0
            self._sync(role, time.monotonic())
            current = self.current
        state = self.view()
        labels = {"auto": "自动", "game": "游戏", "daily": "日常"}
        if current is None:
            effective = "日常聊天"
        elif current is ANY_GAME:
            effective = "游戏聊天"
        else:
            effective = f"游戏聊天（{current.name}）"
        return {
            "game_chat": state,
            "message": f"已选择「{labels[preference]}」，当前是{effective}。",
            "answer_guide": game_guide(current),
        }

    def _observe(self, game: str | None, certain: bool, now: float) -> None:
        self.check_unavailable = not certain
        if not certain:
            self._missing_since = None
            if self.detected_game is None:
                self._unknown_since = None
            elif self._unknown_since is None:
                self._unknown_since = now
            elif now - self._unknown_since >= UNKNOWN_EXIT_SECONDS:
                self.detected_game = None
                self._unknown_since = None
            return
        self._unknown_since = None
        if game is not None:
            self._missing_since = None
            self.detected_game = game
        elif self.detected_game is not None:
            if self._missing_since is None:
                self._missing_since = now
            elif now - self._missing_since >= EXIT_GRACE_SECONDS:
                self.detected_game = None
                self._missing_since = None

    async def refresh(self, role: str) -> ChatTransition | None:
        """Poll the process list; return the change of current game, if any."""
        game, certain = None, False
        check_failure = None
        if sys.platform == "win32":
            try:
                game, certain = await asyncio.to_thread(running_game, self.profiles)
            except OSError as error:
                check_failure = type(error).__name__
        with self._lock:
            if self._closed:
                return None
            if check_failure and not self.check_unavailable:
                self.host.logger.warning(f"游戏进程暂时无法检查（{check_failure}）")
            now = time.monotonic()
            before = self.current
            self._observe(game, certain, now)
            after = self.current
            if before == after:
                self._sync(role, now)
                return None
            self._retry_at = 0.0
            self._sync(role, now)
            if self.preference == "auto":
                self._announce(role, after)
            return ChatTransition(before.id if before else None, after.id if after else None)

    def close(self, role: str) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            if self._submitted not in (None, "daily"):
                self._send(role, DAILY_CHAT_GUIDE)

    def _sync(self, role: str, now: float) -> None:
        key = self._key()
        if self._closed or self._submitted == key or now < self._retry_at:
            return
        if self._send(role, game_guide(self.current)):
            self._submitted = key
        else:
            self._retry_at = now + DELIVERY_RETRY_SECONDS

    def _announce(self, role: str, current: GameProfile | None) -> None:
        if not self.notices:
            return
        text = f"已切到游戏聊天（{current.name}）。" if current else "游戏已关闭，回到日常聊天。"
        try:
            self.host.push_message(
                source=self.host.plugin_id,
                target_lanlan=role,
                visibility=["hud"],
                ai_behavior="blind",
                coalesce_key="jcc-game-chat-notice",
                parts=[{"type": "text", "text": text}],
            )
        except Exception as error:
            self.host.logger.warning(f"游戏聊天切换提示未显示（{type(error).__name__}）")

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
