import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from plugin.plugins.jcc_yui_companion import YuiJccCompanion, catalogue
from plugin.plugins.jcc_yui_companion.catalogue import CacheEntry, OfficialCatalogue, Season
from plugin.plugins.jcc_yui_companion.companion import CompanionSession
from plugin.plugins.jcc_yui_companion.reference_queries import ReferenceQueries
from plugin.plugins.jcc_yui_companion.tactics import TacticsPanel

SEASON = Season("测试赛季", "1", "S1", "1.0", "", {"equipurl": "https://example.invalid/equip.js"})


def make_panel():
    session = CompanionSession(Mock())
    references = ReferenceQueries(session)
    return session, references, TacticsPanel(session, references)


def test_panel_search_uses_the_chat_lookup_and_keeps_version_and_source():
    session, references, panel = make_panel()
    references.knowledge = AsyncMock(return_value={
        "status": "ok", "season": "测试赛季", "version": "1.0", "version_checked_at": "2026-12-09T20:00+08:00",
        "source_url": catalogue.VERSIONS, "stale": True, "answer_guide": "不给面板",
        "matches": [{"query": "无尽", "entries": [{"type": "装备", "name": "无尽之刃", "recipe": ["暴风大剑", "拳套"]}]}],
    })

    async def check():
        assert await panel.search_catalogue("  无尽 ", "equipment") == {"status": "ok", "count": 1}
        references.knowledge.assert_awaited_once_with(category="equipment", names=["无尽"])
        search = panel.state()["search"]
        assert search["query"] == "无尽"
        assert search["entries"][0]["name"] == "无尽之刃"
        assert search["version"] == "1.0"
        assert search["version_checked_at"] == "2026-12-09T20:00+08:00"
        assert search["stale"] is True
        assert "answer_guide" not in search

    asyncio.run(check())


def test_panel_search_rejects_blank_queries_and_unknown_categories():
    _, references, panel = make_panel()
    references.knowledge = AsyncMock(return_value={"status": "not_found", "matches": [{"query": "x", "entries": []}]})

    async def check():
        assert (await panel.search_catalogue("   "))["status"] == "query_required"
        references.knowledge.assert_not_awaited()
        await panel.search_catalogue("x", "lineup")
        assert references.knowledge.await_args.kwargs["category"] == "auto"
        assert panel.state()["search"]["status"] == "not_found"

    asyncio.run(check())


def test_older_search_does_not_replace_a_newer_one():
    _, references, panel = make_panel()
    release = asyncio.Event()

    async def lookup(*, category, names):
        if names == ["慢"]:
            await release.wait()
        return {"status": "ok", "matches": [{"query": names[0], "entries": [{"type": "弈子", "name": names[0]}]}]}

    references.knowledge = lookup

    async def check():
        slow = asyncio.create_task(panel.search_catalogue("慢"))
        await asyncio.sleep(0)
        await panel.search_catalogue("快")
        release.set()
        assert (await slow)["status"] == "superseded"
        assert panel.state()["search"]["query"] == "快"

    asyncio.run(check())


def test_expire_all_keeps_old_entries_as_fallback_and_limits_manual_refreshes(monkeypatch):
    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr(catalogue, "time", SimpleNamespace(monotonic=lambda: clock.now))
    client = OfficialCatalogue()
    client._cache["season"] = CacheEntry(SEASON, 10_000.0, "", 1)
    client._retry_after["x"] = 10_000.0

    assert client.expire_all()
    assert client._cache["season"].payload is SEASON
    assert client._cache["season"].expires == 100.0
    assert client._retry_after == {}
    assert not client.expire_all()
    clock.now += catalogue.MANUAL_REFRESH_SECONDS
    assert client.expire_all()


def test_refresh_catalogue_reports_stale_when_tables_are_missing():
    _, references, panel = make_panel()
    references.catalogue.expire_all = Mock(side_effect=[True, False])
    references.catalogue.tables = AsyncMock(return_value=(
        SEASON, {}, {"status": "ok", "stale": False, "version_checked_at": "2026-12-09T20:00+08:00"},
    ))

    async def check():
        result = await panel.refresh_catalogue()
        assert result == {"status": "stale", "version": "1.0", "checked_at": "2026-12-09T20:00+08:00"}
        assert panel.state()["catalogue_refresh"] == result
        assert await panel.refresh_catalogue() == {"status": "too_soon"}

    asyncio.run(check())


def test_refresh_catalogue_when_site_is_down():
    _, references, panel = make_panel()
    references.catalogue.expire_all = Mock(return_value=True)
    references.catalogue.tables = AsyncMock(return_value=(None, {}, {"status": "unavailable"}))

    async def check():
        assert (await panel.refresh_catalogue())["status"] == "unavailable"

    asyncio.run(check())


def test_search_entry_requires_a_query_and_refresh_entry_reports_rate_limit():
    tactics = SimpleNamespace(
        search_catalogue=AsyncMock(return_value={"status": "ok", "count": 0}),
        refresh_catalogue=AsyncMock(return_value={"status": "too_soon"}),
    )
    plugin = SimpleNamespace(tactics=tactics)

    async def check():
        with pytest.raises(Exception):
            (await YuiJccCompanion.tactics_search(plugin, query="  ")).unwrap()
        tactics.search_catalogue.assert_not_awaited()
        assert (await YuiJccCompanion.tactics_search(plugin, query="金克丝")).unwrap()["status"] == "ok"
        tactics.search_catalogue.assert_awaited_once_with("金克丝", "auto")
        with pytest.raises(Exception):
            (await YuiJccCompanion.tactics_refresh_catalogue(plugin)).unwrap()

    asyncio.run(check())
