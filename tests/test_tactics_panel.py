import asyncio
import hashlib
import json
import time
import urllib.parse
from unittest.mock import AsyncMock, Mock

import pytest
from plugin.plugins.jcc_yui_companion import YuiJccCompanion, bilibili
from plugin.plugins.jcc_yui_companion.catalogue import Season
from plugin.plugins.jcc_yui_companion.companion import CompanionSession
from plugin.plugins.jcc_yui_companion.lineups import board_positions, lineup_records
from plugin.plugins.jcc_yui_companion.matchup import SAMPLE_MATCHUP, clean_matchup
from plugin.plugins.jcc_yui_companion.tactics import TacticsPanel, lineup_progress

SEASON = Season("测试赛季", "19", "S20", "19.19.1", "", {"lineup": "https://example.invalid/lineups"})
LINEUP = {
    "name": "金克丝攻略", "lineup_id": "7", "units": ["金克丝", "布隆", "星守 薇恩"],
    "carries": [{"hero": "金克丝", "items": ["羊刀"]}],
}


def make_panel():
    session = CompanionSession(Mock())
    session.host.push_message.return_value = {"submitted": True}
    references = Mock()
    return session, references, TacticsPanel(session, references)


def test_guides_with_coordinates_get_a_board_and_unreadable_ones_do_not():
    one_based = board_positions([({"location": "1,1"}, {"hero": "甲"}), ({"location": "4,7"}, {"hero": "乙"})])
    assert [(unit["row"], unit["col"]) for unit in one_based] == [(0, 0), (3, 6)]
    zero_based = board_positions([({"position": [0, 3]}, {"hero": "甲"}), ({"location": "2-4"}, {"hero": "乙"})])
    assert [(unit["row"], unit["col"]) for unit in zero_based] == [(0, 3), (2, 4)]
    assert board_positions([({"location": "1,1"}, {"hero": "甲"}), ({}, {"hero": "乙"})]) == []
    assert board_positions([({"location": "0,9"}, {"hero": "甲"})]) == []
    assert board_positions([({"location": "1,1"}, {"hero": "甲"}), ({"location": "1,1"}, {"hero": "乙"})]) == []


def test_lineup_records_carry_board_positions_and_items():
    heroes = {"101": {"name": "金克丝"}, "102": {"name": "布隆"}}
    gear = {"1": {"name": "羊刀"}, "2": {"name": "狂徒"}}
    rows = {"7": {"detail": json.dumps({"line_name": "金克丝攻略", "hero_location": [
        {"hero_id": "101", "equipment_id": "1", "is_carry_hero": True, "location": "4,3"},
        {"hero_id": "102", "equipment_id": "2", "location": "1,4"},
    ]})}}
    record = lineup_records(rows, heroes, gear, SEASON)[0].result()
    assert record["board"] == [
        {"hero": "金克丝", "carry": True, "items": ["羊刀"], "row": 3, "col": 2},
        {"hero": "布隆", "carry": False, "items": ["狂徒"], "row": 0, "col": 3},
    ]


def test_progress_matches_names_and_requires_the_named_form():
    facts = {"board": ({"name": "金克丝"}, {"name": "薇恩"}), "units": ("布隆",)}
    assert lineup_progress(LINEUP, facts) == {"have": ["金克丝", "布隆"], "missing": ["星守 薇恩"]}
    facts = {"board": ({"name": "薇恩", "form": "星守"},)}
    assert lineup_progress(LINEUP, facts)["have"] == ["星守 薇恩"]
    assert lineup_progress(LINEUP, {}) is None


def test_lineup_search_pick_ask_and_new_match_clears_the_target():
    session, references, panel = make_panel()
    references.catalogue.lookup = AsyncMock(return_value={
        "status": "ok", "season": "测试赛季", "version": "1.0", "matches": [{"query": "金克丝", "entries": [LINEUP]}],
    })

    async def check():
        assert await panel.load_lineups("search", "") == {"status": "query_required"}
        assert (await panel.load_lineups("search", "  金克丝 "))["status"] == "ok"
        assert references.catalogue.lookup.await_args.args == ("lineup", ["金克丝"])
        assert panel.state()["lineups"]["query"] == "金克丝"

        await session.companion(action="start")
        assert panel.pick_lineup("missing")["status"] == "not_found"
        assert panel.pick_lineup("7") == {"status": "ok", "name": "金克丝攻略"}
        session.match.update({"board": ({"name": "金克丝"},)}, "player", time.monotonic())
        target = panel.state()["target_lineup"]
        assert target["lineup"]["lineup_id"] == "7"
        assert target["progress"] == {"have": ["金克丝"], "missing": ["布隆", "星守 薇恩"]}

        assert panel.ask_about_lineup("7", "现在该转吗？")["status"] == "ok"
        text = session.host.push_message.call_args.kwargs["parts"][0]["text"]
        assert "金克丝攻略" in text and "还缺：布隆、星守 薇恩" in text and "现在该转吗？" in text
        assert panel.state()["lineup_question"]["submitted"] is True

        session.host.push_message.side_effect = RuntimeError
        assert panel.ask_about_lineup("7")["status"] == "not_submitted"
        assert panel.state()["lineup_question"]["submitted"] is False
        session.host.push_message.side_effect = None

        with session.lock:
            session.require_match_confirmation()
        assert panel.state()["target_lineup"] is None
        await session.companion(action="resume_match")
        assert panel.state()["target_lineup"]["lineup"]["lineup_id"] == "7"

        await session.companion(action="new_match")
        assert panel.state()["target_lineup"] is None

    asyncio.run(check())


def test_matchup_uses_the_provider_and_cleans_its_output():
    session, _, panel = make_panel()

    async def check():
        assert (await panel.load_matchup())["status"] == "placeholder"
        assert panel.state()["matchup"]["placeholder"] is True

        provider = Mock()
        provider.matchup = AsyncMock(return_value={
            "status": "ok", "source": "资料库", "unknown": "drop",
            "items": [{"item": "羊刀", "target": "金克丝", "fit": 140, "strength": -3, "state": "odd"}, {"no": "item"}],
            "crafts": [{"components": ["弓"], "item": "羊刀"}],
            "augments": [{"name": "海克斯", "strength": True, "synergy": 61.6}],
        })
        panel.matchup_provider = provider
        panel.pick_lineup("7")  # Not shown, so no target.
        assert (await panel.load_matchup())["status"] == "ok"
        matchup = panel.state()["matchup"]
        assert "unknown" not in matchup and matchup["placeholder"] is False
        assert matchup["items"] == [{"item": "羊刀", "target": "金克丝", "fit": 100, "strength": 0, "state": "suggested"}]
        assert "crafts" not in matchup
        assert matchup["augments"] == [{"name": "海克斯", "synergy": 62}]
        assert provider.matchup.await_args.kwargs == {"lineup": None}

        provider.matchup = AsyncMock(side_effect=ValueError)
        assert (await panel.load_matchup())["status"] == "unavailable"

    asyncio.run(check())


def test_sample_matchup_passes_its_own_contract():
    cleaned = clean_matchup(SAMPLE_MATCHUP)
    assert cleaned["status"] == "placeholder"
    assert {"streak", "carousel", "needs", "units"} <= cleaned.keys()


def test_matchup_cleans_streak_carousel_needs_and_unit_stats():
    cleaned = clean_matchup({
        "status": "ok",
        "streak": {"kind": "loss", "count": 4, "source": "识图"},
        "carousel": [{"hero": "金克丝", "item": "弓", "score": 120}, {"item": "无名"}],
        "needs": [{"kind": "odd", "label": "补前排", "priority": 90}],
        "units": [{"hero": "金克丝", "star": 5, "stats": {"攻击力": 60, "攻速": 0.7512, "坏": True, "法力": "0/60"}}],
    })
    assert cleaned["streak"] == {"kind": "loss", "count": 4, "source": "识图"}
    assert cleaned["carousel"] == [{"hero": "金克丝", "item": "弓", "score": 100}]
    assert cleaned["needs"] == [{"kind": "unit", "label": "补前排", "priority": 90}]
    assert cleaned["units"] == [{"hero": "金克丝", "stats": {"攻击力": 60, "攻速": 0.75, "法力": "0/60"}}]
    assert "streak" not in clean_matchup({"status": "ok", "streak": {"kind": "win", "count": True}})
    assert clean_matchup("bad") == {"status": "unavailable"}


def test_wbi_signature_matches_the_published_algorithm():
    key = bilibili.mixin_key(
        "https://i0.hdslb.com/bfs/wbi/7cd084941338484aae1ad9425b84077c.png",
        "https://i0.hdslb.com/bfs/wbi/4932caff0ff746eab6f01bf08b70ac45.png",
    )
    assert key == "ea1db124af3c7062474693fa704f4ff8"
    query = bilibili.sign({"foo": "114", "bar": "514", "zab": 1919810}, key, 1702204169)
    assert query == "bar=514&foo=114&wts=1702204169&zab=1919810&w_rid=8f6f2b5b3d485fe1886cec6a0be8c5d4"
    unsigned, w_rid = query.rsplit("&w_rid=", 1)
    assert hashlib.md5((unsigned + key).encode()).hexdigest() == w_rid


def make_search(search_payload):
    calls = []

    def fetch(url, cookie=""):
        calls.append((url, cookie))
        if url == bilibili.NAV_URL:
            return {"code": -101, "data": {"wbi_img": {
                "img_url": "https://i0.hdslb.com/bfs/wbi/7cd084941338484aae1ad9425b84077c.png",
                "sub_url": "https://i0.hdslb.com/bfs/wbi/4932caff0ff746eab6f01bf08b70ac45.png",
            }}}
        if url == bilibili.SPI_URL:
            return {"code": 0, "data": {"b_3": "ABCDEF12-3456-7890", "b_4": "x"}}
        if isinstance(search_payload, Exception):
            raise search_payload
        return search_payload

    return bilibili.BilibiliSearch(fetch=fetch), calls


def test_video_search_signs_requests_cleans_results_and_caches():
    payload = {"code": 0, "data": {"result": [
        {"type": "video", "bvid": "BV1xx411c7mD", "title": "<em class=\"keyword\">金铲铲</em> 金克丝 &amp; 上分",
         "author": "UP", "play": 1200, "duration": "12:34", "pubdate": 1700000000, "description": "  讲解  "},
        {"type": "video", "bvid": "not-a-bvid", "title": "坏数据"},
        {"type": "ad", "bvid": "BV1xx411c7mE", "title": "广告"},
    ]}}
    search, calls = make_search(payload)

    async def check():
        assert await search.search("  ") == {"status": "query_required"}
        result = await search.search("金克丝 阵容")
        assert result["status"] == "ok" and result["keyword"] == "金铲铲 金克丝 阵容"
        assert result["search_url"] == bilibili.SEARCH_PAGE + urllib.parse.quote("金铲铲 金克丝 阵容")
        [video] = result["videos"]
        assert video["title"] == "金铲铲 金克丝 & 上分"
        assert video["url"] == "https://www.bilibili.com/video/BV1xx411c7mD"
        assert video["plays"] == 1200 and video["description"] == "讲解"
        search_url, cookie = calls[-1]
        assert search_url.startswith(bilibili.SEARCH_URL + "?") and "w_rid=" in search_url
        assert cookie == "buvid3=ABCDEF12-3456-7890"
        count = len(calls)
        assert (await search.search("金克丝 阵容"))["videos"] == [video]
        assert len(calls) == count

    asyncio.run(check())


def test_video_search_falls_back_to_the_search_page():
    search, _ = make_search({"code": -412, "message": "blocked"})

    async def check():
        result = await search.search("金铲铲 羊刀")
        assert result == {
            "keyword": "金铲铲 羊刀", "search_url": bilibili.search_page("金铲铲 羊刀"),
            "status": "unavailable", "videos": [],
        }

    asyncio.run(check())


def test_panel_video_search_keeps_only_the_latest_result():
    _, _, panel = make_panel()
    panel.video_search = Mock()
    panel.video_search.search = AsyncMock(return_value={"status": "ok", "keyword": "金铲铲 x", "videos": [{"url": "u"}]})

    async def check():
        assert await panel.search_videos("x") == {"status": "ok", "count": 1}
        assert panel.state()["videos"]["keyword"] == "金铲铲 x"

    asyncio.run(check())


def test_new_entries_reject_missing_input():
    plugin = Mock()
    plugin.tactics.search_videos = AsyncMock()
    plugin.tactics.load_lineups = AsyncMock(return_value={"status": "query_required"})
    plugin.tactics.pick_lineup.return_value = {"status": "not_found"}
    plugin.tactics.ask_about_lineup.return_value = {"status": "not_found"}

    async def check():
        for call in (
            YuiJccCompanion.tactics_lineups(plugin, mode="search"),
            YuiJccCompanion.tactics_lineups(plugin, mode="other"),
            YuiJccCompanion.tactics_pick_lineup(plugin, lineup_id="x"),
            YuiJccCompanion.tactics_ask_lineup(plugin),
            YuiJccCompanion.tactics_videos(plugin, query=" "),
        ):
            with pytest.raises(Exception):
                (await call).unwrap()
        plugin.tactics.search_videos.assert_not_awaited()

    asyncio.run(check())
