"""Versioned rules that the official catalogue does not expose as structured data."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .catalogue import Season

GUIDE_ROOT = "https://game.gtimg.cn/images/lol/act/jkzlkauto/json/lineupJson/total/"


@dataclass(frozen=True)
class SeasonRules:
    aliases: dict[str, tuple[str, ...]] = field(default_factory=dict)
    guest_trait: str = ""
    guest_traits: frozenset[str] = frozenset()
    multi_slot_traits: frozenset[str] = frozenset()
    star_count_traits: frozenset[str] = frozenset()
    mana_items: frozenset[str] = frozenset()
    offer_rounds: tuple[str, ...] = ()
    round_source: str = ""
    encounter_source: str = ""
    encounters: dict[str, tuple[tuple[str, ...], str]] = field(default_factory=dict)
    next_tier_modifiers: tuple[str, ...] = ()
    pool_counts: dict[str, tuple[int, str, str]] = field(default_factory=dict)
    release_notes: str = ""


OFFER_ROUNDS_19_19_1 = ("2-1", "3-2", "4-2")
RULES_BY_VERSION = {
    ("19", "S20", "19.19.1"): SeasonRules(
        aliases={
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
        },
        guest_trait="音乐总监",
        guest_traits=frozenset({"K/DA", "五杀乐队", "真实伤害", "离子火花", "心之钢"}),
        multi_slot_traits=frozenset({"一只怪乐团"}),
        star_count_traits=frozenset({"K/DA"}),
        mana_items=frozenset({"蓝霸符", "光明版蓝霸符", "朔极之矛", "光明版朔极之矛", "魔蕴", "黎明核心"}),
        offer_rounds=OFFER_ROUNDS_19_19_1,
        round_source="https://www.dataj.cc/hex",
        encounter_source="https://game.gtimg.cn/images/lol/act/jkzlk/js/19/19.19.1-S20/galaxy.js",
        encounters={
            "彩彩彩之旅": (OFFER_ROUNDS_19_19_1, "棱彩"),
            "棱彩之旅": (OFFER_ROUNDS_19_19_1, "棱彩"),
            "金金金之旅": (OFFER_ROUNDS_19_19_1, "金色"),
            "棱彩前奏": (("2-1",), "棱彩"),
            "黄金前奏": (("2-1",), "金色"),
            "棱彩终章": (("4-2",), "棱彩"),
            "黄金终章": (("4-2",), "金色"),
        },
        next_tier_modifiers=("强化之能量", "高级贷款", "高级贷款+"),
        pool_counts={"14557": (10, GUIDE_ROOT + "5013.json", "官网刊载的爵士金克丝阵容攻略")},
        release_notes="https://jcc.qq.com/#/news/16683212306413942401",
    ),
}
UNVERIFIED_RULES = SeasonRules()


def rules_for(season: Season | None) -> SeasonRules:
    if season is None:
        return UNVERIFIED_RULES
    return RULES_BY_VERSION.get((season.mode, season.season_id, season.version), UNVERIFIED_RULES)
