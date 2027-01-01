"""Разовая плата и точное восстановление кассового и рискованного допусков"""

from fractions import Fraction


FEES_BP = (0, 10, 100)
COUNTS = ("cash", "risk", "both", "cut", "residual")
EQUALITIES = ("cash", "risk", "both")
ONE = Fraction(1)


def _maximum_fee(z, q, limit):
    if z == 0:
        return None
    return min(ONE / z - 1, limit / z - q)


def _margins(z, q, a, limit):
    return ONE - (1 + a) * z, limit - z * (q + a)


def _restore(z, q, a, cap):
    return min(z, ONE / (1 + a), cap(q + a))


def _summarize(rows, feed):
    if not rows:
        raise ValueError("Нет окон")
    rates = {str(bp): Fraction(bp, 10000) for bp in FEES_BP}
    results = {key: dict.fromkeys(COUNTS, 0) for key in rates}
    equality = {key: dict.fromkeys(EQUALITIES, 0) for key in rates}

    for row in rows:
        z, q = row["z_r"], row["q_max"]
        if (
            type(z) not in (int, Fraction) or type(q) not in (int, Fraction)
            or not 0 <= z <= 1 or q >= 1 or z * q > feed.LIMIT
        ):
            raise ValueError("Исходный допуск или точность входа")
        headroom = _maximum_fee(z, q, feed.LIMIT)

        for key, a in rates.items():
            free, risk_room = _margins(z, q, a, feed.LIMIT)
            adjusted = _restore(z, q, a, feed.cap)
            cash, risk = free < 0, risk_room < 0
            cut = adjusted < z
            residual = min(_margins(adjusted, q, a, feed.LIMIT)) < 0
            if cut != (cash or risk) or cut != (headroom is not None and a > headroom):
                raise ValueError("Противоречие ценового допуска")

            counts = results[key]
            counts["cash"] += cash
            counts["risk"] += risk
            counts["both"] += cash and risk
            counts["cut"] += cut
            counts["residual"] += residual

            eq = equality[key]
            eq["cash"] += free == 0
            eq["risk"] += risk_room == 0
            eq["both"] += free == risk_room == 0

    return results, equality


def friction(rows):
    """Счетчики окон при каждой ставке для исходного и уменьшенного перевода"""
    from r156 import feed

    counts, _ = _summarize(rows, feed)
    return counts
