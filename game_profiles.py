"""Name the games that game chat can recognise from running processes."""

from __future__ import annotations

import ntpath
import re
from dataclasses import dataclass

from .capture import RENDERER_EXECUTABLE, normalize_executable

JCC_GAME = "jcc"
CUSTOM_PREFIX = "custom:"
MAX_GAME_NAME = 40


@dataclass(frozen=True)
class GameProfile:
    id: str
    name: str
    # Lower-case image names that identify the game wherever it is installed.
    executables: frozenset[str] = frozenset()
    # Normalised full paths. A process only matches when its image path is identical.
    paths: frozenset[str] = frozenset()
    # True when this plugin has game-specific tools (only 金铲铲之战 today).
    coached: bool = False

    def view(self) -> dict:
        return {"id": self.id, "name": self.name, "coached": self.coached}


JCC_PROFILE = GameProfile(JCC_GAME, "金铲铲之战", frozenset({RENDERER_EXECUTABLE.casefold()}), coached=True)

# Distinctive game client image names. Launchers and shared engine names are left out on purpose,
# so opening a store or launcher alone keeps daily chat.
COMMON_GAMES = (
    GameProfile("lol", "英雄联盟", frozenset({"league of legends.exe"})),
    GameProfile("valorant", "无畏契约", frozenset({"valorant-win64-shipping.exe"})),
    GameProfile("cs2", "反恐精英 2", frozenset({"cs2.exe"})),
    GameProfile("dota2", "Dota 2", frozenset({"dota2.exe"})),
    GameProfile("genshin", "原神", frozenset({"yuanshen.exe", "genshinimpact.exe"})),
    GameProfile("starrail", "崩坏：星穹铁道", frozenset({"starrail.exe"})),
    GameProfile("zzz", "绝区零", frozenset({"zenlesszonezero.exe"})),
    GameProfile("naraka", "永劫无间", frozenset({"narakabladepoint.exe"})),
    GameProfile("pubg", "绝地求生", frozenset({"tslgame.exe"})),
    GameProfile("overwatch", "守望先锋", frozenset({"overwatch.exe"})),
    GameProfile("apex", "Apex 英雄", frozenset({"r5apex.exe"})),
    GameProfile("hearthstone", "炉石传说", frozenset({"hearthstone.exe"})),
    GameProfile("wow", "魔兽世界", frozenset({"wow.exe"})),
)


def clean_game_name(value: object) -> str:
    if not isinstance(value, str):
        return ""
    name = re.sub(r"[\s　]+", " ", value).strip(" 《》「」\"'")
    return name[:MAX_GAME_NAME]


def _executable(item: object) -> tuple[str, str] | None:
    """Return ("name", value) for a bare image name or ("path", value) for a full path."""
    if not isinstance(item, str) or not item.strip():
        return None
    path = normalize_executable(item)
    if not path.endswith(".exe"):
        return None
    drive, tail = ntpath.splitdrive(path)
    if drive and tail.startswith("\\"):
        return "path", path
    if "\\" in path or "/" in path or drive:
        return None
    return "name", path.casefold()


def _profile(index: int, name: str, executables: object) -> GameProfile | None:
    names, paths = set(), set()
    for item in executables if isinstance(executables, list) else []:
        parsed = _executable(item)
        if parsed is None:
            continue
        (names if parsed[0] == "name" else paths).add(parsed[1])
    names.discard(RENDERER_EXECUTABLE.casefold())
    if not names and not paths:
        return None
    if not name:
        first = sorted(names)[0] if names else ntpath.basename(sorted(paths)[0])
        name = ntpath.splitext(first)[0]
    return GameProfile(f"user{index}", clean_game_name(name) or "其他游戏", frozenset(names), frozenset(paths))


def configured_profiles(settings: dict) -> tuple[GameProfile, ...]:
    """Build the detection order: 金铲铲之战, games the player added, then common games."""
    profiles = [JCC_PROFILE]
    entries = settings.get("game_profiles")
    for entry in entries if isinstance(entries, list) else []:
        if isinstance(entry, dict):
            profile = _profile(len(profiles), clean_game_name(entry.get("name")), entry.get("executables"))
            if profile:
                profiles.append(profile)
    # Older settings listed full paths only. Each one stays its own game.
    legacy = settings.get("game_chat_executables")
    for item in legacy if isinstance(legacy, list) else []:
        parsed = _executable(item)
        if parsed and parsed[0] == "path":
            profile = _profile(len(profiles), "", [item])
            if profile:
                profiles.append(profile)
    if settings.get("auto_detect_common_games") is not False:
        profiles.extend(COMMON_GAMES)
    return tuple(profiles)


def find_profile(profiles: tuple[GameProfile, ...], value: object) -> GameProfile | None:
    """Match a profile id or a name the player said; unknown names become a custom game."""
    name = clean_game_name(value)
    if not name:
        return None
    folded = name.casefold()
    for profile in profiles:
        if folded in (profile.id.casefold(), profile.name.casefold()):
            return profile
    if folded in ("金铲铲", "jcc", "金鏟鏟", "金鏟鏟之戰"):
        return JCC_PROFILE
    if folded.startswith(CUSTOM_PREFIX):
        name = clean_game_name(name[len(CUSTOM_PREFIX):])
        if not name:
            return None
    return GameProfile(CUSTOM_PREFIX + name, name)
