"""Диагностика принудительной второй оплаты сверх лимита R164"""

from math import fsum

from r164 import feed

CHECKS = ("cash", "direction", "issue", "total")


def _violations(entry, plan, limit, price):
    capital = plan["A"] + (limit - price) * plan["D"] / 10_000
    cash = fsum((
        entry["cash"], -plan["first"], plan["L"], -(1 + price / 10_000) * plan["D"],
    ))
    return (
        cash < -feed.EPS,
        plan["stock"] - capital * entry["W"] > feed.EPS,
        plan["top"] - 0.1 * capital > feed.EPS,
        plan["stock"] - 0.8 * capital > feed.EPS,
    )


def execution(rows):
    """Счетчики сигналов, на которых полная оплата при bp + 1 нарушает условия"""
    result = {
        book: {
            str(bp): dict.fromkeys(("delayed", "pending", *CHECKS), 0)
            for bp in feed.BPS
        }
        for book in feed.BOOKS
    }
    for row in rows:
        for book in feed.BOOKS:
            entry = row["books"][book]
            for bp in feed.BPS:
                plan = entry["plans"][bp]["split"]
                counts = result[book][str(bp)]
                counts["delayed"] += int(entry["delayed"])
                feed.require(not any(_violations(entry, plan, bp, bp)), "Условия по предельной цене")
                if plan["D"] > feed.EPS:
                    counts["pending"] += 1
                    flags = _violations(entry, plan, bp, bp + 1)
                    for key, failed in zip(CHECKS, flags, strict=True):
                        counts[key] += int(failed)
    return result
