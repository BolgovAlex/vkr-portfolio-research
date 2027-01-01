"""Постоянная смесь готовых составов и ошибки прогноза их лог-разности"""

import sys
from itertools import combinations
from fractions import Fraction
from math import fsum, isclose, log1p
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r172 import feed


def _interior(factors):
    """Доля первого состава растет от нуля до единицы"""
    left = right = Fraction(0)
    for x, y in factors:
        feed.require(
            isinstance(x, Fraction) and isinstance(y, Fraction) and min(x, y) > 0,
            "Множители",
        )
        left += (x - y) / y
        right += (x - y) / x
    return "YES" if left > 0 and right < 0 else "NO"


def _half(plans):
    first, second, jensen = [], [], []
    for p in plans:
        x, y = p["g"]
        mid = (x + y) / 2
        a, b = feed.spread(mid, x), feed.spread(mid, y)
        j = log1p(float((x - y) ** 2 / (4 * x * y))) / 2
        feed.require(
            isclose(b - a, p["d"], rel_tol=1e-13, abs_tol=1e-15)
            and isclose((a + b) / 2, j, rel_tol=1e-13, abs_tol=1e-15),
            "Тождества середины",
        )
        first.append(a)
        second.append(b)
        jensen.append(j)
    return dict(half_first=first, half_second=second, jensen=jensen)


def _errors(active):
    h = [(p["pred"]["H"] - p["d"]) ** 2 for p in active]
    b = [(p["pred"]["B"] - p["d"]) ** 2 for p in active]
    return dict(mse_h=h, mse_b=b, mse_gain=[x - y for x, y in zip(h, b, strict=True)])


def _publish(columns, scale, prior):
    """Защищаем связанную тройку целиком до пересчета единиц и округления"""
    checked = prior.copy()
    for values in columns.values():
        if feed.support(values) < 5 or any(
            feed.support([x - y for x, y in zip(values, other, strict=True)]) < 5
            for other in checked
        ):
            return dict.fromkeys(columns)
        checked.append(values)
    prior.extend(columns.values())
    return {
        name: round(fsum(v) / len(v) * scale, 6)
        for name, v in columns.items()
    }


def _hidden_pairs(spreads):
    """Две полусмеси вместе восстанавливают разность концов каждой пары"""
    hidden = {k for k, values in spreads.items() if feed.support(values) < 5}
    eligible = [k for k in feed.PAIRS if k not in hidden]
    for a, b in combinations(eligible, 2):
        delta = [x - y for x, y in zip(spreads[a], spreads[b], strict=True)]
        if feed.support(delta) < 5:
            hidden.update((a, b))
    if len(eligible) == 3:
        triple = zip(spreads["BH"], spreads["BM"], spreads["HM"], strict=True)
        if feed.support([x - y + z for x, y, z in triple]) < 5:
            hidden.update(eligible)
    return hidden


def mixture(rows):
    """Один фиксированный вес для всей истории, прогноз проверяется отдельно"""
    feed.require(
        len(rows) == len({row["day"] for row in rows}) == 270
        and sum(row["ready"] for row in rows) == 205,
        "Календарь",
    )
    # Разности концов доступны и через сводки других ролей
    spreads = {k: [r["pairs"][k]["d"] for r in rows] for k in feed.PAIRS}
    hidden = _hidden_pairs(spreads)
    logs = list(spreads.values())
    squares = []
    result = {}
    for key in feed.PAIRS:
        plans = [row["pairs"][key] for row in rows]
        active = [row["pairs"][key] for row in rows if row["ready"]]
        answer = _interior(p["g"] for p in plans)
        half = _half(plans)
        if key in hidden:
            answer = "UNKNOWN"
            mid = dict.fromkeys(half)
        else:
            mid = _publish(half, 10_000, logs)
        result[key] = {
            **feed.counts(rows, key),
            "interior": answer,
            **mid,
            **_publish(_errors(active), 100_000_000, squares),
        }
    return result
