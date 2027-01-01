"""Сводка условных внешних заявок по двум книгам одного владельца"""

from fractions import Fraction

from r167 import feed


_ORDER_KEYS = ("orders_before", "orders_same", "orders_after", "full", "partial")


def _orders(a, b, pair):
    counts = dict.fromkeys(_ORDER_KEYS, 0)
    net_orders = []
    removed = feed.ZERO
    for a_old, b_old, a_target, b_target, da, db in zip(
        a["old"], b["old"], a["target"], b["target"], a["d"], b["d"], strict=True
    ):
        old = feed.HALF * (a_old + b_old)
        target = feed.HALF * (a_target + b_target)
        net_order = target - old
        if net_order != feed.HALF * (da + db):
            raise ValueError("Итоговая позиция расходится с суммой заявок")

        opposite = da < 0 < db or db < 0 < da
        counts["orders_before"] += bool(da) + bool(db)
        counts["orders_same"] += 2 if opposite else int(bool(da or db))
        counts["orders_after"] += net_order != 0
        if opposite:
            counts["partial" if net_order else "full"] += 1
            removed += feed.HALF * min(abs(da), abs(db))
        net_orders.append(net_order)

    # Выходы без ключа учитываются один раз в каждой схеме
    exits = feed.HALF * (a["E"] + b["E"])
    gross_p = feed.HALF * (a["P"] + b["P"])
    gross_matched_s = feed.HALF * ((a["S"] - a["E"]) + (b["S"] - b["E"]))
    net_p, net_matched_s = feed.sides(net_orders, feed.ZERO)
    if not (
        gross_p - net_p == gross_matched_s - net_matched_s == removed == pair["X"]
        and gross_p == pair["gross_p"]
        and gross_matched_s == pair["gross_s"] - exits
        and net_p == pair["P"]
        and net_matched_s == pair["S"] - exits
    ):
        raise ValueError("Невязка покупок, продаж или выходов без ключа")
    return counts


def _summarize(rows):
    rates = {str(pct): Fraction(pct, 100) for pct in feed.GRID}
    result = {
        name: {
            "n": 0,
            "crossed": 0,
            "grid": {pct: {"pool_ok": 0, "net_ok": 0} for pct in rates},
            **dict.fromkeys(_ORDER_KEYS, 0),
        }
        for name in feed.PAIRS
    }
    notes = {
        "months_with_unkeyed_exit": dict.fromkeys(feed.BOOKS, 0),
        "hb_zero": {"separate_ok": 0, "lock_ok": 0},
    }
    for row in rows:
        books = row["books"]
        for book in feed.BOOKS:
            notes["months_with_unkeyed_exit"][book] += books[book]["E"] > 0
        for name, summary in result.items():
            a, b = (books[book] for book in name)
            pair = row["pairs"][name]
            for key, count in _orders(a, b, pair).items():
                summary[key] += count
            summary["n"] += 1
            summary["crossed"] += pair["X"] > feed.EPS
            for pct, rho in rates.items():
                gaps = feed.gaps(a, b, pair, rho)
                summary["grid"][pct]["pool_ok"] += gaps["POOL"] <= feed.EPS
                summary["grid"][pct]["net_ok"] += gaps["NET"] <= feed.EPS
                if name == "HB" and not rho:
                    notes["hb_zero"]["separate_ok"] += gaps["SEPARATE"] <= feed.EPS
                    notes["hb_zero"]["lock_ok"] += gaps["LOCK"] <= feed.EPS
    return result, notes


def external(rows):
    """Счетчики R167 по каждой паре книг на равных начальных долях"""
    result, _ = _summarize(rows)
    return result
