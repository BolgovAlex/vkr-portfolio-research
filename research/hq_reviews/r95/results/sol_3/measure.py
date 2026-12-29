"""Логарифмические разности, переносы границ и точные блоки длины шесть"""

from decimal import Decimal, localcontext
from itertools import product

from months import (F, MODES, Fact, divide, failure, missing, multiply, pair_transitions, pair_value, require, same_date)


ONE = Fact(F(1))
THRESHOLD = F(201, 200)


def log_bp(value, divisor=1):
    """10 000 ln(q)/divisor, точное q используется отдельно для сравнений"""
    if value is None:
        return None
    with localcontext() as ctx:
        n, d = value.numerator, value.denominator
        ctx.prec = max(80, len(str(n)) + 60, len(str(d)) + 60)
        return (Decimal(n) / Decimal(d)).ln() * Decimal(10_000) / divisor


def direction(q):
    return None if q is None else "+" if q > 1 else "-" if q < 1 else "0"


def threshold(q):
    if q is None:
        return None
    if q >= THRESHOLD:
        return "AT_POSITIVE_THRESHOLD" if q == THRESHOLD else "ABOVE_POSITIVE_THRESHOLD"
    if q <= 1 / THRESHOLD:
        return "AT_NEGATIVE_THRESHOLD" if q == 1 / THRESHOLD else "BELOW_NEGATIVE_THRESHOLD"
    return "BETWEEN_THRESHOLDS"


def status(facts):
    error = failure(facts)
    return {"status": error.status, "reason": error.reason} if error else {"status": "OK", "reason": ""}


def _log_fields(field, quantity, divisor=1):
    return {f"{field}_q": quantity.value, f"{field}_bp": log_bp(quantity.value, divisor)}


def _net_at_edges(start, end):
    return divide(end, start)


def _assert_same(observed, derived, key):
    if observed.status == derived.status == "OK":
        require(observed.value == derived.value, key, "LOG_FACTORS_DO_NOT_TELESCOPE")


def _double_exclusion(factors):
    return divide(factors["neither"], multiply((factors["no_rights"], factors["no_sales"])))


def pair_boundaries(bounds, year, left, right):
    pair = f"{left}-{right}"
    records = []
    for t in range(13):
        a, b = (bounds[year, book, t] for book in (left, right))
        key = f"{year}/{pair}/boundary_{t}"
        stamp = same_date(a, b, key)
        ratios = {mode: pair_value(a, b, mode, key) for mode in MODES}
        factors = {mode: divide(ratios[mode], ratios["full"]) for mode in MODES[1:]}
        records.append((stamp, ratios, factors, _double_exclusion(factors)))
    return records


def _annual_ratios(year, pair, points, monthly):
    result = {}
    for mode in MODES:
        q = multiply(monthly[mode])
        telescope = _net_at_edges(points[0][1][mode], points[-1][1][mode])
        _assert_same(q, telescope, f"{year}/{pair}/{mode}")
        result[mode] = q
    return result


def month_comparison(bounds, transitions, year, left, right):
    pair = f"{left}-{right}"
    key = {"year": year, "pair": pair}
    points = pair_boundaries(bounds, year, left, right)
    monthly = {mode: [] for mode in MODES}
    changes, details, flips, boundary_rows = [], [], [], []
    for t, (stamp, _, factors, interaction) in enumerate(points):
        for mode, factor in (*factors.items(), ("interaction", interaction)):
            boundary_rows.append({
                **key, "boundary": t, "date": stamp.value, "mode": mode, **status((factor,)),
                **_log_fields("correction", factor),
            })
    for month in range(1, 13):
        a, b = points[month - 1], points[month]
        address = f"{year}/{pair}/{month}"
        count = pair_transitions(transitions[year, left, month], transitions[year, right, month], address)
        dates = {"month": month, "start": a[0].value, "end": b[0].value, "transitions": count.value}
        values = {mode: failure((count,)) or _net_at_edges(a[1][mode], b[1][mode]) for mode in MODES}
        for mode in MODES:
            q = values[mode]
            monthly[mode].append(q)
            details.append({**key, **dates, "mode": mode, **status((q,)),
                            **_log_fields("diff", q), "sign": direction(q.value)})
        shifts = {m: divide(values[m], values["full"]) for m in MODES[1:]}
        shifts["interaction"] = _double_exclusion(shifts)
        for mode, shift in shifts.items():
            first, final = (a[3], b[3]) if mode == "interaction" else (a[2][mode], b[2][mode])
            _assert_same(shift, _net_at_edges(first, final), f"{address}/{mode}")
            changes.append({
                **key, **dates, "mode": mode, **status((shift,)),
                **_log_fields("start_effect", divide(ONE, first)),
                **_log_fields("end_effect", final), **_log_fields("shift", shift),
            })
            if mode != "interaction" and shift.status == "OK":
                old, new = (direction(values[m].value) for m in ("full", mode))
                if old != new:
                    flips.append({
                        **key, **dates, "mode": mode, "full_sign": old, "alternative_sign": new,
                        **_log_fields("full", values["full"]), **_log_fields("alternative", values[mode]),
                        **_log_fields("shift", shift),
                    })
    totals = _annual_ratios(year, pair, points, monthly)
    columns = ("mean_bp", "no_rights_bp", "no_sales_bp", "neither_bp")
    annual = {
        **key, **status(totals.values()),
        **{column: log_bp(totals[mode].value, 12) for column, mode in zip(columns, MODES, strict=True)},
        **{f"{mode}_annual_ratio_q": totals[mode].value for mode in MODES},
        **{f"{mode}_threshold": threshold(totals[mode].value) for mode in MODES},
        **{f"{mode}_known_months": sum(r.status == "OK" for r in monthly[mode]) for mode in MODES},
    }
    return {"key": key, "points": points, "monthly": monthly, "annual": annual, "totals": totals,
            "changes": changes, "details": details, "flips": flips, "boundary_rows": boundary_rows}


def _block_factors(result, start, end, mode):
    points = result["points"]
    wrapped = end > 12
    first = points[start][2][mode]
    last = points[end - 12 if wrapped else end][2][mode]
    start_term = divide(ONE, first)
    year_join = divide(points[12][2][mode], points[0][2][mode]) if wrapped else ONE
    return start_term, last, year_join


def blocks(result):
    key, points, monthly = (result[k] for k in ("key", "points", "monthly"))
    products = {mode: [] for mode in MODES}
    shifts = {mode: [] for mode in MODES[1:]}
    sums, edges = [], []
    for start in range(12):
        end = start + 6
        t = end - 12 if end > 12 else end
        month_indices = [(start + i) % 12 for i in range(6)]
        bounds = {"start_index": start, "first_month": start + 1, "last_month": t,
                  "wraps": end > 12, "start": points[start][0].value, "end": points[t][0].value}
        values = {m: multiply(monthly[m][i] for i in month_indices) for m in MODES}
        for mode, fact in values.items():
            products[mode].append(fact)
            sums.append({**key, **bounds, "mode": mode, **status((fact,)), **_log_fields("block_sum", fact),
                         "block_mean_bp": log_bp(fact.value, 6)})
        for mode in MODES[1:]:
            adjust = divide(values[mode], values["full"])
            shifts[mode].append(adjust)
            begin, finish, join = _block_factors(result, start, end, mode)
            _assert_same(adjust, multiply((begin, finish, join)), f"{key}/{start}/{mode}")
            edges.append({
                **key, **bounds, "mode": mode, **status((adjust,)),
                "wrap_exit_date": points[12][0].value if end > 12 else None,
                "wrap_entry_date": points[0][0].value if end > 12 else None,
                **_log_fields("start_effect", begin), **_log_fields("end_effect", finish),
                **_log_fields("wrap_effect", join), **_log_fields("block_shift_sum", adjust),
                "block_shift_mean_bp": log_bp(adjust.value, 6),
            })
    return sums, edges, products, shifts


def _extrema(values):
    error = failure(values)
    if error is not None:
        return error, error, (), ()
    lo = min(values, key=lambda x: x.value)
    hi = max(values, key=lambda x: x.value)
    return lo, hi, tuple(i for i, a in enumerate(values) if a.value == lo.value), tuple(
        i for i, a in enumerate(values) if a.value == hi.value
    )


def block_spreads(key, products):
    result = []
    for mode in MODES:
        vals = products[mode]
        low, high, i, j = _extrema(vals)
        width = divide(high, low)
        result.append({
            **key, "mode": mode, **status((low, high)), "known_blocks": sum(r.status == "OK" for r in vals),
            "low_start_indices": "|".join(map(str, i)), "high_start_indices": "|".join(map(str, j)),
            **_log_fields("low_sum", low), **_log_fields("high_sum", high), **_log_fields("span_sum", width),
            "span_mean_bp": log_bp(width.value, 6),
        })
    return result


def same_start_bounds(key, shifts, annual):
    """Точное конечное сравнение поправок по одним и тем же индексам"""
    result = []
    cells = tuple(product(range(12), repeat=2))
    choices = (
        ("ALL", cells), ("REPEATED", tuple((i, j) for i, j in cells if i == j)),
        ("DISTINCT", tuple((i, j) for i, j in cells if i != j)),
        ("OPPOSITE", tuple((i, j) for i, j in cells if j == (i + 6) % 12)),
    )
    for mode, shift in shifts.items():
        calendar_shift = divide(annual[mode], annual["full"])
        for label, starts in choices:
            outcomes = [multiply((shift[i], shift[j])) for i, j in starts]
            if label == "OPPOSITE":
                for q in outcomes:
                    _assert_same(q, calendar_shift, f"{key}/{mode}/opposite")
            lo, hi, at_min, at_max = _extrema(outcomes)
            i = starts[at_min[0]] if at_min else (None, None)
            j = starts[at_max[0]] if at_max else (None, None)
            result.append({
                **key, "mode": mode, "starts": label, **status((lo, hi)),
                "combinations": len(starts), "known_combinations": sum(q.status == "OK" for q in outcomes),
                **_log_fields("low_delta_mean", lo, 12), **_log_fields("high_delta_mean", hi, 12),
                "low_start_1": i[0], "low_start_2": i[1], "low_attainments": len(at_min) if at_min else None,
                "high_start_1": j[0], "high_start_2": j[1], "high_attainments": len(at_max) if at_max else None,
            })
    return result


def equal_year_means(pair, annuals):
    result = []
    for mode in MODES:
        facts = tuple(y[mode] for y in annuals)
        total = multiply(facts)
        lo, hi, _, _ = _extrema(facts)
        result.append({
            "pair": pair, "mode": mode, **status(facts), "known_years": sum(q.status == "OK" for q in facts),
            **_log_fields("equal_year_mean", total, 36),
            **_log_fields("lowest_year_mean", lo, 12), **_log_fields("highest_year_mean", hi, 12),
        })
    return result
