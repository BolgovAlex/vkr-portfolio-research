"""Сравнение целей после ограничения и весов после исполнения M03 R2."""

from datetime import date
from decimal import Decimal as D, localcontext
from fractions import Fraction as F

from r193 import feed


GROUPS = ("both_zero", "both_positive", "left_zero", "right_zero")


def _number(value):
    if isinstance(value, F):
        value = D(value.numerator) / D(value.denominator)
    if isinstance(value, D):
        places = max(24, 12 - value.adjusted()) if value else 24
        return format(value, f".{places}f")
    return value


def _pairs(left, right):
    if not isinstance(left, dict) or not isinstance(right, dict):
        raise ValueError("STOP books")
    a, b = left.get("signals"), right.get("signals")
    if a is None or b is None:
        return []
    if not isinstance(a, (list, tuple)) or not isinstance(b, (list, tuple)) or len(a) != len(b):
        raise ValueError("STOP calendar")
    pairs = list(zip(a, b))
    previous = None
    for h, m in pairs:
        if not isinstance(h, dict) or not isinstance(m, dict):
            raise ValueError("STOP signal")
        keys = ("signal", "execution")
        ldates, rdates = (tuple(row.get(k) for k in keys) for row in (h, m))
        if any(x != y for x, y in zip(ldates, rdates) if x is not None and y is not None):
            raise ValueError("STOP calendar")
        if None in (*ldates, *rdates):
            return []
        try:
            days = tuple(date.fromisoformat(x) for x in ldates)
        except (TypeError, ValueError):
            raise ValueError("STOP calendar") from None
        if (
            ldates != tuple(day.isoformat() for day in days) or days[0] >= days[1]
            or (previous is not None and any(x <= y for x, y in zip(days, previous)))
        ):
            raise ValueError("STOP calendar")
        previous = days
    return pairs


def _portfolio(weights):
    if weights is None:
        return None, None
    if not isinstance(weights, dict):
        raise ValueError("STOP weights")
    if any(not isinstance(w, D) or not w.is_finite() or w < 0 for w in weights.values()):
        raise ValueError("STOP weights")
    exact = {key: F(value) for key, value in weights.items()}
    total = sum(exact.values(), F(0))
    if total > 1:
        raise ValueError("STOP weights")
    return exact, total


def _stage(left, right, prefix):
    x, a = _portfolio(left)
    y, b = _portfolio(right)
    scale = composition = tv = None
    if a is not None and b is not None:
        common = sum((min(x[key], y[key]) for key in x.keys() & y.keys()), F(0))
        scale = abs(a - b)
        composition = min(a, b) - common
        tv = scale + composition
    return {
        f"{prefix}_tv": tv,
        f"{prefix}_scale": scale,
        f"{prefix}_composition": composition,
        f"{prefix}_equity_left": a,
        f"{prefix}_equity_right": b,
    }


def _row(left, right):
    targets = _stage(left.get("target"), right.get("target"), "target")
    weights = _stage(left.get("weights"), right.get("weights"), "weight")
    h_total, m_total = targets["target_equity_left"], targets["target_equity_right"]
    group = None
    if h_total is not None and m_total is not None:
        if h_total == 0:
            group = "both_zero" if m_total == 0 else "left_zero"
        else:
            group = "right_zero" if m_total == 0 else "both_positive"

    statuses = tuple(s.get("status") for s in (left, right))
    alphas = tuple(s.get("alpha") for s in (left, right))
    if any(s is not None and (not isinstance(s, str) or not s) for s in statuses):
        raise ValueError("STOP status")
    if any(
        a is not None and (not isinstance(a, D) or not a.is_finite() or not 0 <= a <= 1)
        for a in alphas
    ):
        raise ValueError("STOP alpha")
    same_status = None if None in statuses else statuses[0] == statuses[1]
    same_alpha = None if None in alphas else alphas[0] == alphas[1]
    gates = (same_status, same_alpha)
    same_gate = False if False in gates else None if None in gates else True

    target_tv, weight_tv = targets["target_tv"], weights["weight_tv"]
    return {
        "signal": left["signal"],
        "execution": left["execution"],
        "status_left": statuses[0],
        "status_right": statuses[1],
        "alpha_left": alphas[0],
        "alpha_right": alphas[1],
        "same_status": same_status,
        "same_alpha": same_alpha,
        "same_gate": same_gate,
        "group": group,
        "change_tv": weight_tv - target_tv if target_tv is not None and weight_tv is not None else None,
        **targets,
        **weights,
    }


def _means(rows, keys):
    result = {}
    for key in keys:
        values = [row[key] for row in rows]
        result[f"mean_{key}"] = (
            _number(sum(values) / len(values)) if values and None not in values else None
        )
    return result


def _count(rows, key):
    values = [row[key] for row in rows]
    return sum(values) if values and None not in values else None


def _output_row(row):
    return {key: _number(value) for key, value in row.items()} if row is not None else None


def allocation(left, right):
    """Сравнить два сохраненных пути по целям и итоговым весам."""
    rows = [_row(h, m) for h, m in _pairs(left, right)]
    complete = bool(rows) and all(
        row[key] is not None
        for row in rows for key in ("same_status", "same_alpha", "target_tv", "weight_tv")
    )
    grouped = {group: [row for row in rows if row["group"] == group] for group in GROUPS}
    classified = sum(map(len, grouped.values()))
    all_targets_known = bool(rows) and classified == len(rows)
    changes = [r for r in rows if r["change_tv"] is not None]
    lower = [r for r in changes if r["change_tv"] < 0]
    higher = [r for r in changes if r["change_tv"] > 0]
    means = (
        "target_tv", "target_scale", "target_composition",
        "weight_tv", "weight_scale", "weight_composition",
    )
    with localcontext() as ctx:
        ctx.prec = 70
        return {
            "status": "PASS" if complete else "UNKNOWN",
            "signals": len(rows),
            "classified_targets": classified,
            **{key: _count(rows, key) for key in ("same_gate", "same_status", "same_alpha")},
            "both_zero": len(grouped["both_zero"]) if all_targets_known else None,
            "both_positive": len(grouped["both_positive"]) if all_targets_known else None,
            "equal_positive_targets": (
                sum(r["target_tv"] == 0 for r in grouped["both_positive"]) if all_targets_known else None
            ),
            **_means(rows, means),
            "groups": {
                name: {"signals": len(group), **_means(group, means)}
                for name, group in grouped.items()
            },
            "comparison_after_execution": {
                "comparable": len(changes),
                "closer": len(lower),
                "farther": len(higher),
                "unchanged": len(changes) - len(lower) - len(higher),
                "largest_reduction": _output_row(min(lower, key=lambda r: r["change_tv"], default=None)),
                "largest_increase": _output_row(max(higher, key=lambda r: r["change_tv"], default=None)),
            },
            "rows": [_output_row(row) for row in rows],
        }


def study():
    books = feed.books()
    result = {book: allocation(books["H"], books[book]) for book in feed.CONTROLS}
    if any(pair["signals"] not in (0, 25) for pair in result.values()):
        raise ValueError("STOP signal count")
    return result
