from decimal import Decimal, ROUND_HALF_EVEN, localcontext
from fractions import Fraction

from r192 import feed


PAIRS = (("B", "H"), ("K", "B"), ("K", "H"))
METRICS = ("drawdown", "turnover")
DRAW_LIMIT = Fraction(1, 20)
TURN_LIMIT = Fraction(1, 4)


def _read_cells(cells):
    if not isinstance(cells, (list, tuple)) or len(cells) != len(feed.KEYS):
        raise ValueError("STOP")
    columns = {book: {metric: [] for metric in METRICS} for book in feed.BOOKS}
    for cell, key in zip(cells, feed.KEYS):
        if (
            not isinstance(cell, dict)
            or type(cell.get("regime")) is not int
            or (cell["regime"], cell.get("access")) != key
        ):
            raise ValueError("STOP")
        for book in feed.BOOKS:
            row = cell.get(book)
            if not isinstance(row, dict):
                raise ValueError("STOP")
            for metric in METRICS:
                if metric not in row:
                    raise ValueError("STOP")
                value = row[metric]
                if value is not None and (
                    not isinstance(value, Decimal) or not value.is_finite() or value < 0
                ):
                    raise ValueError("STOP")
                columns[book][metric].append(None if value is None else Fraction(value))
    return columns


def _check_laws(vertices, benchmarks):
    if (
        not isinstance(vertices, (list, tuple))
        or not vertices
        or not isinstance(benchmarks, dict)
        or set(benchmarks) != {"series", "separated"}
    ):
        raise ValueError("STOP")
    for law in (*vertices, *benchmarks.values()):
        if (
            not isinstance(law, (list, tuple))
            or len(law) != len(feed.KEYS)
            or any(not isinstance(weight, Fraction) or weight < 0 for weight in law)
            or sum(law) != 1
        ):
            raise ValueError("STOP")


def _mean(values, law):
    if None not in values:
        return feed.mean(values, law)
    if any(value is None and weight for value, weight in zip(values, law)):
        return None
    return sum(value * weight for value, weight in zip(values, law) if weight)


def _bounds(values, vertices, benchmarks):
    by_vertex = [_mean(values, law) for law in vertices]
    reference = {name: _mean(values, law) for name, law in benchmarks.items()}
    if None in by_vertex:
        return dict(low=None, high=None, low_id=None, high_id=None, **reference)
    low_id = min(range(len(by_vertex)), key=by_vertex.__getitem__)
    high_id = max(range(len(by_vertex)), key=by_vertex.__getitem__)
    return dict(low=by_vertex[low_id], high=by_vertex[high_id],
                low_id=low_id, high_id=high_id, **reference)


def _cell_at(index):
    regime, access = feed.KEYS[index]
    return {"regime": regime, "access": access}


def _cell_extremes(values):
    if None in values:
        return {"low": None, "high": None}
    keys = range(len(values))
    low = min(keys, key=values.__getitem__)
    high = max(keys, key=values.__getitem__)
    return {
        "low": {**_cell_at(low), "value": values[low]},
        "high": {**_cell_at(high), "value": values[high]},
    }


def _events(drawdown, turnover):
    draw = [None if d is None else d > DRAW_LIMIT for d in drawdown]
    turn = [None if t is None else t > TURN_LIMIT for t in turnover]
    flags = list(zip(draw, turn))
    return {
        "bad_drawdown": draw,
        "bad_turnover": turn,
        "bad_both": [False if False in pair else None if None in pair else True for pair in flags],
        "bad_either": [True if True in pair else None if None in pair else False for pair in flags],
    }


def account(cells, vertices, benchmarks):
    """Сравнивает парные разности и события на одном законе исходов"""
    columns = _read_cells(cells)
    _check_laws(vertices, benchmarks)
    result = {"status": "PASS"}
    for left, right in PAIRS:
        deltas = {
            metric: [
                None if a is None or b is None else a - b
                for a, b in zip(columns[left][metric], columns[right][metric])
            ]
            for metric in METRICS
        }
        events = _events(deltas["drawdown"], deltas["turnover"])
        bounds = {
            metric: _bounds(values, vertices, benchmarks)
            for metric, values in (deltas | events).items()
        }
        if any(None in row.values() for row in bounds.values()):
            result["status"] = "UNKNOWN"
        result[f"{left}-{right}"] = {
            **bounds,
            "cell_extremes": {metric: _cell_extremes(values) for metric, values in deltas.items()},
            "joint_cells": [
                _cell_at(index) for index, known_bad in enumerate(events["bad_both"]) if known_bad
            ],
        }
    return result


def _json_values(value):
    if isinstance(value, Fraction):
        with localcontext() as ctx:
            ctx.prec = 60
            ctx.rounding = ROUND_HALF_EVEN
            return format(Decimal(value.numerator) / Decimal(value.denominator), ".18f")
    if isinstance(value, dict):
        return {key: _json_values(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_values(item) for item in value]
    return value


def study():
    cells = feed.cells()
    vertices = feed.vertices()
    result = account(cells, vertices, feed.benchmarks())
    return _json_values({**result, "cells": len(cells), "vertices": len(vertices)})
