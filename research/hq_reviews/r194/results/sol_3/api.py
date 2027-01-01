"""Сравнение знаменателей роста и прямых списаний на сохраненных книгах"""

from datetime import date
from decimal import Decimal, localcontext
from fractions import Fraction

from r194 import feed

THRESHOLD = Fraction(201, 200)
CATEGORIES = ("above", "below", "inside", "boundary", "undefined")


def _require(condition, key):
    if not condition:
        raise ValueError(f"STOP {key}")


def _validate(left, right):
    if left is None or right is None or min(len(left), len(right)) < 24:
        return "missing_marks"
    _require(len(left) == len(right) == 24, "marks")
    if any(x is None or None in (x.date, x.months, x.ready, x.nav) for p in (left, right) for x in p):
        return "missing_marks"
    grid = tuple((x.date, x.months, x.ready) for x in left)
    _require(grid == tuple((x.date, x.months, x.ready) for x in right), "common calendar")

    previous_date, previous_months, previous_ready = None, 0, 0
    for i, (day, months, ready) in enumerate(grid):
        try:
            parsed = date.fromisoformat(day)
        except (ValueError, TypeError):
            raise ValueError("STOP date") from None
        _require(parsed.isoformat() == day and (previous_date is None or previous_date < parsed), "date")
        _require(
            type(months) is int and months == min(12 * i, 270)
            and (parsed.year - 1996) * 12 + parsed.month - 12 == months,
            "months",
        )
        _require(type(ready) is int and 0 <= ready - previous_ready <= months - previous_months, "ready")
        previous_date, previous_months, previous_ready = parsed, months, ready

    for path in (left, right):
        previous_fee = Fraction(0)
        for mark in path:
            _require(isinstance(mark.nav, Fraction) and mark.nav > 0, "NAV")
            if mark.fees is not None:
                _require(isinstance(mark.fees, Fraction) and mark.fees >= previous_fee, "fees")
                previous_fee = mark.fees
    return None


def _category(power, months):
    if months == 0:
        return "undefined"
    high = THRESHOLD ** months
    low = 1 / high
    if power > high:
        return "above"
    if power < low:
        return "below"
    return "boundary" if power in (low, high) else "inside"


def _window(left, right, i, j):
    months, ready = left[j].months - left[i].months, left[j].ready - left[i].ready
    g_left, g_right = feed.growth(left, i, j), feed.growth(right, i, j)
    ratio = g_left / g_right
    power = ratio ** 12
    left_fee = left[j].fees - left[i].fees if None not in (left[i].fees, left[j].fees) else None
    right_fee = right[j].fees - right[i].fees if None not in (right[i].fees, right[j].fees) else None
    adjusted = effect = None
    if left_fee is not None and right_fee is not None:
        x, y = left_fee / left[i].nav, right_fee / right[i].nav
        adjusted = (g_left + x) / (g_right + y)
        effect = x - y

    return {
        "i": i, "j": j, "start": left[i].date, "end": left[j].date, "months": months, "ready_months": ready,
        "calendar": _category(power, months), "ready": _category(power, ready),
        "ratio": ratio, "before_direct_ratio": adjusted, "fee_effect_growth_diff": effect,
        "left_fee_usd": left_fee, "right_fee_usd": right_fee,
    }


def _decimal(value):
    return Decimal(value.numerator) / Decimal(value.denominator)


def _annual_bp(ratio, months):
    return _decimal(ratio).ln() * 120_000 / months


def _profile(rows, key):
    return {"n": len(rows), **{name: sum(row[key] == name for row in rows) for name in CATEGORIES}}


def _dates(row):
    return {key: row[key] for key in ("i", "j", "start", "end", "months", "ready_months")}


def _fee_summary(rows):
    known = [row for row in rows if row["before_direct_ratio"] is not None]
    flips = [
        {
            **_dates(row),
            "net_bp": _annual_bp(row["ratio"], row["months"]),
            "before_direct_bp": _annual_bp(row["before_direct_ratio"], row["months"]),
            "left_fee_usd": row["left_fee_usd"],
            "right_fee_usd": row["right_fee_usd"],
        }
        for row in known if (row["ratio"] - 1) * (row["before_direct_ratio"] - 1) < 0
    ]
    complete = len(known) == len(rows)
    effect_range = None
    if known:
        lo = min(known, key=lambda row: row["fee_effect_growth_diff"])
        hi = max(known, key=lambda row: row["fee_effect_growth_diff"])
        effect_range = {
            "low": {**_dates(lo), "value": lo["fee_effect_growth_diff"]},
            "high": {**_dates(hi), "value": hi["fee_effect_growth_diff"]},
        }
    return {
        "status": "PASS" if complete else "UNKNOWN",
        "known": len(known),
        "strict_flips": len(flips) if complete else None,
        "flips": flips,
        "to_tie": sum(r["ratio"] != 1 and r["before_direct_ratio"] == 1 for r in known) if complete else None,
        "from_tie": sum(r["ratio"] == 1 and r["before_direct_ratio"] != 1 for r in known) if complete else None,
        "observed_effect_range_growth_diff": effect_range,
    }


def _scope(rows):
    transitions = {}
    for row in rows:
        c, a = row["calendar"], row["ready"]
        if a == "undefined" or a == c:
            continue
        key = f"{c}_to_{a}"
        if key not in transitions:
            transitions[key] = {"n": 0, "example": {
                **_dates(row), "ratio": row["ratio"],
                "calendar_bp": _annual_bp(row["ratio"], row["months"]),
                "ready_bp": _annual_bp(row["ratio"], row["ready_months"]),
            }}
        transitions[key]["n"] += 1

    pause = [r for r in rows if r["ready_months"] == 0]
    full = sum(r["ready_months"] == r["months"] for r in rows)
    return {
        "calendar": _profile(rows, "calendar"),
        "ready": _profile(rows, "ready"),
        "changed": sum(row["n"] for row in transitions.values()),
        "changed_categories": transitions,
        "admission": {"pause": len(pause), "mixed": len(rows) - len(pause) - full, "full": full},
        "pause_unequal_growth": sum(row["ratio"] != 1 for row in pause),
        "fees": _fee_summary(rows),
    }


def _full(left, right, window):
    gap = left[23].nav - right[23].nav
    f_left, f_right = window["left_fee_usd"], window["right_fee_usd"]
    fee_gap = f_left - f_right if f_left is not None and f_right is not None else None
    return {
        **_dates(window),
        "gap_usd": gap,
        "left_fee_usd": f_left,
        "right_fee_usd": f_right,
        "fee_gap_usd": fee_gap,
        "before_direct_usd": gap + fee_gap if fee_gap is not None else None,
        "calendar_bp": _annual_bp(window["ratio"], window["months"]),
        "ready_bp": _annual_bp(window["ratio"], window["ready_months"]) if window["ready_months"] else None,
    }


def _serialize(value):
    if isinstance(value, Fraction):
        value = _decimal(value)
    if isinstance(value, Decimal):
        return format(value.copy_abs() if value == 0 else value, f".{max(12, -value.as_tuple().exponent)}f")
    if isinstance(value, dict):
        return {key: _serialize(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_serialize(item) for item in value]
    return value


def carry(left, right):
    """Вернуть сравнение знаменателей и отдельный контроль прямых комиссий"""
    try:
        missing = _validate(left, right)
        if missing is not None:
            return {
                "status": "UNKNOWN", "reason": missing,
                "calendar": dict.fromkeys(("n", *CATEGORIES)),
                "ready": dict.fromkeys(("n", *CATEGORIES)),
                "changed": None, "fees": {"status": "UNKNOWN", "strict_flips": None},
                "full": dict.fromkeys(("gap_usd", "fee_gap_usd", "before_direct_usd")),
                "suffix": None,
            }
    except (AttributeError, TypeError):
        raise ValueError("STOP path") from None

    with localcontext() as ctx:
        ctx.prec = 64
        windows = [_window(left, right, i, j) for i, j in feed.windows()]
        main = _scope([w for w in windows if w["j"] < 23])
        extra = [w for w in windows if w["j"] == 23]
        suffix = _scope(extra)
        full = _full(left, right, next(w for w in extra if w["i"] == 0))
        complete = main["fees"]["status"] == suffix["fees"]["status"] == "PASS"
        result = {"status": "PASS" if complete else "UNKNOWN", **main, "suffix": suffix, "full": full}
        if not complete:
            result["reason"] = "missing_fees"
        return _serialize(result)


def study():
    """Применить сравнение к шести исходным парам R133"""
    books = feed.books()
    _require(set(books) == set(feed.BOOKS), "books")
    results = {}
    for pair in feed.PAIRS:
        a, b = pair.split("-")
        results[pair] = carry(books[a], books[b])
    return results
