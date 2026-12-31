"""Средний эффект и общие параметры перехода при одной ставке"""

from math import fsum


def _different(left, right, eps):
    return any(abs(x - y) > eps for x, y in zip(left, right, strict=True))


def _metrics(row, eps):
    return dict(
        mean=row["net"]["B"] - row["net"]["H"],
        changed=_different(row["p"]["B"], row["p"]["H"], eps),
        expense=1 - row["A"],
        equity=fsum(row["x"]["U"]) / row["A"],
        purchase=row["budget"],
    )


def friction(rows):
    """Разность B минус H, число разных пакетов, расходы и доля акций"""
    from r154 import feed

    if not rows:
        raise ValueError("Нет месячных переходов")
    metrics = tuple(_metrics(row, feed.EPS) for row in rows)
    return dict(
        mean=fsum(row["mean"] for row in metrics) / len(rows),
        changed=sum(row["changed"] for row in metrics),
        expense=fsum(row["expense"] for row in metrics) / len(rows),
        equity=fsum(row["equity"] for row in metrics) / len(rows),
    )
