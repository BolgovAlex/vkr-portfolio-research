"""Точный допуск по известным на сигнале позициям и годовым стартам"""

from fractions import Fraction as Q


_FEE = Q(3, 10_000)


def _balance(row, scale):
    # Денежная проводка от старой кассы, включая обязательные продажи
    c, e = row["c"], row["e"]
    goals = tuple(scale * x for x in row["x"])
    moves = [x - old for x, old in zip(goals, c, strict=True)]
    bought = sum((v for v in moves if v > 0), Q(0))
    sold = e + sum((-v for v in moves if v < 0), Q(0))
    cash = 1 - e - sum(c, Q(0)) + (1 - _FEE) * sold - (1 + _FEE) * bought
    stock = sum(goals, Q(0))
    capital = cash + stock
    return dict(cash=cash, A=capital, stock=stock,
                name_slack=capital / 10 - max(goals, default=Q(0)),
                stock_slack=4 * capital / 5 - stock)


def certificate(row) -> dict:
    """Проверка без полей исхода, без обращения к готовому ответу guard"""
    history = row["history"]
    if not 1 <= len(history) <= 12 or min(history) <= 0:
        raise ValueError("Неполная или неверная история стартов")
    reserve = Q(3, 4) * max(history) / history[-1]
    if reserve != row["D"]:
        raise ValueError("Порог не соответствует истории")
    old = sum(row["c"], Q(0)) + row["e"]
    if (len(row["x"]) != len(row["c"]) or old > 1
            or min((row["e"], *row["x"], *row["c"])) < 0):
        raise ValueError("Несогласованные позиции")
    liquidation = 1 - _FEE * old
    reason = None
    if liquidation < reserve:
        status = "STOP"
        reason = "CAPITAL" if reserve > 1 else "EXIT_COST"
    else:
        raw = _balance(row, Q(1))
        allowed = min(raw["cash"] - reserve, raw["name_slack"], raw["stock_slack"]) >= 0
        status = "FULL" if allowed else "CUT"
    return dict(status=status, reserve=reserve, liquidation=liquidation, reason=reason)
