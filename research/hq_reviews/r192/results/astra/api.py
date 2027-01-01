"""Парный годовой логарифмический рост на общем законе рынка и доступа"""

from decimal import Decimal as D, localcontext
from fractions import Fraction as F

from r192 import feed


PAIRS = ("B-H", "K-B", "K-H", "H-C", "B-C", "K-C")
TOL = F(1, 10**30)


def _fmt(value):
    return format(D(value.numerator) / D(value.denominator), ".40f")


def _check_law(z):
    if not isinstance(z, tuple) or len(z) != len(feed.KEYS) or any(
        not isinstance(p, F) or p < 0 for p in z
    ):
        raise ValueError("STOP weights")
    rows = tuple(sum(z[i:i + 5]) for i in (0, 5, 10))
    cols = [sum(z[j::5]) for j in range(5)]
    if rows != feed.MARKET or cols[0] != F(1, 2) or cols[1] != cols[2] or cols[3] != cols[4]:
        raise ValueError("STOP margins")
    return cols


def _check(cells, vertices, benchmarks):
    if not isinstance(cells, (list, tuple)) or len(cells) != len(feed.KEYS):
        raise ValueError("STOP coverage")
    for row, key in zip(cells, feed.KEYS):
        if not isinstance(row, dict) or (row.get("regime"), row.get("access")) != key:
            raise ValueError("STOP order")
        for book in feed.BOOKS:
            if not isinstance(row.get(book), dict):
                raise ValueError("STOP book")
            nav = row[book].get("nav")
            if not isinstance(nav, D) or not nav.is_finite() or nav <= 0:
                raise ValueError("STOP NAV")
    if not isinstance(vertices, (list, tuple)) or len(vertices) != 108:
        raise ValueError("STOP vertices")
    for z in vertices:
        _check_law(z)
    if len(set(vertices)) != len(vertices):
        raise ValueError("STOP duplicate")
    if not isinstance(benchmarks, dict) or set(benchmarks) != {"series", "separated"}:
        raise ValueError("STOP benchmarks")
    for name, z in benchmarks.items():
        cols = _check_law(z)
        if cols[3 if name == "series" else 1] or any(
            z[5 * i + j] != p * q for i, p in enumerate(feed.MARKET) for j, q in enumerate(cols)
        ):
            raise ValueError("STOP independence")


def _effects(logs, z):
    # z уже содержит совместные вероятности, все разности берутся до округления
    level = {b: feed.mean(logs[b], z) for b in feed.BOOKS}
    level["C"] = F(0)
    return {key: level[key[0]] - level[key[2]] for key in PAIRS}


def _first(values, target):
    return next(i for i, v in enumerate(values) if abs(v - target) <= TOL)


def _sign(lo, hi):
    if lo > 0:
        return "POSITIVE"
    if hi < 0:
        return "NEGATIVE"
    if lo < 0 < hi:
        return "BOTH"
    if lo == hi:
        return "ZERO"
    return "NONNEGATIVE" if lo == 0 else "NONPOSITIVE"


def _separate(bounds):
    # Цена подмены общего закона двумя разными, в б.п. наружу от точной границы
    result = {}
    for side in ("low", "high"):
        forecast, orders, joint = (bounds[key][side] for key in ("B-H", "K-B", "K-H"))
        apart = forecast + orders
        result[side] = {
            "forecast_id": bounds["B-H"][side + "_id"],
            "orders_id": bounds["K-B"][side + "_id"],
            "joint_id": bounds["K-H"][side + "_id"],
            "sum_bp": _fmt(apart),
            "joint_bp": _fmt(joint),
            "error_bp": _fmt(abs(apart - joint)),
        }
    return result


def _diagnostics(logs, vertices, values):
    # При одном семействе зафиксированы все маргинальные вероятности
    families = {}
    for family, absent in (("series", 3), ("separated", 1)):
        ids = [i for i, z in enumerate(vertices) if not sum(z[absent::5])]
        if not ids:
            raise ValueError("STOP family")
        column = [values[i]["K-C"] for i in ids]
        lo, hi = min(column), max(column)
        families[family] = {
            "low": _fmt(lo),
            "high": _fmt(hi),
            "low_id": ids[_first(column, lo)],
            "high_id": ids[_first(column, hi)],
            "sign": _sign(lo, hi),
        }
    counts = {}
    for key in ("B-H", "K-B", "K-H"):
        gaps = [x - y for x, y in zip(logs[key[0]], logs[key[2]])]
        counts[key] = {
            "positive": sum(v > 0 for v in gaps),
            "negative": sum(v < 0 for v in gaps),
            "equal": gaps.count(0),
        }
    return {"cell_counts": counts, "cash_by_family": families}


def growth(cells, vertices, benchmarks):
    """Шесть сравнений, законы на краях и разложение на одном наборе весов"""
    _check(cells, vertices, benchmarks)
    with localcontext() as ctx:
        ctx.prec = 90
        logs = {
            b: tuple(10000 * F((row[b]["nav"] / feed.START).ln()) for row in cells)
            for b in feed.BOOKS
        }
        values = [_effects(logs, z) for z in vertices]
        refs = {name: _effects(logs, z) for name, z in benchmarks.items()}
        bounds, witnesses, signs, zeros = {}, {}, {}, {}
        for key in PAIRS:
            column = [v[key] for v in values]
            lo, hi = min(column), max(column)
            bounds[key] = {"low": lo, "high": hi}
            witnesses[key] = {}
            for side, target in (("low", lo), ("high", hi)):
                i = _first(column, target)
                bounds[key][side + "_id"] = i
                witnesses[key][side] = {
                    "id": i,
                    **{k: _fmt(v) for k, v in values[i].items()},
                }
            signs[key] = _sign(lo, hi)
            if lo < 0 < hi:
                # Для нуля нужны вершины по разные стороны даже при близости значений
                a, b = column.index(lo), column.index(hi)
                weight = -lo / (hi - lo)
                zeros[key] = {
                    "low_id": a,
                    "high_id": b,
                    "low_weight": _fmt(1 - weight),
                    "high_weight": _fmt(weight),
                }

        result = {
            "status": "PASS",
            "witnesses": witnesses,
            "signs": signs,
            "zero_mixtures": zeros,
            "separate": _separate(bounds),
            "tie_tolerance_bp": _fmt(TOL),
            **_diagnostics(logs, vertices, values),
        }
        for key, bound in bounds.items():
            result[key] = {
                "low": _fmt(bound["low"]),
                "high": _fmt(bound["high"]),
                "low_id": bound["low_id"],
                "high_id": bound["high_id"],
                **{name: _fmt(v[key]) for name, v in refs.items()},
            }
        return result


def study():
    return growth(feed.cells(), feed.vertices(), feed.benchmarks())
