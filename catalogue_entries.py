"""Catalogue entry names, ranking, and shared item recipes."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any

from .catalogue import clean

CATEGORY_LABELS = {
    "hero": "弈子",
    "trait": "羁绊",
    "equipment": "装备",
    "augment": "强化符文",
    "lineup": "阵容攻略",
}
ALIASES = {
    "鬼索的狂暴之刃": ("羊刀", "鬼索"),
    "朔极之矛": ("青龙刀",),
    "斯塔缇克电刃": ("电刀",),
    "无尽之刃": ("无尽",),
    "珠光护手": ("法爆",),
    "无用大棒": ("大棒",),
    "女神之泪": ("眼泪",),
    "反曲之弓": ("反曲弓", "弓"),
    "暴风之剑": ("暴风大剑", "大剑", "剑"),
    "锁子甲": ("锁甲", "护甲"),
    "负极斗篷": ("斗篷", "魔抗"),
    "巨人腰带": ("腰带",),
    "最后的轻语": ("轻语",),
    "石像鬼石板甲": ("板甲", "石像鬼"),
    "狂徒铠甲": ("狂徒",),
    "棘刺背心": ("反甲",),
    "巨龙之爪": ("龙牙",),
    "蓝霸符": ("蓝 buff", "蓝霸"),
    "班克斯的魔法帽": ("帽子", "大帽"),
    "巨人捕手": ("巨杀",),
    "锐利之刃": ("杀人剑",),
    "海克斯科技枪刃": ("科技枪",),
    "汲取剑": ("饮血", "饮血剑"),
    "日炎斗篷": ("日炎",),
    "莫雷洛秘典": ("鬼书",),
    "秘法手套": ("偷偷", "窃贼手套"),
    "努努和威朗普": ("努努",),
    "崔斯特": ("卡牌", "卡牌大师"),
    "凯尔": ("天使",),
    "莫德凯撒": ("铁男",),
    "厄运小姐": ("女枪",),
    "伊莉丝": ("蜘蛛",),
    "希瓦娜": ("龙女",),
    "蕾欧娜": ("日女",),
    "格雷福斯": ("男枪",),
}


def normalize(value: str) -> str:
    text = unicodedata.normalize("NFKC", value).casefold().replace("潘朵拉", "潘多拉")
    return re.sub(r"[^a-z0-9\u3400-\u9fff]+", "", text)


NORMALIZED_ALIASES = {
    normalize(alias): normalize(name)
    for name, aliases in ALIASES.items()
    for alias in aliases
}


def canonical_name(value: str) -> str:
    name = normalize(value)
    return NORMALIZED_ALIASES.get(name, name)


AUGMENT_RARITY = {"1": "银色", "2": "金色", "3": "棱彩"}
SPOKEN_AUGMENT_TIERS = {"1": "i", "一": "i", "2": "ii", "二": "ii", "3": "iii", "三": "iii"}


def augment_name_key(value: str) -> str:
    name = unicodedata.normalize("NFKC", value).casefold().strip()
    suffix = re.search(r"(?:\s*(?:\+|加号))+$", name)
    plus = "+" * (suffix[0].count("+") + suffix[0].count("加号")) if suffix else ""
    base = normalize(name[:suffix.start()] if suffix else name)
    if base and base[-1] in SPOKEN_AUGMENT_TIERS:
        base = base[:-1] + SPOKEN_AUGMENT_TIERS[base[-1]]
    return base + plus


@dataclass(frozen=True)
class Record:
    category: str
    name: str
    source_url: str
    facts: dict[str, Any]
    aliases: tuple[str, ...] = ()

    def score(self, query: str) -> int:
        name = normalize(self.name)
        aliases = [normalize(alias) for alias in (*self.aliases, *ALIASES.get(self.name, ()))]
        if query == name:
            return 4
        if query in aliases:
            return 3
        if any(len(term) > 1 and term in query for term in (name, *aliases)):
            return 2
        if len(query) > 1 and any(query in term for term in (name, *aliases)):
            return 1
        return 0

    def result(self) -> dict:
        return {
            "type": CATEGORY_LABELS[self.category],
            "name": self.name,
            "source_url": self.source_url,
            **self.facts,
        }


def match_augments(name: str, records: list[Record], rarity: str | None = None) -> list[Record]:
    query = augment_name_key(name)
    if not query:
        return []
    available = [(augment_name_key(row.name), row) for row in records if not rarity or row.facts.get("rarity") == rarity]
    exact = [row for key, row in available if key == query]
    if exact or query.endswith("+") or re.search(r"[\u3400-\u9fff]i{1,3}$", query):
        return exact
    variants = [row for key, row in available if key.rstrip("+") == query]
    return variants or [row for key, row in available if len(query) > 1 and query in key]


def equipment_recipe(item: dict, rows: dict) -> list[str]:
    parts = [
        clean(rows[item_id]["name"])
        for item_id in (str(item.get("synthesis1")), str(item.get("synthesis2")))
        if item_id in rows and rows[item_id].get("name")
    ]
    return parts if len(parts) == 2 else []
