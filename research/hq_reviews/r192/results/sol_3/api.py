"""Денежное разложение и общая уценка требований на сохраненных книгах"""

from decimal import Decimal, localcontext
from fractions import Fraction
from operator import add, sub

from r192 import feed

PAIRS = (("B", "H"), ("K", "B"), ("K", "H"))
MONEY = {"net": "nav", "fees": "fee", "claims": "receivable"}
BENCHMARKS = ("series", "separated")
BOUND_KEYS = ("low", "high", "low_id", "high_id", *BENCHMARKS)


def _require(condition, key):
    if not condition:
        raise ValueError(f"STOP {key}")


def _amount(value):
    if value is None:
        return None
    valid = type(value) is int or isinstance(value, Fraction)
    _require(valid or isinstance(value, Decimal) and value.is_finite(), "amount")
    return Fraction(value)


def _combine(operation, left, right):
    return None if left is None or right is None else operation(left, right)


def _compatible(weights):
    return (
        len(weights) == len(feed.KEYS)
        and all((type(w) is int or isinstance(w, Fraction)) and w >= 0 for w in weights)
        and sum(weights) == 1
    )


def _pair_values(books, left, right):
    values = {
        key: tuple(_combine(sub, row[left][field], row[right][field]) for row in books)
        for key, field in MONEY.items()
    }
    values["pre_fee"] = tuple(
        _combine(add, net, fee) for net, fee in zip(values["net"], values["fees"], strict=True)
    )
    values["without_claims"] = tuple(
        _combine(sub, net, claim) for net, claim in zip(values["net"], values["claims"], strict=True)
    )
    return values


def _bounds(values, vertices, benchmarks):
    if None in values:
        return dict.fromkeys(BOUND_KEYS), None
    means = tuple(feed.mean(values, p) for p in vertices)
    lo, hi = min(range(len(means)), key=means.__getitem__), max(range(len(means)), key=means.__getitem__)
    return {
        "low": means[lo], "high": means[hi], "low_id": lo, "high_id": hi,
        **{key: feed.mean(values, benchmarks[key]) for key in BENCHMARKS},
    }, means


def _analyse(cells, vertices, benchmarks):
    try:
        _require(tuple((row["regime"], row["access"]) for row in cells) == feed.KEYS, "cells")
        _require(bool(vertices) and all(_compatible(w) for w in vertices), "vertices")
        _require(set(benchmarks) == set(BENCHMARKS) and all(_compatible(w) for w in benchmarks.values()),
                 "benchmarks")
        books = [
            {book: {field: _amount(row[book][field]) for field in MONEY.values()} for book in feed.BOOKS}
            for row in cells
        ]
    except (AttributeError, KeyError, TypeError):
        raise ValueError("STOP input") from None

    result, means = {}, {}
    for left, right in PAIRS:
        pair = f"{left}-{right}"
        result[pair], means[pair] = {}, {}
        for key, values in _pair_values(books, left, right).items():
            result[pair][key], means[pair][key] = _bounds(values, vertices, benchmarks)
        result[pair]["status"] = "UNKNOWN" if None in means[pair].values() else "PASS"
    result["status"] = "UNKNOWN" if any(row["status"] == "UNKNOWN" for row in result.values()) else "PASS"
    return result, means


def _at_haircut(net, claims, haircut):
    return tuple(n - haircut * c for n, c in zip(net, claims, strict=True))


def _signs(values):
    low, high = min(values), max(values)
    return [
        sign for sign, possible in (
            ("NEGATIVE", low < 0), ("ZERO", low <= 0 <= high), ("POSITIVE", high > 0),
        ) if possible
    ]


def _exact(value):
    return {"numerator": Fraction(value.numerator), "denominator": Fraction(value.denominator)}


def _intervals(net, claims):
    cuts = {Fraction(0), Fraction(1)}
    for n, c in zip(net, claims, strict=True):
        if c and 0 < (root := n / c) < 1:
            cuts.add(root)
    cuts = sorted(cuts)
    parts = [(p, p, True) for p in cuts] + [(a, b, False) for a, b in zip(cuts, cuts[1:])]

    intervals = []
    for low, high, closed in sorted(parts):
        signs = _signs(_at_haircut(net, claims, (low + high) / 2))
        if intervals and intervals[-1]["signs"] == signs:
            intervals[-1].update(high=high, high_inclusive=closed)
        else:
            intervals.append(dict(low=low, high=high, low_inclusive=closed, high_inclusive=closed, signs=signs))
    for row in intervals:
        row["low_exact"], row["high_exact"] = _exact(row["low"]), _exact(row["high"])
    return intervals


def _tie_witness(net, claims, intervals):
    interval = next((row for row in intervals if "ZERO" in row["signs"]), None)
    if interval is None:
        return None
    low, high = interval["low"], interval["high"]
    haircut = low if interval["low_inclusive"] else (low + high) / 2
    values = _at_haircut(net, claims, haircut)
    if 0 in values:
        mix = [(values.index(0), Fraction(1))]
    else:
        lo, hi = values.index(min(values)), values.index(max(values))
        weight = values[hi] / (values[hi] - values[lo])
        mix = [(lo, weight), (hi, 1 - weight)]
    return {
        "haircut": haircut,
        "haircut_exact": _exact(haircut),
        "mix": [{"id": i, "weight": weight, "weight_exact": _exact(weight)} for i, weight in mix],
    }


def _haircut(net, claims):
    if net is None or claims is None:
        return {"status": "UNKNOWN", "intervals": None, "range_usd": None, "zero_witness": None}

    intervals = _intervals(net, claims)
    endpoints = [
        (value, i, haircut)
        for haircut in (Fraction(0), Fraction(1))
        for i, value in enumerate(_at_haircut(net, claims, haircut))
    ]
    low = min(endpoints)
    high = min(endpoints, key=lambda row: (-row[0], row[1], row[2]))
    return {
        "status": "PASS",
        "intervals": intervals,
        "range_usd": {
            "low": low[0], "low_id": low[1], "low_haircut": low[2],
            "high": high[0], "high_id": high[1], "high_haircut": high[2],
        },
        "zero_witness": _tie_witness(net, claims, intervals),
    }


def _witness(vertex, means):
    if vertex is None:
        return None
    pairs = {}
    for pair, fields in means.items():
        row = {key: values[vertex] if values is not None else None for key, values in fields.items()}
        row["other_pre_fee"] = _combine(sub, row["pre_fee"], row["claims"])
        pairs[pair] = row
    return {"id": vertex, "pairs": pairs}


def _serialize(value):
    if isinstance(value, Fraction):
        decimal = Decimal(value.numerator) / Decimal(value.denominator)
        return format(decimal, f".{max(12, -decimal.as_tuple().exponent)}f")
    if isinstance(value, dict):
        return {key: _serialize(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_serialize(item) for item in value]
    return value


def _public(result):
    with localcontext() as ctx:
        ctx.prec = 64
        return _serialize(result)


def money(cells, vertices, benchmarks):
    """Вернуть точные денежные границы на общих вероятностях"""
    result, _ = _analyse(cells, vertices, benchmarks)
    return _public(result)


def study():
    """Разложить результаты на общих вершинах и по всей доле уценки"""
    cells, vertices, benchmarks = feed.cells(), feed.vertices(), feed.benchmarks()
    _require(len(vertices) == 108 and len(set(vertices)) == 108, "vertices")
    result, means = _analyse(cells, vertices, benchmarks)
    result["witnesses"] = {
        pair: {
            edge: _witness(result[pair]["net"][f"{edge}_id"], means)
            for edge in ("low", "high")
        }
        for pair in means
    }
    result["haircut"] = {pair: _haircut(v["net"], v["claims"]) for pair, v in means.items()}
    return _public(result)
