import asyncio
from unittest.mock import Mock

from plugin.plugins.jcc_yui_companion.coach import MatchCoach
from plugin.plugins.jcc_yui_companion.companion import CompanionSession
from plugin.plugins.jcc_yui_companion.match_state import MatchContext


def test_older_round_requires_confirmation_and_correction_preserves_completed_rounds():
    match = MatchContext()
    assert match.update({"round": "3-2", "augment_picks": ("高级贷款",), "augment_pick_round": "3-2"}, "player", 10)
    assert match.update({
        "round": "4-3", "gold": 32, "augment_options": ({"name": "耐心学习"},),
        "augment_picks": ("存心失利",), "augment_pick_round": "4-3",
    }, "player", 20)
    before = match.view(20)

    assert not match.update({"round": "4-2", "health": 28}, "player", 21)
    assert not match.update({"round": "4-2", "round_corrected": True}, "screen", 22)
    assert match.view(20) == before

    assert match.update({"round": "4-2", "round_corrected": True, "health": 28}, "player", 23)
    facts, _ = match.view(23)
    assert facts == {"round": "4-2", "health": 28, "augment_picks": ["高级贷款"]}
    assert match.review.entries("3-2")[0]["selected_augments"] == ["高级贷款"]
    assert not match.review.entries("4-3")
    assert not match.augment_observations("4-3", "4-2")


def test_coach_round_correction_and_new_match_through_chat_entries():
    session = CompanionSession(Mock())
    references = Mock()
    references.catalogue.cached_season.return_value = None
    coach = MatchCoach(session, references, Mock())

    async def check():
        await session.companion(action="start")
        await coach.coach(snapshot={"round": "3-2", "augment_picks": ["存心失利"], "augment_pick_round": "3-2"})
        await coach.coach(snapshot={"round": "4-3", "gold": 32})
        question = await coach.coach(snapshot={"round": "4-2"})
        assert question["status"] == "round_confirmation"
        assert question["rules"]["priority"] == "clarify"
        assert (await coach.coach(snapshot={"gold": 25}))["status"] == "match_confirmation"

        updated = await coach.coach(snapshot={"round": "4-2", "round_corrected": True})
        assert updated["facts"]["round"] == "4-2"
        assert not session.match_needs_confirmation
        review = await session.companion(action="review", round="3-2")
        assert review["key_rounds"][0]["selected_augments"] == ["存心失利"]

        await session.companion(action="new_match")
        assert (await coach.coach(snapshot={"round": "2-1"}))["facts"] == {"round": "2-1"}
        assert (await session.companion(action="review", round="3-2"))["status"] == "no_review"

    asyncio.run(check())


def test_purchase_receipt_deduplicates_and_requires_recount_on_round_change():
    match = MatchContext()
    assert match.update({
        "round": "4-2", "gold": 32, "shop": ({"name": "金克丝", "cost": 4},), "pairs": ("金克丝",),
        "chase": {"champion": "金克丝", "target_stars": 3, "own": 5, "match_gold_floor": 30},
    }, "player", 1)
    old_reference = match.view(1)[0]["chase"]["own_reference"]
    purchase = {"round": "4-2", "chase": {"purchase": {"basis": old_reference, "copies": 1}}}
    assert match.record_chase_purchase(purchase, "player", 2) == "recorded"
    facts, _ = match.view(2)
    assert facts["chase"]["own"] == 6
    assert facts["pairs"] == []
    assert "gold" not in facts and "shop" not in facts
    assert match.record_chase_purchase(purchase, "player", 3) == "already_recorded"
    assert match.view(3)[0]["chase"]["own"] == 6

    new_reference = facts["chase"]["own_reference"]
    purchase = {"round": "4-3", "chase": {"purchase": {"basis": new_reference, "copies": 1}}}
    assert match.record_chase_purchase(purchase, "player", 4) == "new_round"
    facts, _ = match.view(4)
    assert facts["round"] == "4-3"
    assert facts["chase"] == {"champion": "金克丝", "target_stars": 3, "match_gold_floor": 30}
    assert match.record_chase_purchase(purchase, "player", 5) == "recount"


def test_shop_expires_before_player_numbers_and_recent_numbers_survive_conflicting_screen():
    match = MatchContext()
    assert match.update({"round": "3-2", "gold": 26, "shop": ({"name": "金克丝"},)}, "player", 100)
    assert not match.update({"gold": 30}, "screen", 99)
    assert match.update({"gold": 25}, "screen", 110)
    assert match.view(122)[0] == {"round": "3-2", "gold": 26}
    assert match.number_conflicts() == {"gold": 25}
    assert match.update({"gold": 25}, "screen", 136)
    facts, observations = match.view(136)
    assert facts["gold"] == 25
    assert observations["gold"]["source"] == "screen"
    assert not match.number_conflicts()


def test_correcting_a_round_with_a_purchase_waits_for_a_new_holdings_total():
    match = MatchContext()
    assert match.update({"round": "4-3", "chase": {"champion": "金克丝", "own": 5}}, "player", 1)
    old_reference = match.view(1)[0]["chase"]["own_reference"]
    corrected = {"round": "4-2", "round_corrected": True,
                 "chase": {"purchase": {"basis": old_reference, "copies": 1}}}
    assert match.record_chase_purchase(corrected, "player", 2) == "new_round"
    facts, _ = match.view(2)
    assert facts["round"] == "4-2" and facts["chase"] == {"champion": "金克丝"}
    assert match.record_chase_purchase(corrected, "player", 3) == "recount"


def test_augment_correction_replaces_only_the_named_pick_and_is_idempotent():
    match = MatchContext()
    assert match.update({"round": "2-1", "augment_picks": ("珠光莲花 I",), "augment_pick_round": "2-1"}, "player", 1)
    assert match.update({"round": "3-2", "augment_picks": ("高级贷款",), "augment_pick_round": "3-2"}, "player", 2)
    assert not match.correct_augment("3-2", "不同选项", "存心失利", 3)
    assert match.correct_augment("3-2", "高级贷款", "存心失利", 4)
    assert match.correct_augment("3-2", "高级贷款", "存心失利", 5)
    assert match.review.entries("3-2")[0]["selected_augments"] == ["存心失利"]
    assert match.review.entries("2-1")[0]["selected_augments"] == ["珠光莲花 I"]
    assert match.view(5)[0]["augment_picks"] == ["珠光莲花 I", "存心失利"]
