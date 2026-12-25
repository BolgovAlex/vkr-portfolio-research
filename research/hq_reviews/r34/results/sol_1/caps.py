"""Границы R25 по одному проверенному входу до выбора весов"""
from math import ceil, floor

from research.hq_reviews.r20.results.sol_1.run import FEE_FACTOR
from research.hq_reviews.r26.results.sol_1 import decision
from research.hq_reviews.r29.results.sol_1.sources import rows


def assess(packet):
    """Получить состояние, обязательные остатки к выходу и одиночные потолки покупок"""
    files = packet.files
    key = packet.model, packet.signal
    decision.require(
        set(files) == {"state.csv", "holdings.csv", "marks.csv", "forecast.json"},
        key, "неполный или лишний набор файлов OWN",
    )
    states = rows(files["state.csv"], decision.STATE)
    decision.require(len(states) == 1, key, "у входа должен быть один счет")
    state, = states
    model, signal = key
    decision.require((state["model"], state["signal"]) == key, key, "счет другой книги или даты")
    settled = decision.exact(state["settled_usd"], key, "settled_usd")
    decision.require(settled >= 0, key, "отрицательная доступная касса")

    holdings = decision.issue_index(rows(files["holdings.csv"], decision.HOLDINGS), *key, "остатки")
    marks = decision.issue_index(rows(files["marks.csv"], decision.MARKS), *key, "отметки")
    missing = holdings.keys() ^ marks.keys()
    if missing:
        sid = min(missing)
        field = "остатка" if sid in marks else "отметки"
        raise decision.Refusal("UNKNOWN", (*key, sid), f"нет {field} выпуска")

    forced, cash_caps = [], []
    for sid, quote in marks.items():
        issue = *key, sid
        position = holdings[sid]
        qty = decision.exact(position["held_shares"], issue, "held_shares")
        decision.require(qty >= 0 and qty.denominator == 1, issue, "остаток должен быть целым неотрицательным")
        mark = decision.exact(quote["mark_usd"], issue, "mark_usd")
        held_mark = decision.exact(position["mark_usd"], issue, "mark_usd в остатках")
        decision.require(mark == held_mark and mark > 0, issue, "отметки расходятся или неположительны")
        active = quote["active"]
        decision.require(active in ("0", "1"), issue, "неверный active")
        common = dict(model=model, signal=signal, security_id=sid, mark_usd=mark)
        if active == "0":
            if qty > 0:
                limit = ceil(95 * mark)
                gross = qty * limit / 100
                forced.append(dict(
                    **common, shares=int(qty), sell_limit_cents=limit, mark_value_usd=qty * mark,
                    net_at_limit_usd=gross * (2 - FEE_FACTOR),
                ))
        else:
            limit = floor(105 * mark)
            decision.require(limit > 0, issue, "лимит покупки должен быть положительным")
            unit = limit * FEE_FACTOR / 100
            maximum = settled // unit
            reserve = maximum * unit
            free = settled - reserve
            cash_caps.append(dict(
                **common, buy_limit_cents=limit, settled_usd=settled, unit_with_fee_usd=unit,
                max_buy_shares=maximum, reserve_usd=reserve, free_usd=free, shortfall_next_usd=unit - free,
            ))
    return state, forced, cash_caps
