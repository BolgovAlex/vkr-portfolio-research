"""Сравнение целых целей на одной лестнице R165"""

from r165 import feed


def _dominates(left, right):
    return all(x >= y for x, y in zip(left, right, strict=True))


def frontier(rows):
    """Счетчики по сигналам, с раздельным учетом полных и неполных целей"""
    result = {
        book: {
            status: {
                size: dict(n=0, pending=0, more_safe=0, more_wait=0, two_steps=0)
                for size in feed.SIZES
            }
            for status in feed.USABLE
        }
        for book in feed.BOOKS
    }
    for row in rows:
        status = row["status"]
        if status in ("IDLE", "STOP", "EXIT"):
            continue
        groups = result[row["book"]][status]
        for size in feed.SIZES:
            plans = row["variants"][size]["plans"]
            step, wait, safe = (plans[key] for key in ("STEP", "WAIT", "SAFE"))
            feed.require(all(p["ok"] for p in (step, wait, safe)), "STOP: отказ плана")
            q, w, s = step["q"], wait["q"], safe["q"]
            feed.require(
                _dominates(q, w) and _dominates(w, s),
                "STOP: нарушен порядок STEP >= WAIT >= SAFE",
            )
            counts = groups[size]
            counts["n"] += 1
            counts["pending"] += int(step["P2"] > 0)
            counts["more_safe"] += int(q != s)
            counts["more_wait"] += int(q != w)
            counts["two_steps"] += int(step["steps"] >= 2)
    return result
