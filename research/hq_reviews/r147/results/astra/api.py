"""Сертификат максимума номинала при нулевом смещении и комиссии 10 б.п."""

from fractions import Fraction as Q


def _bound(n, u, v):
    return Q(3, 4) * (1 - v) - (u + v) * max(n - 1, 0)


def certificate(row) -> dict:
    """Число положительных целей, запас теоремы и запасы двух сроков"""
    status = row["status"]
    if status == "STOP":
        return dict(status=status, n=None, bound=None, due_slack=None, remaining_slack=None)
    plan = row["clip"]
    if status not in ("FULL", "CUT") or plan is None:
        raise ValueError("Неверный допуск")
    n = sum(x > 0 for x in row["a"])
    f = Q(1, 1000)
    residue = Q(3, 4) * (plan["stock"] - plan["high"])
    return dict(status=status, n=n, bound=_bound(n, f, f),
                due_slack=plan["cash"] + residue - row["due"],
                remaining_slack=plan["cash"] + (1 - f) * residue - row["remaining"])
