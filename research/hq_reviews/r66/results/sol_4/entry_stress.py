"""Точные пороги смены знака при ухудшении цены входа"""

from collections import defaultdict
from fractions import Fraction


QUANTILE_LEVELS = (Fraction(1, 20), Fraction(1, 2), Fraction(19, 20))
QUANTILE_NAMES = ("q05", "q50", "q95")
U_START = Fraction(1)
U_END = Fraction(100, 101)
BP = 10_000


def serialize(row):
    return {
        key: (value.numerator if value.denominator == 1 else str(value))
        if isinstance(value, Fraction) else value
        for key, value in row.items()
    }


def shock_bp(u):
    return BP * (1 / u - 1)


def paired_delta(row, u):
    y = row["gross_ratio"] * u - 1
    return Fraction(BP, 3) * sum(
        (level - (y < b)) * (y - b) - (level - (y < h)) * (y - h)
        for level, h, b in zip(QUANTILE_LEVELS, row["h"], row["b"])
    )


def affine_knots(weighted):
    """Накопление скачков наклона при уменьшении u от 1 до 100/101"""
    derivative_jumps = defaultdict(Fraction)
    value = Fraction(0)
    slope = Fraction(0)
    for row, weight in weighted:
        ratio = row["gross_ratio"]
        for model, coefficient in (("h", -1), ("b", 1)):
            scale = coefficient * weight * Fraction(BP, 3)
            for level, q in zip(QUANTILE_LEVELS, row[model]):
                # В узле u=1 для наклона берем сторону следующих u, то есть левую
                initial = ratio - 1 - q
                loss_factor = level - (initial <= 0)
                value += scale * loss_factor * initial
                slope += scale * loss_factor * ratio
                if ratio:
                    crossing = (1 + q) / ratio
                    if U_END < crossing < U_START:
                        derivative_jumps[crossing] -= scale * ratio

    knots = [(U_START, value)]
    last = U_START
    for u in sorted(derivative_jumps, reverse=True):
        value += slope * (u - last)
        knots.append((u, value))
        slope += derivative_jumps[u]
        last = u
    knots.append((U_END, value + slope * (U_END - last)))
    return knots


def zero_events(knots):
    """Находит первое равенство и первые соседние области разных знаков"""
    split = [knots[0]]
    for (a, f_a), (b, f_b) in zip(knots, knots[1:]):
        if f_a * f_b < 0:
            split.append((a - f_a * (b - a) / (f_b - f_a), Fraction(0)))
        split.append((b, f_b))

    first_zero = next((u for u, f in split if not f), None)
    last_nonzero = None
    strict_event = None
    for (a, f_a), (b, f_b) in zip(split, split[1:]):
        midpoint, f_middle = (a + b) / 2, (f_a + f_b) / 2
        if not f_middle:
            continue
        if last_nonzero is not None and last_nonzero[1] * f_middle < 0:
            # При плато меняется знак на его дальнем краю, а равенство начинается раньше
            strict_event = a, last_nonzero, (midpoint, f_middle)
            break
        last_nonzero = midpoint, f_middle
    return first_zero, strict_event


def diagnostic_for_profile(scope, signal, n_known, n_calendar, n_dates, weighted):
    label = {"scope": scope, "signal": signal}
    base = {**label, "n_known": n_known, "n_calendar": n_calendar, "n_dates": n_dates}
    columns = (
        "first_zero_shock_bp", "strict_boundary_shock_bp", "strict_left_witness_shock_bp",
        "strict_left_witness_delta_bp", "strict_witness_shock_bp", "strict_witness_delta_bp",
    )
    if not weighted:
        unavailable = dict.fromkeys(("delta_0_bp", "delta_100_bp", "min_delta_bp", "max_delta_bp",
                                     *columns), "UNKNOWN")
        return {
            **base, **unavailable, "status": "UNKNOWN", "interior_knots": 0,
            "zero_status": "UNKNOWN", "strict_status": "UNKNOWN",
        }, [], None

    knots = affine_knots(weighted)
    first_zero, strict_event = zero_events(knots)
    values = [value for _, value in knots]
    result = {
        **base, "status": "CONDITIONAL", "delta_0_bp": values[0], "delta_100_bp": values[-1],
        "min_delta_bp": min(values), "max_delta_bp": max(values), "interior_knots": len(knots) - 2,
        "zero_status": "ZERO" if first_zero is not None else "NO",
        "strict_status": "CROSS" if strict_event is not None else "NO",
        **dict.fromkeys(columns, "NO"),
    }
    if first_zero is not None:
        result["first_zero_shock_bp"] = shock_bp(first_zero)
    illustration = None
    if strict_event is not None:
        boundary, (u_left, f_left), (u_right, f_right) = strict_event
        result.update(
            strict_boundary_shock_bp=shock_bp(boundary),
            strict_left_witness_shock_bp=shock_bp(u_left), strict_left_witness_delta_bp=f_left,
            strict_witness_shock_bp=shock_bp(u_right), strict_witness_delta_bp=f_right,
        )
        illustration = price_illustration(label, weighted, boundary, u_right)
    knot_rows = [
        {**label, "shock_bp": shock_bp(u), "u": u, "delta_bp": value}
        for u, value in knots
    ]
    return result, knot_rows, illustration


def price_illustration(label, weighted, boundary, witness):
    # Берем крупнейший по модулю вклад в сдвиг потерь на данном профиле
    def effect(item):
        row, weight = item
        return weight * (paired_delta(row, witness) - paired_delta(row, U_START))

    record, weight = max(weighted, key=lambda item: abs(effect(item)))
    initial = record["entry_usd"]
    return {
        **label, "witness_signal": record["signal"], "security_id": record["security_id"],
        "weight": weight, "entry_usd": initial,
        "entry_at_boundary_usd": initial / boundary,
        "entry_at_witness_usd": initial / witness,
        "boundary_shock_bp": shock_bp(boundary), "witness_shock_bp": shock_bp(witness),
        "paired_delta_0_bp": paired_delta(record, U_START),
        "paired_delta_witness_bp": paired_delta(record, witness),
        "weighted_change_bp": effect((record, weight)),
    }


def crossing_rows(records):
    rows = []
    for row in records:
        ratio = row["gross_ratio"]
        if not ratio:
            continue
        for model in ("h", "b"):
            for name, q in zip(QUANTILE_NAMES, row[model]):
                u = (1 + q) / ratio
                if U_END <= u <= U_START:
                    rows.append({
                        "signal": row["signal"], "security_id": row["security_id"], "model": model.upper(),
                        "quantile": name, "q": q, "u": u, "shock_bp": shock_bp(u),
                    })
    return sorted(rows, key=lambda row: (row["signal"], row["shock_bp"], row["security_id"],
                                         row["model"], row["quantile"]))


def entry_stress(records):
    """Равные веса выпусков внутри дат и равные веса календарно полных дат"""
    known_by_date = defaultdict(list)
    completed = defaultdict(int)
    excluded = []
    for row in sorted(records, key=lambda item: (item["signal"], item["security_id"])):
        signal = row["signal"]
        status = row["status"]
        if status != "INCOMPLETE":
            completed[signal] += 1
        if status == "CONDITIONAL":
            ratio = (row["exit_usd"] + row["known_rights_usd"]) / row["entry_usd"]
            known_by_date[signal].append({**row, "gross_ratio": ratio})
        else:
            excluded.append({
                "signal": signal, "security_id": row["security_id"], "status": status,
                "reason": row.get("missing", row.get("reason", status)),
            })

    date_rows, knot_rows, examples = [], [], []
    equally_dated = []
    for signal, count in sorted(completed.items()):
        group = known_by_date[signal]
        within_date = [(row, Fraction(1, len(group))) for row in group]
        result, knots, example = diagnostic_for_profile("SIGNAL", signal, len(group), count, 1, within_date)
        date_rows.append(serialize(result))
        knot_rows.extend(map(serialize, knots))
        if example is not None:
            examples.append(serialize(example))
        equally_dated.extend((row, weight / len(completed)) for row, weight in within_date)

    count_known = len(equally_dated)
    full_weight = equally_dated if completed and all(known_by_date[signal] for signal in completed) else []
    result, knots, example = diagnostic_for_profile(
        "EQUAL_DATES", "ALL", count_known, sum(completed.values()), len(completed), full_weight,
    )
    mean_row = serialize(result)
    knot_rows.extend(map(serialize, knots))
    if example is not None:
        examples.append(serialize(example))
    crossings = crossing_rows([row for row, _ in equally_dated])
    return {
        "summary": {
            "by_signal": {row["signal"]: row for row in date_rows},
            "equal_date_mean": mean_row,
            "n_known": count_known, "n_calendar": sum(completed.values()), "n_dates": len(completed),
            "n_unknown": sum(row["status"] == "UNKNOWN" for row in excluded),
            "n_incomplete": sum(row["status"] == "INCOMPLETE" for row in excluded),
        },
        "rows": {
            "entry_stress.csv": [*date_rows, mean_row], "entry_stress_knots.csv": knot_rows,
            "entry_stress_crossings.csv": list(map(serialize, crossings)),
            "entry_stress_exclusions.csv": excluded, "entry_stress_price_example.csv": examples,
        },
    }
