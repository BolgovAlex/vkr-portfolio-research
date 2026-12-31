"""Сертификат двух сроков для сохраненного плана, тариф 10 б.п."""

from fractions import Fraction


def certificate(row) -> dict:
    """Вернуть точные запасы до и после следующей продажи по полям сигнала"""
    status, plan = row["status"], row["guard"]
    if status == "STOP" and plan is None:
        return dict(status=status, due_slack=None, remaining_slack=None, early_reject=None)
    if status not in ("FULL", "CUT") or plan is None:
        raise ValueError("Статус не согласован с планом")

    # Один максимум исключается один раз, даже если его делят несколько бумаг
    x = row["x"]
    other = sum(x, Fraction(0)) - max(x, default=Fraction(0))
    residual = Fraction(3, 4) * plan["scale"] * other
    before = plan["cash"] + residual
    after = before - residual / 1000
    return dict(status=status, due_slack=before - row["due"],
                remaining_slack=after - row["remaining"], early_reject=after < row["due"])
