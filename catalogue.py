"""Fetch, validate, and cache versioned data published by the game catalogue."""

from __future__ import annotations

import asyncio
import http.client
import json
import re
import time
import urllib.error
import urllib.request
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from html import unescape
from itertools import count
from typing import Any

from .prompts import CATALOGUE_GUIDE

WEBSITE = "https://jcc.qq.com/"
SITE_CONFIG = WEBSITE + "data-js/basicConfig.js"
DATA_ROOT = "https://game.gtimg.cn/images/lol/act/jkzlk/js"
VERSIONS = DATA_ROOT + "/config/versiondataconfig.js"
LINEUP_ROOT = "https://game.gtimg.cn/images/lol/act/jkzlkauto/json/lineupJson/"
REFRESH_SECONDS = 30 * 60
RETRY_SECONDS = 60
MAX_DOWNLOAD = 4 * 1024 * 1024
CHINA_TIME = timezone(timedelta(hours=8))


class SourceUnavailable(Exception):
    pass


class RejectRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def download(url: str) -> str:
    opener = urllib.request.build_opener(RejectRedirects())
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; YuiJccCompanion)"})
    try:
        with opener.open(request, timeout=2.5) as response:
            data = response.read(MAX_DOWNLOAD + 1)
    except urllib.error.HTTPError:
        raise
    except (OSError, http.client.HTTPException):
        # A truncated chunked body raises IncompleteRead, which is not an OSError.
        with opener.open(request, timeout=2.5) as response:
            data = response.read(MAX_DOWNLOAD + 1)
    if len(data) > MAX_DOWNLOAD:
        raise SourceUnavailable("官网资料超出读取限制")
    return data.decode("utf-8-sig")


def clean(value: Any) -> str:
    text = unescape(str(value)) if isinstance(value, (str, int, float)) else ""
    text = re.sub(r"<\/?[a-zA-Z][^>]*>", " ", text)
    return " ".join(text.split())


@dataclass(frozen=True)
class Season:
    name: str
    mode: str
    season_id: str
    version: str
    begins: str
    urls: dict[str, str]


@dataclass(frozen=True)
class CacheEntry:
    payload: Any
    expires: float
    checked_at: str
    # A successful download can change effects while the published patch stays the same.
    revision: int


def read_season(config: str, versions: Any) -> Season:
    default = re.search(
        r"""(?m)^\s*(?:var|let|const)\s+id\s*=\s*(['"])((?:Mode)?(\d+)_?S(\d+))\1""",
        config,
        re.IGNORECASE,
    )
    if not default or not isinstance(versions, list):
        raise SourceUnavailable("官网默认赛季暂时无法识别")
    _, season_key, mode, season_number = default.groups()
    season_id = f"S{season_number}"
    current = [
        row
        for row in versions
        if isinstance(row, dict)
        and str(row.get("mode")) == mode
        and row.get("season") == season_id
        and row.get("lang") == "CN"
        and str(row.get("is_newest_version")) == "1"
    ]
    if len(current) != 1:
        raise SourceUnavailable("官网暂未提供可确认的国服版本")

    row = current[0]
    version = str(row.get("version", ""))
    name = clean(row.get("name"))
    if not name or not re.fullmatch(r"\d+(?:\.\d+){1,4}[a-zA-Z]?", version):
        raise SourceUnavailable("官网版本号暂时无法识别")
    urls = {}
    for field in ("herourl", "raceurl", "joburl", "equipurl", "hexurl", "traiturl", "missionurl"):
        path = row.get(field)
        if isinstance(path, str) and re.fullmatch(
            rf"/{mode}/{re.escape(version)}-{season_id}/[a-zA-Z0-9_]+\.js", path
        ):
            urls[field] = DATA_ROOT + path

    lineup = re.search(
        r"""(?m)^\s*['"]?""" + re.escape(season_key) + r"""['"]?\s*:\s*`([^`]+)`""",
        config,
    )
    channel = re.search(r"""(?m)^\s*(?:var|let|const)\s+channel\s*=\s*['"](\d+)['"]""", config)
    if lineup and channel:
        url = lineup[1].replace("${channel}", channel[1])
        if re.fullmatch(re.escape(LINEUP_ROOT) + r"m\d+/\d+/\d+/lineup_detail_total\.json", url):
            urls["lineup"] = url
    return Season(name, mode, season_id, version, clean(row.get("version_start_time")), urls)


def checked_rows(text: str, season: Season, resource: str) -> dict:
    payload = json.loads(text)
    if not isinstance(payload, dict):
        raise SourceUnavailable("官网资料格式暂时无法识别")
    if resource == "lineup":
        listings = payload.get("lineup_list")
        if not isinstance(listings, list):
            raise SourceUnavailable("官网阵容攻略暂时无法读取")
        return {
            str(row["id"]): row for row in listings
            if isinstance(row, dict)
            and re.fullmatch(r"\d+", str(row.get("id", "")))
            and str(row.get("mode")) == season.mode
            and row.get("simulator_season") == season.season_id
            and row.get("simulator_edition") == season.version
        }
    if (
        str(payload.get("setId")) != season.mode
        or payload.get("season") != season.season_id
        or payload.get("version") != season.version
        or not isinstance(payload.get("data"), dict)
    ):
        raise SourceUnavailable("官网资料的版本与当前索引不一致")
    rows = {key: value for key, value in payload["data"].items() if isinstance(value, dict)}
    if not rows and resource in ("herourl", "raceurl", "joburl", "equipurl", "hexurl"):
        raise SourceUnavailable("官网的核心图鉴为空")
    return rows


class OfficialCatalogue:
    def __init__(self):
        self._locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._cache: dict[str, CacheEntry] = {}
        self._retry_after: dict[str, float] = {}
        self._revisions = count(1)

    def cached_season(self) -> Season | None:
        entry = self._cache.get("season")
        return entry.payload if entry and time.monotonic() < entry.expires else None

    def resource_status(self, resource: str) -> dict:
        season_entry = self._cache.get("season")
        if season_entry is None:
            return {"status": "unavailable" if "season" in self._retry_after else "checking"}
        season = season_entry.payload
        if resource not in season.urls:
            return {"status": "unavailable", "version": season.version}
        key = self._table_key(season, resource)
        entry = self._cache.get(key)
        if entry is None:
            return {"status": "unavailable" if key in self._retry_after else "checking", "version": season.version}
        stale = time.monotonic() >= min(season_entry.expires, entry.expires)
        return {
            "status": "stale" if stale else "current",
            "version": season.version,
            "checked_at": entry.checked_at,
            "revision": entry.revision,
        }

    def season_status(self) -> dict | None:
        entry = self._cache.get("season")
        if not entry:
            return None
        season = entry.payload
        now = time.monotonic()
        issues = []
        for resource in season.urls:
            key = self._table_key(season, resource)
            cached = self._cache.get(key)
            if cached and now >= min(entry.expires, cached.expires):
                issues.append({"resource": resource, "status": "stale", "checked_at": cached.checked_at})
            elif cached is None and key in self._retry_after:
                issues.append({"resource": resource, "status": "unavailable"})
        return {
            "season": season.name,
            "version": season.version,
            "checked_at": entry.checked_at,
            "stale": now >= entry.expires,
            "issues": issues,
        }

    @staticmethod
    def _table_key(season: Season, resource: str) -> str:
        return f"{season.mode}:{season.season_id}:{season.version}:{resource}:{season.urls[resource]}"

    async def _load_season(self) -> Season:
        config, versions = await asyncio.gather(
            asyncio.to_thread(download, SITE_CONFIG),
            asyncio.to_thread(download, VERSIONS),
        )
        return read_season(config, json.loads(versions))

    async def _load_rows(self, season: Season, resource: str, url: str) -> dict:
        text = await asyncio.to_thread(download, url)
        return checked_rows(text, season, resource)

    async def _get(self, key: str, loader, *args) -> tuple[CacheEntry, bool]:
        # A slow table only holds up callers that need the same versioned data.
        async with self._locks[key]:
            now = time.monotonic()
            cached = self._cache.get(key)
            if cached and now < cached.expires:
                return cached, False
            if now < self._retry_after.get(key, 0):
                if cached:
                    return cached, True
                raise SourceUnavailable("官网资料暂未取得")
            try:
                payload = await loader(*args)
            except (OSError, ValueError, http.client.HTTPException, SourceUnavailable) as error:
                self._retry_after[key] = time.monotonic() + RETRY_SECONDS
                if cached:
                    return cached, True
                raise SourceUnavailable("官网资料暂未取得") from error
            entry = CacheEntry(
                payload=payload,
                expires=time.monotonic() + REFRESH_SECONDS,
                checked_at=datetime.now(CHINA_TIME).isoformat(timespec="minutes"),
                revision=next(self._revisions),
            )
            if key == "season" and cached and cached.payload.version != payload.version:
                self._forget_tables()
            self._cache[key] = entry
            self._retry_after.pop(key, None)
            return entry, False

    def _forget_tables(self) -> None:
        # Table keys carry the version, so tables from an earlier patch can never be served again.
        for key in [key for key in self._cache if key != "season"]:
            del self._cache[key]
        for key in [key for key in self._retry_after if key != "season"]:
            del self._retry_after[key]

    async def tables(self, resources: Iterable[str], *, include_revisions: bool = False) -> tuple[Season | None, dict, dict]:
        """Get the requested tables for a single confirmed season version."""
        try:
            entry, stale = await self._get("season", self._load_season)
        except SourceUnavailable:
            return None, {}, {"status": "unavailable", "message": "暂时查不到金铲铲官网资料，请稍后再试。"}
        season = entry.payload
        result = {
            "status": "ok",
            "season": season.name,
            "version": season.version,
            "version_start": season.begins,
            "source_url": VERSIONS,
            "version_checked_at": entry.checked_at,
            "stale": stale,
            "answer_guide": CATALOGUE_GUIDE,
        }
        resources = tuple(dict.fromkeys(resource for resource in resources if resource in season.urls))
        responses = await asyncio.gather(
            *(
                self._get(
                    self._table_key(season, resource),
                    self._load_rows, season, resource, season.urls[resource],
                )
                for resource in resources
            ),
            return_exceptions=True,
        )
        data = {}
        revisions: dict[str, int] = {}
        for resource, response in zip(resources, responses):
            if isinstance(response, BaseException):
                if isinstance(response, SourceUnavailable):
                    continue
                raise response
            table, reused_old_data = response
            data[resource] = table.payload
            result["stale"] |= reused_old_data
            revisions[resource] = table.revision
        if include_revisions:
            result["table_revisions"] = revisions
        return season, data, result
