"""Use confirmed shop offers alongside the existing turn and trait advice."""

from collections import defaultdict

from .catalogue import clean
from .catalogue_entries import NameKey, canonical_name, normalize, reported_champion
from .chase import MIN_REFRESH_BUDGET, ready_bench_move

SHOP_SIZE = 5
SHOP_SCHEMA = {
    "type": "array",
    "maxItems": SHOP_SIZE,
    "description": "当前商店里已确认可以买的单星弈子。同名两格就填两项。看不清的格子省略。",
    "items": {
        "type": "object",
        "properties": {
            "name": {"type": "string", "maxLength": 36},
            "cost": {"type": "integer", "minimum": 0, "maximum": 20, "description": "这格当前买价，未知时省略。"},
            "form": {
                "type": "string", "maxLength": 36,
                "description": "有多种形态时填这格实际显示的形态。同形态的持有量用 board 和 bench 的弈子、形态与星级核对。",
            },
        },
        "required": ["name"],
        "additionalProperties": False,
    },
}


def clean_shop(value: list) -> tuple[dict, ...]:
    offers = []
    for offer in value[:SHOP_SIZE]:
        if isinstance(offer, str):
            offer = {"name": offer}
        if not isinstance(offer, dict):
            continue
        identity = reported_champion(clean(offer.get("name"))[:36], clean(offer.get("form"))[:36])
        if identity is None:
            continue
        name, form = identity
        if not normalize(name):
            continue
        card = {"name": name}
        cost = offer.get("cost")
        if type(cost) is int and 0 <= cost <= 20:
            card["cost"] = cost
        if form:
            card["form"] = form
        offers.append(card)
    return tuple(offers)


def completing_offers(facts: dict, *, name_key: NameKey = canonical_name) -> list[dict]:
    plan = facts.get("chase", {})
    target = plan.get("target_stars")
    target_name = name_key(plan.get("champion", ""))
    pairs = {name_key(name) for name in facts.get("pairs", ())}
    members = defaultdict(list)
    for location in ("board", "bench"):
        for member in facts.get(location, ()):
            if identity := reported_champion(member["name"], member.get("form", "")):
                name, form = identity
                members[name_key(name)].append((normalize(form), member.get("stars")))
    groups = defaultdict(list)
    for card in clean_shop(list(facts.get("shop", ()))):
        groups[name_key(card["name"]), normalize(card.get("form", ""))].append(card)
    offers = []
    for (name, form), cards in groups.items():
        owned = members.get(name, ())
        confirmed_pair = sum(member_form == form and stars == 1 for member_form, stars in owned) == 2
        if form:
            reported_pair = name in pairs and len(owned) == 2 and all(
                member_form == form and stars in (None, 1) for member_form, stars in owned
            )
            if confirmed_pair or reported_pair:
                offers.append({"cards": cards, "need": 1, "stars": 2})
            continue
        if any(member_form for member_form, _ in owned):
            continue
        own = plan.get("own") if name == target_name else None
        needed = 3 ** (target - 1) - own if target and own is not None else 0
        if name in pairs:
            offers.append({"cards": cards, "need": 1, "stars": 2})
        elif confirmed_pair and (target, needed) != (2, 1):
            # A missing form must be unambiguous in the current catalogue.
            offers.append({"cards": cards, "need": 1, "stars": 2, "verify_champion": True})
        if 0 < needed <= len(cards) and ((target, needed) != (2, 1) or name not in pairs):
            offers.append({"cards": cards, "need": needed, "stars": target})
    return offers


def price_offers(offers: list[dict], catalogue_prices: dict[str, int], *, name_key: NameKey = canonical_name) -> list[dict]:
    priced = []
    for offer in offers:
        name = offer["cards"][0]["name"]
        form = offer["cards"][0].get("form", "")
        reference = None if form else catalogue_prices.get(name_key(name))
        if offer.get("verify_champion") and reference is None:
            continue
        prices = [(card.get("cost", reference), "cost" not in card) for card in offer["cards"]]
        known = sorted((price, estimated) for price, estimated in prices if price is not None)
        needed = offer["need"]
        selected = known[:needed]
        confirmed = [price for price, estimated in known if not estimated][:needed]
        cost = sum(price for price, _ in selected) if len(selected) == needed else None
        priced.append({
            "name": name, "need": needed, "stars": offer["stars"], "cost": cost,
            "confirmed_prices": confirmed if len(confirmed) == needed else [],
            "catalogue_price": any(estimated for _, estimated in selected),
            "has_unknown_price": any(estimated for _, estimated in prices),
            **({"form": form} if form else {}),
        })
    return priced


def compare_turn(
    facts: dict, synergies: dict, offers: list[dict], fallback: dict, pace: dict, *, name_key: NameKey = canonical_name,
) -> dict:
    if fallback["priority"] in ("ended", "target_reached"):
        return fallback

    gold = facts.get("gold")
    plan = facts.get("chase", {})
    floor = plan.get("gold_floor", plan.get("match_gold_floor", 0))
    budget = max(0, (gold or 0) - floor)
    affordable = []
    for offer in offers:
        confirmed = offer.get("confirmed_prices", ())
        confirmed_total = sum(confirmed) if confirmed else None
        if confirmed_total is not None and confirmed_total <= budget:
            affordable.append({**offer, "cost": confirmed_total, "catalogue_price": False})
        elif offer["cost"] is not None and offer["cost"] <= budget:
            affordable.append(offer)
    bench_move = ready_bench_move(facts, synergies)
    if affordable:
        on_board: dict[tuple[str, str], int] = {}
        for unit in facts.get("board", ()):
            if identity := reported_champion(unit["name"], unit.get("form", "")):
                name, form = identity
                key = name_key(name), normalize(form)
                on_board[key] = max(on_board.get(key, 0), len(unit.get("equipment", ())))
        targets = {name_key(name) for name in facts.get("targets", ())}
        pressure = pace["priority"] in ("survive", "stabilize", "improve_board")

        def rank(offer):
            name = name_key(offer["name"])
            form = normalize(offer.get("form", ""))
            equipped = on_board.get((name, form))
            immediate = equipped is not None or (not facts.get("board_complete") and not form and name in targets)
            tracked = immediate and name in targets
            return (
                pressure and not immediate, -offer["stars"], not immediate, not tracked, -(equipped or 0),
                offer["catalogue_price"], offer["cost"],
            )

        best = min(affordable, key=rank)
        name, cost, stars, count = best["name"], best["cost"], best["stars"], best["need"]
        form = best.get("form", "")
        label = f"{form} {name}" if form else name
        if best["catalogue_price"]:
            next_move = (
                f"先核对实际买价。商店凑齐这 {count} 张{label}估计共 {cost} 金，"
                f"买完能留至少 {floor} 金就可以拿来合 {stars} 星。"
            )
        else:
            prices = best.get("confirmed_prices", ())
            individual = f"（{'、'.join(f'{price} 金' for price in prices)}）" if len(set(prices)) > 1 else ""
            next_move = (
                f"先买商店里的 {count} 张{label}{individual}合 {stars} 星，共花 {cost} 金。"
                "上场后再决定要不要搜。"
            )
        reason = "所需的升星牌都已经在商店里。"
        champion_key = name_key(name)
        if (champion_key, normalize(form)) in on_board:
            reason += "这名弈子就在场上，升星能直接补战力。"
        elif champion_key in targets:
            reason += "这是你已指定优先培养的弈子。"
        advice = {
            "priority": "buy_upgrade",
            "next": next_move,
            "reason": reason,
            "champion": name, "upgrade_stars": stars, "copies_to_buy": count,
            "recheck": "买牌或刷新之后，按新的金币和商店重新判断。",
            **({"form": form} if form else {}),
        }
        price_key = "estimated_spend_gold" if best["catalogue_price"] else "spend_gold"
        advice[price_key] = cost
        if bench_move:
            advice["alternative"] = bench_move
        return advice
    if bench_move:
        return {
            "priority": "bench_upgrade",
            "next": bench_move,
            "reason": "这一步能立即开羁绊，花费 0 金。",
            "recheck": "上场后再决定要不要花钱。",
        }

    if offers:
        if gold is None:
            return {"priority": "clarify", "question": "你现在有多少金币？"}
        if missing_cost := next(
            (card for card in offers if card["cost"] is None or card["catalogue_price"] or card.get("has_unknown_price")),
            None,
        ):
            name = missing_cost["name"]
            label = f"{missing_cost['form']} {name}" if "form" in missing_cost else name
            return {"priority": "clarify", "question": f"商店这张{label}现在卖多少金币？"}
        return {
            "priority": "hold_shop_offer",
            "next": "商店有升星牌。可以先考虑锁住这排，等金币够了再买。",
            "reason": f"当前有 {gold} 金，买牌后要留至少 {floor} 金。",
        }

    level_up_cost = facts.get("level_up_cost")
    if pace["priority"] == "level_if_useful" and level_up_cost is not None and gold is not None:
        after = gold - level_up_cost
        if after < floor and fallback["priority"] == "level_if_useful":
            return {"priority": "hold_gold", "next": f"先守住 {floor} 金。现在升人口会只剩 {after} 金。"}
        level_options = [
            option for option in synergies.get("level_options", ())
            if any(not gain["unique"] for gain in option["gains"])
        ]
        if after >= floor and level_options and not synergies.get("stale"):
            option = level_options[0]
            gain = next(gain for gain in option["gains"] if not gain["unique"])
            return {
                "priority": "level_for_trait",
                "next": f"升人口后上{option['add']}，能开到 {gain['to']} {gain['name']}，还剩 {after} 金。",
                "spend_gold": level_up_cost,
                "champion": option["add"],
            }
    if (
        floor and gold is not None and gold - floor < MIN_REFRESH_BUDGET
        and fallback["priority"] == "stabilize" and facts.get("pairs")
    ):
        return {"priority": "hold_gold", "next": f"按你定的 {floor} 金底线先停搜，用手上的牌打一轮。"}
    return fallback
