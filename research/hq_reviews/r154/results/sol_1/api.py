"""Границы одного фиксированного бюджета после открытия исхода"""

from math import fsum, isfinite, log, log1p
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r154 import feed


def _log_gap(a, b):
    relative = (a - b) / b
    return log1p(relative) if relative > -1 else log(a) - log(b)


def month(row):
    """Посчитать ориентиры, без записи в исходные решения"""
    feed.require("actual" in row and "net" in row, "Нет закрытия после фиксации решений")
    r, caps, budget, hold, after_cost = (row[k] for k in ("actual", "caps", "budget", "hold", "A"))
    feed.require(
        len(r) == len(caps) == len(hold) and all(isfinite(x) and x >= -1 for x in r),
        "Исход и границы покупок",
    )
    feed.require(
        isfinite(after_cost) and after_cost > 0 and abs(row["total"] - fsum(caps)) <= feed.EPS,
        "Капитал и доступные покупки",
    )
    upper_p = feed.allocate(caps, budget, r)
    lower_p = feed.allocate(caps, budget, tuple(-x for x in r))

    def capital(p, existing=None):
        x = tuple(h + buy for h, buy in zip(hold, p, strict=True))
        feed.require(
            abs(fsum(p) - budget) <= feed.EPS
            and all(0 <= buy <= cap for buy, cap in zip(p, caps, strict=True))
            and all(x0 >= 0 for x0 in x)
            and max(x, default=0) <= 0.1 * after_cost + feed.EPS
            and fsum(x) <= 0.8 * after_cost + feed.EPS,
            "Достижимость при общих лимитах",
        )
        if existing is not None:
            feed.require(
                all(abs(u - v) <= feed.EPS for u, v in zip(x, existing, strict=True)),
                "Сохраненные позиции",
            )
        value = after_cost + feed.change(x, r)
        feed.require(isfinite(value) and value > 0, "Множитель закрытия")
        return value

    upper, lower = capital(upper_p), capital(lower_p)
    rules = {k: capital(row["p"][k], row["x"][k]) for k in feed.RULES}
    u = rules["U"]
    feed.require(
        all(lower - feed.EPS <= v <= upper + feed.EPS and abs(log(v) - row["net"][k]) <= feed.EPS
            for k, v in rules.items()),
        "Границы и сохраненное закрытие",
    )

    shifted = fsum(abs(x - y) for x, y in zip(upper_p, lower_p, strict=True)) / 2
    available = [x for x, cap in zip(r, caps, strict=True) if cap > 0]
    range_returns = max(available) - min(available) if available else 0.0
    cash_width = upper - lower
    cash_bound = shifted * range_returns
    feed.require(
        shifted <= budget + feed.EPS and -feed.EPS <= cash_width <= cash_bound + feed.EPS,
        "Граница перемещенного номинала",
    )
    limited = row["ready"] and row["total"] - budget > feed.EPS
    choice = limited and budget > feed.EPS and sum(x > feed.EPS for x in caps) >= 2
    return dict(
        upper_u=_log_gap(upper, u), lower_u=_log_gap(lower, u),
        gap_B=_log_gap(upper, rules["B"]), gap_H=_log_gap(upper, rules["H"]),
        cash_width=cash_width, cash_bound=cash_bound, log_width=_log_gap(upper, lower),
        available_choice=choice, limited=limited,
        B_U=_log_gap(rules["B"], u), H_U=_log_gap(rules["H"], u),
        B_H=_log_gap(rules["B"], rules["H"]),
    )


def bounds(rows):
    months = tuple(map(month, rows))
    count = len(months)
    interval = feed.interval([r["upper_u"] for r in months], block=6)
    return dict(
        mean=interval["mean"], low=interval["low"], high=interval["high"],
        worst=fsum(r["lower_u"] for r in months) / count,
        gap_B=fsum(r["gap_B"] for r in months) / count,
        gap_H=fsum(r["gap_H"] for r in months) / count,
    )
