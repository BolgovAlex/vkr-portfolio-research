"""Точные границы цены второго этапа STEP"""

from r165 import feed

CHECKS = ("cash", "direction", "issue", "stocks")
PLAN_BP = 10_000 * feed.S


def _bounds(r, p):
    """Верхние границы в б.п. для фиксированных целых количеств"""
    feed.require(p["ok"] and p["P2"] >= 0, "Недопустимый STEP")
    if p["P2"] == 0:
        return None

    positions = tuple(q * price for q, price in zip(p["q"], r["z"], strict=True))
    weighted = tuple(zip(positions, r["w"], strict=True))
    feed.require(all(w > 0 or value == 0 for value, w in weighted), "Позиция вне цели")
    required = max((value / w for value, w in weighted if w > 0), default=feed.ZERO)
    top = max(positions, default=feed.ZERO)
    cost_per_bp = (1 + feed.F) * p["P2"] / 10_000
    return {
        "cash": PLAN_BP + p["after"] / cost_per_bp,
        "direction": PLAN_BP + (p["B"] - required) / cost_per_bp,
        "issue": PLAN_BP + (p["B"] - top / feed.ISSUE) / cost_per_bp,
        "stocks": PLAN_BP + (p["B"] - p["invested"] / feed.STOCK) / cost_per_bp,
    }


def _second_order(r, p, *, sales_complete, credit_received, quote_bp):
    """Проверка второй заявки перед списанием, при подтвержденной первой оплате"""
    zero = (0,) * len(p["second"])

    def blocked(status, reason):
        return dict(status=status, reason=reason, quantity=zero, debit=feed.ZERO)

    bounds = _bounds(r, p)
    if bounds is None:
        return blocked("SKIP", "второй покупки нет")
    if sales_complete is None:
        return blocked("UNKNOWN", "продажи не подтверждены")
    if not sales_complete:
        return blocked("STOP", "неполная продажа")
    if credit_received is not None and credit_received < (1 - feed.F) * p["sold"]:
        return blocked("WAIT", "выручка не поступила целиком")
    if credit_received is None or quote_bp is None:
        return blocked("UNKNOWN", "нет подтвержденной кассы или цены")
    feed.require(type(quote_bp) in (feed.Q, int) and quote_bp >= 0, "Надбавка к цене")
    if quote_bp > PLAN_BP:
        return blocked("STOP", "цена выше согласованного предела")
    if any(quote_bp > bound for bound in bounds.values()):
        return blocked("STOP", "нарушение кассы или долей")

    debit = (1 + feed.F) * p["P2"] * (1 + feed.Q(quote_bp) / 10_000)
    return dict(status="RELEASE", reason="допуск", quantity=p["second"], debit=debit)


def execution(rows):
    """Счетчики условного полного исполнения при 11 и 25 б.п."""
    result = {
        book: {
            status: {
                size: dict.fromkeys(("n", "pending", *CHECKS, "within25"), 0)
                for size in feed.SIZES
            }
            for status in feed.USABLE
        }
        for book in feed.BOOKS
    }
    for row in rows:
        status = row["status"]
        if status not in feed.USABLE:
            continue
        for size in feed.SIZES:
            r = row["variants"][size]
            counts = result[row["book"]][status][size]
            counts["n"] += 1
            bounds = _bounds(r, r["plans"]["STEP"])
            if bounds is not None:
                counts["pending"] += 1
                for name, bound in bounds.items():
                    counts[name] += int(11 > bound)
                counts["within25"] += int(25 <= min(bounds.values()))
    return result
