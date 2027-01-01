"""Доступность исполнения на общих законах трех книг М04"""

from decimal import Decimal, ROUND_HALF_EVEN, localcontext
from fractions import Fraction
from itertools import combinations_with_replacement

from r192 import feed


FAMILIES = ("series", "separated")
COLUMNS = {"series": (1, 2), "separated": (3, 4)}
METRICS = ("blocked", "outside", "filled", "blocked_rate", "penalty_usd")
WIDTH = len(feed.ACCESS)


def _text(number):
    if number is None:
        return None
    d = Decimal(number.numerator) / Decimal(number.denominator)
    return format(d, "f") if d.as_tuple().exponent <= -12 else f"{d:.12f}"


def _check_law(weights):
    if len(weights) != len(feed.KEYS) or any(
        not isinstance(w, (int, Fraction)) or isinstance(w, bool) or w < 0 for w in weights
    ):
        raise ValueError("STOP")
    rows = tuple(sum(weights[i : i + WIDTH]) for i in range(0, len(weights), WIDTH))
    columns = tuple(sum(weights[j::WIDTH]) for j in range(WIDTH))
    if (
        rows != feed.MARKET
        or columns[0] != Fraction(1, 2)
        or columns[1] != columns[2]
        or columns[3] != columns[4]
    ):
        raise ValueError("STOP")
    return columns


def _vectors(cells, book):
    records = [cell[book] for cell in cells]
    for row in records:
        nav = row["nav"]
        if not isinstance(nav, Decimal) or not nav.is_finite() or nav <= 0:
            raise ValueError("STOP")
        if any(type(row[k]) is not int or row[k] < 0 for k in feed.COUNTS):
            raise ValueError("STOP")
        if any(row[k] > row["submitted"] for k in ("blocked", "outside", "filled")):
            raise ValueError("STOP")
    published = {c["regime"]: Fraction(c[book]["nav"]) for c in cells if c["access"] == "published"}
    return {
        **{k: [r[k] for r in records] for k in feed.COUNTS},
        "penalty_usd": [published[c["regime"]] - Fraction(r["nav"]) for c, r in zip(cells, records, strict=True)],
    }


def _values(vectors, weights):
    v = {name: feed.mean(series, weights) for name, series in vectors.items()}
    v["blocked_rate"] = v["blocked"] / v["submitted"] if v["submitted"] else None
    return v


def _edges(items):
    eligible = [(key, value) for key, value in items if value is not None]
    if not eligible:
        return (None, None), (None, None)
    return min(eligible, key=lambda x: x[1]), max(eligible, key=lambda x: x[1])


def _encode(edges):
    (lo_id, lo), (hi_id, hi) = edges
    return {"low": _text(lo), "high": _text(hi), "low_id": lo_id, "high_id": hi_id}


def _reference_columns(family):
    columns = [Fraction(0)] * WIDTH
    columns[0] = Fraction(1, 2)
    for j in COLUMNS[family]:
        columns[j] = Fraction(1, 4)
    return columns


def _calculate(cells, vertices, benchmarks):
    if (
        tuple((c["regime"], c["access"]) for c in cells) != feed.KEYS
        or not vertices
        or set(benchmarks) != set(FAMILIES)
    ):
        raise ValueError("STOP")

    marginals = [_check_law(z) for z in vertices]
    for family, z in benchmarks.items():
        required = tuple(p * q for p in feed.MARKET for q in _reference_columns(family))
        if tuple(z) != required:
            raise ValueError("STOP")

    data = {}
    result = {"status": "PASS"}
    for book in feed.BOOKS:
        vectors = _vectors(cells, book)
        observed = [_values(vectors, z) for z in vertices]
        reference = {family: _values(vectors, z) for family, z in benchmarks.items()}
        data[book] = vectors, observed, reference
        result[book] = {
            m: _encode(_edges((i, r[m]) for i, r in enumerate(observed)))
            | {f: _text(reference[f][m]) for f in FAMILIES}
            for m in METRICS
        }
        if any(r["blocked_rate"] is None for r in (*observed, *reference.values())):
            result["status"] = "UNKNOWN"
    return result, data, marginals


def access(cells, vertices, benchmarks):
    """Вернуть точные по входу границы и два независимых ориентира"""
    with localcontext() as ctx:
        ctx.prec, ctx.rounding = 60, ROUND_HALF_EVEN
        try:
            return _calculate(cells, vertices, benchmarks)[0]
        except (AttributeError, KeyError, TypeError, ValueError):
            raise ValueError("STOP") from None


def _profile(weights, family):
    cols = (0, *COLUMNS[family])
    return tuple(weights[i + j] for i in range(0, len(weights), WIDTH) for j in cols)


def _matched_rate_sign(observed, pairs):
    matched = [(observed[s], observed[d]) for s, d in pairs]
    if any(not s["submitted"] or not d["submitted"] for s, d in matched):
        return {"sign": "UNKNOWN", "cross_low": None, "cross_high": None}

    def term(a, b):
        return a[0]["blocked"] * b[1]["submitted"] - a[1]["blocked"] * b[0]["submitted"]

    coefficients = [
        (term(a, b) + term(b, a)) / 2 for a, b in combinations_with_replacement(matched, 2)
    ]
    low, high = min(coefficients), max(coefficients)
    vertex_differences = [s["blocked_rate"] - d["blocked_rate"] for s, d in matched]
    if low > 0:
        sign = "POSITIVE"
    elif high < 0:
        sign = "NEGATIVE"
    elif low == high == 0:
        sign = "ZERO"
    elif min(vertex_differences) < 0 < max(vertex_differences):
        sign = "BOTH_SIGNS"
    elif low == 0:
        sign = "NONNEGATIVE"
    elif high == 0:
        sign = "NONPOSITIVE"
    else:
        sign = "UNKNOWN"
    return {"sign": sign, "cross_low": _text(low), "cross_high": _text(high)}


def _compare_families(observed, reference, face_ids, pairs):
    ranges = {name: {} for name in FAMILIES}
    differences = {}
    for m in METRICS:
        own = {f: _edges((i, observed[i][m]) for i in face_ids[f]) for f in FAMILIES}
        for f in FAMILIES:
            ranges[f][m] = _encode(own[f]) | {"independent": _text(reference[f][m])}

        s, d = (reference[f][m] for f in FAMILIES)
        base = s - d if s is not None and d is not None else None
        (sl_id, sl), (sh_id, sh) = own["series"]
        (dl_id, dl), (dh_id, dh) = own["separated"]
        low = sl - dh if sl is not None and dh is not None else None
        high = sh - dl if sh is not None and dl is not None else None
        differences[m] = {
            "independent": _text(base),
            "free_low": _text(low),
            "free_high": _text(high),
            "free_low_ids": [sl_id, dh_id] if low is not None else None,
            "free_high_ids": [sh_id, dl_id] if high is not None else None,
            "free_can_reverse_independent": (
                (low < 0 if base > 0 else high > 0)
                if base and low is not None and high is not None else None
            ),
        }
        if m != "blocked_rate":
            differences[m]["matched"] = _encode(_edges(
                ([s_id, d_id], observed[s_id][m] - observed[d_id][m]) for s_id, d_id in pairs
            ))
    differences["blocked_rate"]["matched_sign"] = _matched_rate_sign(observed, pairs)
    return ranges, differences


def _conditional_masks(vectors):
    result = {}
    for name in feed.ACCESS[1:]:
        weights = tuple(feed.MARKET[i] if label == name else Fraction(0) for i, label in feed.KEYS)
        result[name] = {k: _text(v) for k, v in _values(vectors, weights).items()}
    return result


def _mean_cell_rate(vectors, weights):
    use = [i for i, w in enumerate(weights) if w]
    if any(not vectors["submitted"][i] for i in use):
        return None
    return sum(
        weights[i] * Fraction(vectors["blocked"][i], vectors["submitted"][i]) for i in use
    )


def study():
    """Разложить сравнение семейств на концентрацию и свободу связи с рынком"""
    cells, vertices, benchmarks = feed.cells(), feed.vertices(), feed.benchmarks()
    with localcontext() as ctx:
        ctx.prec, ctx.rounding = 60, ROUND_HALF_EVEN
        result, data, marginals = _calculate(cells, vertices, benchmarks)
        if len(vertices) != 108 or len(set(vertices)) != 108:
            raise ValueError("STOP")
        face_ids = {
            f: [i for i, cols in enumerate(marginals) if cols[COLUMNS[f][0]] == Fraction(1, 4)]
            for f in FAMILIES
        }
        profiles = {f: {_profile(vertices[i], f): i for i in face_ids[f]} for f in FAMILIES}
        if (
            any(len(face_ids[f]) != 18 or len(profiles[f]) != 18 for f in FAMILIES)
            or profiles["series"].keys() != profiles["separated"].keys()
        ):
            raise ValueError("STOP")
        pairs = [(i, profiles["separated"][k]) for k, i in profiles["series"].items()]

        result["family_vertices"] = face_ids
        result["matched_vertices"] = [{"series": s, "separated": d} for s, d in pairs]
        result["families"] = {f: {} for f in FAMILIES}
        result["series_minus_separated"] = {}
        result["mask_controls"] = {}
        result["mean_cell_rate_at_independence"] = {}
        for book, (vectors, observed, reference) in data.items():
            ranges, differences = _compare_families(observed, reference, face_ids, pairs)
            for f in FAMILIES:
                result["families"][f][book] = ranges[f]
            result["series_minus_separated"][book] = differences
            result["mask_controls"][book] = _conditional_masks(vectors)
            result["mean_cell_rate_at_independence"][book] = {
                f: _text(_mean_cell_rate(vectors, benchmarks[f])) for f in FAMILIES
            }
    return result
