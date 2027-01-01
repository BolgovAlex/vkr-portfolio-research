"""Левый VaR95 и условные границы роста на заданных вершинах R192."""

from decimal import Decimal as D, localcontext
from fractions import Fraction as F

from r192 import feed


CAPITAL_FLOOR = F(feed.START) * F(3, 4)
BAD_MASS_LIMIT = F(1, 20)
GROWTH_TIE_BP = F(1, 10**30)
PAIRS = (("B", "H"), ("K", "B"), ("K", "H"), ("K", "C"))


def _number(value):
    return format(D(value.numerator) / D(value.denominator), ".24f")


def _navs(cells):
    if not isinstance(cells, (list, tuple)) or len(cells) != len(feed.KEYS):
        raise ValueError("STOP cells")
    result = {book: [] for book in feed.BOOKS}
    for key, cell in zip(feed.KEYS, cells):
        if not isinstance(cell, dict) or (cell.get("regime"), cell.get("access")) != key:
            raise ValueError("STOP cell order")
        for book in feed.BOOKS:
            row = cell.get(book)
            if not isinstance(row, dict) or "nav" not in row:
                raise ValueError("STOP book")
            nav = row["nav"]
            if nav is not None and (not isinstance(nav, D) or not nav.is_finite() or nav <= 0):
                raise ValueError("STOP NAV")
            result[book].append(F(nav) if nav is not None else None)
    return {book: values if None not in values else None for book, values in result.items()}


def _validate_weights(vertices, benchmarks):
    if not isinstance(vertices, (list, tuple)) or not vertices:
        raise ValueError("STOP weights")
    if not isinstance(benchmarks, dict) or set(benchmarks) != {"series", "separated"}:
        raise ValueError("STOP weights")
    for weights in (*vertices, *benchmarks.values()):
        if (
            not isinstance(weights, (list, tuple)) or len(weights) != len(feed.KEYS)
            or any(not isinstance(weight, F) or weight < 0 for weight in weights)
            or sum(weights) != 1
        ):
            raise ValueError("STOP weights")


def _mass_bounds(values, indicators, benchmarks):
    if values is None:
        return {
            "status": "UNKNOWN", "admission": "UNKNOWN", "low": None, "high": None,
            "low_id": None, "high_id": None, "series": None, "separated": None,
        }
    low_id = min(range(len(values)), key=values.__getitem__)
    high_id = max(range(len(values)), key=values.__getitem__)
    low, high = values[low_id], values[high_id]
    if high <= BAD_MASS_LIMIT:
        label = "ALWAYS"
    elif low > BAD_MASS_LIMIT:
        label = "NEVER"
    else:
        label = "SOMETIMES"
    return {
        "status": "PASS",
        "admission": label,
        "low": _number(low),
        "high": _number(high),
        "low_id": low_id,
        "high_id": high_id,
        **{name: _number(feed.mean(indicators, weights)) for name, weights in benchmarks.items()},
    }


def _cut(masses):
    admitted = [i for i, mass in enumerate(masses) if mass <= BAD_MASS_LIMIT]
    below = [i for i in admitted if masses[i] < BAD_MASS_LIMIT]
    above = [i for i, mass in enumerate(masses) if mass > BAD_MASS_LIMIT]
    crossings = []
    for i in below:
        for j in above:
            w = (masses[j] - BAD_MASS_LIMIT) / (masses[j] - masses[i])
            crossings.append(tuple(sorted(((i, w), (j, 1 - w)))))
    # Сначала исходные вершины, затем пересечения по возрастанию номеров их концов
    crossings.sort(key=lambda pair: (pair[0][0], pair[1][0]))
    return [((i, F(1)),) for i in admitted] + crossings


def _mix_value(mix, values):
    return sum((weight * values[i] for i, weight in mix), F(0))


def _mix_output(mix):
    return [{"id": i, "weight": str(weight)} for i, weight in mix]


def _growth(left, right, vertices):
    coefficients = []
    for a, b in zip(left, right):
        ratio = a / b
        log_bp = (D(ratio.numerator) / D(ratio.denominator)).ln() * 10_000
        coefficients.append(F(log_bp))
    return [feed.mean(coefficients, w) for w in vertices]


def _conditional(cut, left, right, vertices):
    empty = {"low": None, "high": None, "low_mix": None, "high_mix": None}
    if cut is None:
        return {"status": "UNKNOWN", "feasible": None, **empty}
    if not cut:
        return {"status": "PASS", "feasible": False, **empty}
    if left is None or right is None:
        return {"status": "UNKNOWN", "feasible": True, **empty}

    at_vertices = _growth(left, right, vertices)
    values = [_mix_value(mix, at_vertices) for mix in cut]
    result = {"status": "PASS", "feasible": True}
    for name, endpoint in (("low", min), ("high", max)):
        extreme = endpoint(values)
        i = next(i for i, value in enumerate(values) if abs(value - extreme) <= GROWTH_TIE_BP)
        result[name] = _number(extreme)
        result[f"{name}_mix"] = _mix_output(cut[i])
    return result


def _joint(cut, left_masses, right_masses):
    empty = {"min_second_bad_mass": None, "first_bad_mass_at_minimum": None, "minimum_mix": None}
    if cut == []:
        return {"status": "PASS", "feasible": False, **empty}
    if cut is None or right_masses is None:
        return {"status": "UNKNOWN", "feasible": None, **empty}
    mix = min(cut, key=lambda m: _mix_value(m, right_masses))
    second = _mix_value(mix, right_masses)
    return {
        "status": "PASS",
        "feasible": second <= BAD_MASS_LIMIT,
        "min_second_bad_mass": _number(second),
        "first_bad_mass_at_minimum": _number(_mix_value(mix, left_masses)),
        "minimum_mix": _mix_output(mix),
    }


def admission(cells, vertices, benchmarks):
    """Посчитать допуск и экстремумы без нового расчета исходов."""
    navs = _navs(cells)
    _validate_weights(vertices, benchmarks)
    indicators = {
        book: [nav < CAPITAL_FLOOR for nav in values] if values is not None else None
        for book, values in navs.items()
    }
    masses = {
        book: [feed.mean(bad, vertex) for vertex in vertices] if bad is not None else None
        for book, bad in indicators.items()
    }
    cuts = {book: _cut(values) if values is not None else None for book, values in masses.items()}
    navs["C"] = [F(feed.START)] * len(feed.KEYS)
    masses["C"] = [F(0)] * len(vertices)

    with localcontext() as ctx:
        ctx.prec = 80
        return {
            "status": "PASS" if all(bad is not None for bad in indicators.values()) else "UNKNOWN",
            "log_tie_tolerance_bp": format(D("1e-30"), ".30f"),
            **{
                book: _mass_bounds(masses[book], indicators[book], benchmarks)
                for book in feed.BOOKS
            },
            "conditional": {
                f"{left}-{right}": _conditional(cuts[left], navs[left], navs[right], vertices)
                for left, right in PAIRS
            },
            "joint": {
                f"{left}-{right}": _joint(cuts[left], masses[left], masses[right])
                for left, right in PAIRS
            },
        }


def study():
    vertices = feed.vertices()
    if len(vertices) != 108:
        raise ValueError("STOP vertex count")
    return admission(feed.cells(), vertices, feed.benchmarks())
