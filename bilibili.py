"""Find Bilibili strategy videos for a lineup, champion or question.

Bilibili's search API needs a ``buvid3`` cookie and a WBI signature. If either
step fails the panel still gets a search page link the player can open.
"""

from __future__ import annotations

import asyncio
import hashlib
import html
import json
import re
import time
import urllib.parse
import urllib.request

API = "https://api.bilibili.com"
NAV_URL = API + "/x/web-interface/nav"
SPI_URL = API + "/x/frontend/finger/spi"
SEARCH_URL = API + "/x/web-interface/wbi/search/type"
SEARCH_PAGE = "https://search.bilibili.com/all?keyword="
VIDEO_PAGE = "https://www.bilibili.com/video/"
GAME_KEYWORD = "金铲铲"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
MAX_DOWNLOAD = 1024 * 1024
RESULT_LIMIT = 8
CACHE_SECONDS = 10 * 60
KEY_SECONDS = 6 * 60 * 60
QUERY_LIMIT = 40
MIXIN = (
    46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35, 27, 43, 5, 49, 33, 9, 42, 19, 29, 28, 14, 39,
    12, 38, 41, 13, 37, 48, 7, 16, 24, 55, 40, 61, 26, 17, 0, 1, 60, 51, 30, 4, 22, 25, 54, 21, 56, 59, 6, 63,
    57, 62, 11, 36, 20, 34, 44, 52,
)
BVID = re.compile(r"BV[0-9A-Za-z]{10}")


class SearchUnavailable(Exception):
    pass


def search_keyword(query: str) -> str:
    query = " ".join(query.split())[:QUERY_LIMIT] if isinstance(query, str) else ""
    if query and GAME_KEYWORD not in query:
        query = f"{GAME_KEYWORD} {query}"
    return query


def search_page(keyword: str) -> str:
    return SEARCH_PAGE + urllib.parse.quote(keyword)


def mixin_key(img_url: str, sub_url: str) -> str:
    raw = img_url.rsplit("/", 1)[-1].split(".")[0] + sub_url.rsplit("/", 1)[-1].split(".")[0]
    if len(raw) < 64:
        raise SearchUnavailable("wbi key")
    return "".join(raw[index] for index in MIXIN)[:32]


def sign(params: dict, key: str, now: int) -> str:
    signed = {**params, "wts": now}
    cleaned = {name: re.sub(r"[!'()*]", "", str(value)) for name, value in sorted(signed.items())}
    query = urllib.parse.urlencode(cleaned, quote_via=urllib.parse.quote)
    return query + "&w_rid=" + hashlib.md5((query + key).encode()).hexdigest()


def plain(text) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", "", text)).split()) if isinstance(text, str) else ""


def play_count(value) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def videos(payload: dict) -> list[dict]:
    if not isinstance(payload, dict) or payload.get("code") != 0:
        raise SearchUnavailable("search")
    rows = (payload.get("data") or {}).get("result") or []
    found = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict) or row.get("type", "video") != "video":
            continue
        bvid = row.get("bvid")
        title = plain(row.get("title"))[:80]
        if not isinstance(bvid, str) or not BVID.fullmatch(bvid) or not title:
            continue
        pubdate = row.get("pubdate")
        found.append({
            "title": title,
            "author": plain(row.get("author"))[:24],
            "url": VIDEO_PAGE + bvid,
            "duration": plain(row.get("duration"))[:8],
            "plays": play_count(row.get("play")),
            "published": time.strftime("%Y-%m-%d", time.localtime(pubdate)) if isinstance(pubdate, int) else "",
            "description": plain(row.get("description"))[:120],
        })
        if len(found) == RESULT_LIMIT:
            break
    return found


def fetch_json(url: str, cookie: str = "") -> dict:
    headers = {"User-Agent": USER_AGENT, "Referer": "https://www.bilibili.com/"}
    if cookie:
        headers["Cookie"] = cookie
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=6) as response:
            body = response.read(MAX_DOWNLOAD + 1)
    except OSError as error:
        raise SearchUnavailable("network") from error
    if len(body) > MAX_DOWNLOAD:
        raise SearchUnavailable("too large")
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise SearchUnavailable("format") from error
    if not isinstance(payload, dict):
        raise SearchUnavailable("format")
    return payload


class BilibiliSearch:
    def __init__(self, fetch=fetch_json, clock=time.time):
        self.fetch = fetch
        self.clock = clock
        self._key: tuple[float, str, str] | None = None
        self._cache: dict[str, tuple[float, list[dict]]] = {}

    def _credentials(self) -> tuple[str, str]:
        now = self.clock()
        if self._key and now - self._key[0] < KEY_SECONDS:
            return self._key[1], self._key[2]
        nav = self.fetch(NAV_URL)
        images = (nav.get("data") or {}).get("wbi_img") or {}
        key = mixin_key(str(images.get("img_url", "")), str(images.get("sub_url", "")))
        spi = self.fetch(SPI_URL)
        buvid = (spi.get("data") or {}).get("b_3")
        if not isinstance(buvid, str) or not re.fullmatch(r"[0-9A-Za-z-]{8,64}", buvid):
            raise SearchUnavailable("buvid")
        cookie = f"buvid3={buvid}"
        self._key = (now, key, cookie)
        return key, cookie

    def _search(self, keyword: str) -> list[dict]:
        key, cookie = self._credentials()
        query = sign({"search_type": "video", "keyword": keyword, "page": 1, "order": "totalrank"}, key, int(self.clock()))
        try:
            return videos(self.fetch(f"{SEARCH_URL}?{query}", cookie))
        except SearchUnavailable:
            self._key = None
            raise

    async def search(self, query: str) -> dict:
        keyword = search_keyword(query)
        if not keyword:
            return {"status": "query_required"}
        result = {"keyword": keyword, "search_url": search_page(keyword)}
        cached = self._cache.get(keyword)
        if cached and self.clock() - cached[0] < CACHE_SECONDS:
            return {**result, "status": "ok" if cached[1] else "not_found", "videos": cached[1]}
        try:
            async with asyncio.timeout(12):
                found = await asyncio.to_thread(self._search, keyword)
        except (SearchUnavailable, TimeoutError):
            return {**result, "status": "unavailable", "videos": []}
        self._cache[keyword] = (self.clock(), found)
        if len(self._cache) > 32:
            self._cache.pop(next(iter(self._cache)))
        return {**result, "status": "ok" if found else "not_found", "videos": found}
