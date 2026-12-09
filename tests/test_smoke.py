import json
import tomllib
from pathlib import Path

from plugin.plugins.jcc_yui_companion import YuiJccCompanion
from plugin.plugins.jcc_yui_companion.capture import is_game_window, normalize_executable
from plugin.plugins.jcc_yui_companion.look_feedback import LOOK_TEXT, VISION_NOTICE, LookStatus
from plugin.plugins.jcc_yui_companion.personas import PERSONAS
from plugin.plugins.jcc_yui_companion.reactions import OUTCOMES
from plugin.sdk.plugin import NekoPluginBase

ROOT = Path(__file__).resolve().parents[1]


def test_manifest_loads_sdk_entrypoint() -> None:
    manifest = tomllib.loads((ROOT / "plugin.toml").read_text(encoding="utf-8"))

    assert manifest["plugin"]["id"] == "jcc_yui_companion"
    assert manifest["plugin"]["entry"] == "plugin.plugins.jcc_yui_companion:YuiJccCompanion"
    assert issubclass(YuiJccCompanion, NekoPluginBase)
    panels = {panel["id"]: panel for panel in manifest["plugin"]["ui"]["panel"]}
    assert set(panels) == {"main", "tactics"}
    assert all((ROOT / panel["entry"]).is_file() for panel in panels.values())


def test_manifest_lists_panel_actions_when_the_host_falls_back_from_package_metadata() -> None:
    plugin = tomllib.loads((ROOT / "plugin.toml").read_text(encoding="utf-8"))["plugin"]
    entries = {entry["id"] for entry in plugin["entries"]}
    assert entries == {
        "companion_control", "set_launch_invitation", "set_companion_persona", "answer_launch_invitation",
        "set_game_chat_mode",
        "tactics_lineups", "tactics_equipment", "tactics_reaction", "tactics_ask_reaction",
        "tactics_search", "tactics_refresh_catalogue",
        "tactics_pick_lineup", "tactics_ask_lineup", "tactics_videos", "tactics_matchup",
    }
    assert all(callable(getattr(YuiJccCompanion, entry, None)) for entry in entries)


def test_review_permissions_and_defaults() -> None:
    manifest = tomllib.loads((ROOT / "plugin.toml").read_text(encoding="utf-8"))
    defaults = tomllib.loads((ROOT / "config.example.toml").read_text(encoding="utf-8"))

    assert manifest["plugin_runtime"]["auto_start"] is False
    assert manifest["plugin_runtime"]["timeout"] == 30
    assert defaults["companion"]["game_executable"] == ""
    assert defaults["companion"]["game_chat_mode"] == "auto"
    assert defaults["companion"]["game_chat_executables"] == []
    assert manifest["permissions"]["require"]["system.network:connect"]["hosts"] == [
        "jcc.qq.com",
        "game.gtimg.cn",
        "api.bilibili.com",
    ]


def test_license_and_version_match_between_repository_and_manifest() -> None:
    manifest_text = (ROOT / "plugin.toml").read_text(encoding="utf-8")
    manifest = tomllib.loads(manifest_text)["plugin"]
    metadata = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert manifest["version"] == metadata["version"]
    assert metadata["license"] == "Apache-2.0"
    assert f"# SPDX-License-Identifier: {metadata['license']}" in manifest_text.splitlines()
    assert metadata["license-files"] == ["LICENSE"]
    assert "Version 2.0, January 2004" in (ROOT / "LICENSE").read_text(encoding="utf-8")


def test_game_window_needs_matching_executable() -> None:
    game = r"C:\Games\金铲铲之战\game\x64\package\jkchess_hd.exe"
    browser = r"C:\Program Files\Browser\browser.exe"

    assert is_game_window("jkchess_hd", game)
    assert not is_game_window("金铲铲之战", browser)
    assert not is_game_window("jkchess_hd", game, normalize_executable(r"D:\OtherGame\board.exe"))


def test_panel_locales_cover_dynamic_statuses_and_personas() -> None:
    english, chinese = (
        json.loads((ROOT / "i18n" / f"{locale}.json").read_text(encoding="utf-8"))
        for locale in ("en", "zh-CN")
    )
    assert english.keys() == chinese.keys()
    assert {f"look.{status.value}" for status in LookStatus} <= english.keys()
    assert {status: chinese[f"look.{status.value}"] for status in LookStatus} == LOOK_TEXT
    assert {f"persona.{persona}.{field}" for persona in PERSONAS for field in ("label", "preview", "approach")} <= english.keys()
    assert {f"tactics.reaction.{persona}.{outcome}" for persona in PERSONAS for outcome in OUTCOMES} <= english.keys()
    assert chinese["panel.visionNotice"] == VISION_NOTICE
    assert "third-party cloud provider" in english["panel.visionNotice"]
