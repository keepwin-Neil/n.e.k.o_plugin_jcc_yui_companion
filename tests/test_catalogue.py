import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from plugin.plugins.jcc_yui_companion import YuiJccCompanion, catalogue

CONFIG = "const id = 'Mode19_S20';"
INDEX_ROW = {
    "mode": 19, "season": "S20", "version": "19.19.1", "name": "测试赛季",
    "lang": "CN", "is_newest_version": "1", "herourl": "/19/19.19.1-S20/hero.js",
}
HERO_TABLE = {"setId": 19, "season": "S20", "version": "19.19.1", "data": {
    "101": {"name": "测试弈子"}, "invalid": "unexpected response row",
}}


def test_season_index_chooses_the_cn_entry_and_rejects_external_paths():
    entries = [
        {**INDEX_ROW, "lang": "EN"},
        {**INDEX_ROW, "is_newest_version": "0"},
        {**INDEX_ROW, "hexurl": "https://example.invalid/augment.js"},
    ]
    season = catalogue.read_season(CONFIG, entries)
    assert season.version == "19.19.1"
    assert season.urls == {"herourl": catalogue.DATA_ROOT + INDEX_ROW["herourl"]}


@pytest.mark.parametrize("response", [
    {**HERO_TABLE, "version": "19.18.1"},
    {**HERO_TABLE, "data": []},
    {**HERO_TABLE, "data": {}},
    {**HERO_TABLE, "data": {"invalid": None}},
])
def test_table_rejects_wrong_season_or_shape(response):
    season = catalogue.read_season(CONFIG, [INDEX_ROW])
    with pytest.raises(catalogue.SourceUnavailable):
        catalogue.checked_rows(json.dumps(response), season, "herourl")


@pytest.mark.parametrize("refresh_failure", ["network", "empty_table"])
def test_catalogue_reuses_a_previous_valid_table_when_refresh_fails(monkeypatch, refresh_failure):
    clock = SimpleNamespace(now=1.0)
    monkeypatch.setattr(catalogue, "time", SimpleNamespace(monotonic=lambda: clock.now))
    hero_url = catalogue.DATA_ROOT + INDEX_ROW["herourl"]
    fixtures = {
        catalogue.SITE_CONFIG: CONFIG, catalogue.VERSIONS: json.dumps([INDEX_ROW]), hero_url: json.dumps(HERO_TABLE),
    }
    responses = []

    def download(url):
        responses.append(url)
        if url == hero_url and clock.now > catalogue.REFRESH_SECONDS:
            if refresh_failure == "network":
                raise OSError("simulated unavailable datasource")
            return json.dumps({**HERO_TABLE, "data": {}})
        return fixtures[url]

    monkeypatch.setattr(catalogue, "download", download)

    async def check():
        client = catalogue.OfficialCatalogue()
        assert client.season_status() is None
        _, first, report = await client.tables(("herourl",))
        assert report["stale"] is False
        assert first["herourl"] == {"101": {"name": "测试弈子"}}
        assert client.season_status()["version"] == "19.19.1"
        report_time = report["version_checked_at"]
        assert client.season_status()["checked_at"] == report_time
        clock.now += catalogue.REFRESH_SECONDS + 1
        assert client.season_status()["stale"] is True
        _, fallback, report = await client.tables(("herourl",))
        assert fallback == first
        assert report["stale"] is True
        status = client.season_status()
        assert status["stale"] is False
        assert status["issues"] == [
            {"resource": "herourl", "status": "stale", "checked_at": report_time},
        ]
        await client.tables(("herourl",))
        assert responses.count(hero_url) == 2

    asyncio.run(check())


def test_catalogue_panel_distinguishes_a_failed_first_download_and_recovery(monkeypatch):
    clock = SimpleNamespace(now=1.0)
    failing = True
    monkeypatch.setattr(catalogue, "time", SimpleNamespace(monotonic=lambda: clock.now))
    hero_url = catalogue.DATA_ROOT + INDEX_ROW["herourl"]

    def download(url):
        if url == catalogue.SITE_CONFIG:
            return CONFIG
        if url == catalogue.VERSIONS:
            return json.dumps([INDEX_ROW])
        assert url == hero_url
        if failing:
            raise catalogue.SourceUnavailable("simulated outage")
        return json.dumps(HERO_TABLE)

    monkeypatch.setattr(catalogue, "download", download)

    async def check():
        nonlocal failing
        client = catalogue.OfficialCatalogue()
        await client.tables(())
        assert client.season_status()["issues"] == []
        _, data, _ = await client.tables(("herourl",))
        assert not data
        assert client.season_status()["issues"] == [{"resource": "herourl", "status": "unavailable"}]
        failing = False
        clock.now += catalogue.RETRY_SECONDS + 1
        _, data, _ = await client.tables(("herourl",))
        assert data["herourl"]["101"]["name"] == "测试弈子"
        assert client.season_status()["issues"] == []

    asyncio.run(check())


def test_automatic_equipment_refresh_reuses_cache_then_exposes_new_effect(monkeypatch):
    clock = SimpleNamespace(now=1.0)
    monkeypatch.setattr(catalogue, "time", SimpleNamespace(monotonic=lambda: clock.now))
    equipment_path = "/19/19.19.1-S20/equip.js"
    equipment_url = catalogue.DATA_ROOT + equipment_path
    calls = []
    broken = False
    effect = "回复 10 法力"

    def download(url):
        calls.append(url)
        if url == catalogue.SITE_CONFIG:
            return CONFIG
        if url == catalogue.VERSIONS:
            return json.dumps([{**INDEX_ROW, "equipurl": equipment_path}])
        assert url == equipment_url
        if broken:
            return json.dumps({**HERO_TABLE, "data": {}})
        return json.dumps({**HERO_TABLE, "data": {"1": {"name": "测试装备", "desc": effect}}})

    monkeypatch.setattr(catalogue, "download", download)

    async def check():
        nonlocal effect, broken
        client = catalogue.OfficialCatalogue()
        panel = SimpleNamespace(
            references=SimpleNamespace(catalogue=client),
            tactics=SimpleNamespace(refresh_equipment=AsyncMock()),
        )
        assert client.resource_status("equipurl") == {"status": "checking"}
        await YuiJccCompanion.refresh_equipment_catalogue(panel)
        assert client.resource_status("equipurl")["status"] == "current"
        assert calls.count(equipment_url) == 1
        effect = "回复 20 法力"
        await YuiJccCompanion.refresh_equipment_catalogue(panel)
        assert calls.count(equipment_url) == 1
        clock.now += catalogue.REFRESH_SECONDS + 1
        broken = True
        await YuiJccCompanion.refresh_equipment_catalogue(panel)
        assert client.resource_status("equipurl")["status"] == "stale"
        _, cached, _ = await client.tables(("equipurl",))
        assert cached["equipurl"]["1"]["desc"] == "回复 10 法力"
        broken = False
        clock.now += catalogue.RETRY_SECONDS + 1
        await YuiJccCompanion.refresh_equipment_catalogue(panel)
        _, fresh, _ = await client.tables(("equipurl",))
        assert fresh["equipurl"]["1"]["desc"] == "回复 20 法力"
        assert client.resource_status("equipurl")["status"] == "current"

    asyncio.run(check())
