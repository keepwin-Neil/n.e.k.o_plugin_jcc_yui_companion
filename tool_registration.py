"""Register the companion's five chat tools with N.E.K.O."""

from __future__ import annotations

from typing import TYPE_CHECKING

from .augment_pool import TOOL_PARAMETERS as AUGMENT_POOL_PARAMETERS
from .knowledge import TOOL_PARAMETERS as KNOWLEDGE_PARAMETERS
from .match_input import TOOL_PARAMETERS as COACH_PARAMETERS
from .personas import PERSONA_PARAMETER
from .pool import TOOL_PARAMETERS as POOL_PARAMETERS

if TYPE_CHECKING:
    from plugin.sdk.plugin import NekoPluginBase

    from .coach import MatchCoach
    from .companion import CompanionSession
    from .reference_queries import ReferenceQueries

TOOL_NAME = "jcc_companion"
KNOWLEDGE_TOOL = "jcc_knowledge"
COACH_TOOL = "jcc_coach"
POOL_TOOL = "jcc_pool"
AUGMENT_POOL_TOOL = "jcc_augment_pool"

TOOL_PARAMETERS = {
    "type": "object",
    "properties": {
        "action": {
            "type": "string",
            "enum": ["start", "new_match", "look", "watch", "quiet", "review", "finish", "stop", "status", "persona"],
            "description": (
                "start=邀请陪玩，已开始时继续本局。new_match=玩家明确说已开新一局或要求清空本局重来。"
                "look=明确请你看金铲铲棋盘，截取一张。"
                "watch=明确开启边看边聊，允许定时取图。quiet=停止看图，继续陪聊。"
                "review=局内回看刚才的建议或已发生的操作，也可查指定回合。"
                "finish=玩家明确说打完了或请求赛后复盘，结束本局。stop=结束陪伴。status=查询陪伴状态。"
                "persona=玩家明确要求切换金铲铲陪玩人设，填写 persona。"
            ),
        },
        "details": {
            "type": "string",
            "description": "look 时带上玩家想确认的问题，以及玩家明确说的是谁的棋盘。finish 时填写玩家说的名次或关键回合。可留空。",
            "maxLength": 240,
        },
        "round": {
            "type": "string",
            "description": "review 时可填玩家要回看的回合，例如 4-2。问刚才的建议时省略。",
        },
        "review_topic": {
            "type": "string",
            "enum": ["augment", "equipment"],
            "description": "review 时按玩家的问题筛选强化或配装记录。其他回顾省略。",
        },
        "persona": PERSONA_PARAMETER,
    },
    "required": ["action"],
    "additionalProperties": False,
}


def register_tools(
    plugin: NekoPluginBase, session: CompanionSession, references: ReferenceQueries, match_coach: MatchCoach,
):
    plugin.register_llm_tool(
        name=TOOL_NAME,
        description=(
            "管理金铲铲之战陪伴。玩家明确要求开场、看棋盘、切换陪伴方式、查状态或结束时调用。"
            "文字或实时语音再次说「陪我玩」「陪我打一把」时仍用 start，保留本局。明确说「我开新一局了」才用 new_match。"
            "玩家在文字或实时语音明确说「这把切吐槽搭子」等要求时，用 action=persona 并填写对应的 persona。"
            "玩家说「切赌狗」或「开赌狗模式」时，切换到赌狗搭子（reroll）。只聊赌牌打法时用 jcc_coach。"
            "询问有哪些人设、各自偏好或会怎么判断时用 status，按 personas 的 approach 回答。"
            "只做切换时不执行 start 或其他对局操作。"
            "问「刚才推荐了哪个强化」「我在 4-2 选了什么」「刚才是谁建议搜多少金」时用 review。"
            "需要看画面时按玩家指示选 look 或 watch。观察结果会另行送达，等实际收到画面再评论。"
            "玩家问现在该怎么打时用 jcc_coach。查当前版本的具体资料用 jcc_knowledge。"
        ),
        parameters=TOOL_PARAMETERS,
        handler=session.companion,
        timeout=5,
        role=session.role,
    )
    plugin.register_llm_tool(
        name=KNOWLEDGE_TOOL,
        description=(
            "查询金铲铲之战国服当前常规赛季的官网资料。涉及当前版本、弈子、羁绊、"
            "装备、强化符文、阵容、过渡或出装参考时优先调用。"
            "问这轮几个强化里选哪个时，用 jcc_coach 的 augment。"
            "问强化能不能在某阶段刷出或这阶段哪些不出时，用 jcc_augment_pool。"
            "单个装备的效果或合成走 equipment。问弈子适配装备、这件给谁、按散件怎么出装时用 jcc_coach 的 equipment。"
            "查询与游戏窗口无关。避免用云顶之弈资料代替。"
            "单独查共享牌库用 jcc_pool。追牌中的「还差几张」用 jcc_coach 的 chase_count。"
        ),
        parameters=KNOWLEDGE_PARAMETERS,
        handler=references.knowledge,
        timeout=14,
        role=session.role,
    )
    plugin.register_llm_tool(
        name=COACH_TOOL,
        description=(
            "金铲铲之战对局教练。玩家问这轮该留钱、搜牌、升人口、合装备、改站位、凑羁绊或转阵容时优先调用。"
            "传入本轮玩家确认的字段和所问方向。已确认的追牌目标可跨回合，局势数字按本轮更新。"
            "商店能买的牌填 shop。刷新或买走商店牌后填 shop_changed。"
            "玩家说做过的关键行动、花费与结果时调用此工具并填 review，也可补记之前的回合。"
            "问海克斯怎么选、强化三选一时用 augment，按面板顺序填实际候选 augment_options。"
            "看不清完整说明时，传能看清的名称或完整效果。一项未知时继续对照其余已经核对的候选。"
            "已确认单个主 C 时，把名字填到 targets，已穿装备可以写在对应弈子上。"
            "只说看到了哪些强化、在查询前记录实际候选或确认刷新时，用 augment_observation。"
            "补报看到候选的回合时，继续用 augment_observation，填写 round。"
            "刷新填 augment_refreshed=true，有新候选时同时填 augment_options。订正候选时只填修正后的名单。"
            "玩家确认选完时用 augment_picks 记下，并用空的 augment_options 清掉面板。"
            "补报以前回合的选择时填 augment_pick_round，只在玩家明确确认所选强化时记录。"
            "玩家报出或画面看清面板档位、开场奇遇时可记下 augment_offer_rarity、opening_encounter。"
            "只问某阶段能不能刷出强化或有哪些不出时，用 jcc_augment_pool 查询。"
            "根据场上与备战席算羁绊用 synergy，分开填 board 和 bench，想追的羁绊填 trait_targets。"
            "看图先确认棋盘归属，用 source=screen 和 screen_context。战斗中确认归属的双方棋子填在 screen_context。"
            "玩家自己备战时才把看清的阵容填进 snapshot.board。缺少归属线索时用 unknown。"
            "收到 view_required 时先按 rules 问一句。玩家补充归属后，仍在时效内可用原观察编号继续。"
            "玩家刚报某只已有弈子变成几星，用 snapshot.star_updates 更新该弈子，省略没变化的场上名单。"
            "只问升星后怎么补羁绊时优先带星级和已知位置。玩家同时要更新追牌数量时再带购买信息。"
            "问某弈子出装、装备给谁、用散件合什么或对比几件装备时用 equipment。"
            "配装对象或对比的装备填顶层 equipment。"
            "「给她合哪个」和「刚才这件给谁」用 equipment.follow_up 接最近的实局配装问题。"
            "空闲成装与散件分别填 snapshot.items 和 components。已穿装备填在对应弈子上，保留重复项。"
            "只有确知弈子所有已穿装备才填 equipment_complete=true。"
            "玩家确认某只弈子换了装备时用 snapshot.equipment_updates，场上名单省略。"
            "例如确认拆掉扎克身上唯一的纹章，只更新扎克的 emblems=[]，继续计算时用所问的 focus。"
            "如果还有其他纹章，填现在穿着的纹章。无法确定拆的是哪件时先确认。"
            "玩家确认变动但没说是哪名弈子时用 snapshot.equipment_changed，有新库存时同时填。"
            "对局外查出装请用 source=example。延续假设题时从对话中带上弈子或装备全名。"
            "玩家问还追不追、搜到多少金币停或要不要换路线时用 chase。只问「还追吗」就用已记住的目标。"
            "「又买了一张」「还差几张」用 chase_count。买完的总数填 own，只知道买进张数时填 purchase。"
            "purchase.basis 复用上一条 facts.chase.own_reference。手上没有编号时先用 chase_count 查一次。"
            "同一笔购买的重试沿用原编号。提示重新核对时问买完后总数，有总数再填 own。"
            "在 snapshot.chase 填本次新确认的追牌信息。追这张牌期间的留钱底线填 match_gold_floor，仅本轮填 gold_floor。"
            "假设题用 example。记录实战回合时用 player。看图建议用 screen，并附截图里的观察编号。"
            "玩家刚补充信息或更正数字时重算，缺重要信息只问一个最关键的问题。"
        ),
        parameters=COACH_PARAMETERS,
        handler=match_coach.coach,
        timeout=14,
        role=session.role,
    )
    plugin.register_llm_tool(
        name=POOL_TOOL,
        description=(
            "查金铲铲之战共享牌库和本赛季图鉴。玩家问某个弈子总共几张、同行拿了多少、"
            "牌库最多还剩几张或追星还差几张时，优先调用。"
            "跟进已记住的追牌目标与张数时用 jcc_coach 的 chase_count。要判断还追不追或怎么花金币时用 chase。"
            "优先传已确认的自己与同行数量，未知的格子省略。牌库基数仅填写玩家实际给出的数值。"
            "按官网图鉴也可查询某费有多少种弈子。玩家明确报了非常规玩法时填 other_mode。"
        ),
        parameters=POOL_PARAMETERS,
        handler=references.pool,
        timeout=14,
        role=session.role,
    )
    plugin.register_llm_tool(
        name=AUGMENT_POOL_TOOL,
        description=(
            "查询金铲铲国服常规赛季某回合的强化提供条件。玩家问「这阶段哪些海克斯不出」、"
            "「4-2 会刷到金蛋吗」时用这个。只说这阶段就用对局里已确认的最近回合。"
            "玩家明确报了面板档位、开场奇遇或非常规玩法就一并传入。"
            "刚收到截图且看清玩家自己的强化三选一时可填 screen_panel，利用一次调用记录并查询。"
            "平时可以先用 jcc_coach 的 augment_observation 记录玩家口述的候选。"
            "只填已知信息。同名变体保留 I、II、+、++。问面板三选一怎么选时用 jcc_coach 的 augment。"
        ),
        parameters=AUGMENT_POOL_PARAMETERS,
        handler=match_coach.augment_pool,
        timeout=14,
        role=session.role,
    )
