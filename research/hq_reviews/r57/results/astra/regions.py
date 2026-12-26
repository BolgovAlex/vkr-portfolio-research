"""Разбиение прямой неизвестного эффекта без подстановки значений z"""

from fractions import Fraction as Q

from observed import D, DELTA, FEES, MODES, PAIRS, PERIODS, SCOPE, check, log_bp, text

# Для границы c = sδ храним направление роста и удвоенные коэффициенты p, a, δ
CUTS = {
    "forecast": (1, -2, 0, 4),
    "allocation": (-1, 2, 4, -4),
    "interaction": (-1, 2, 0, -2),
    "forecast_first": (1, 0, 0, 2),
    "allocation_second": (-1, 2, 2, -2),
}
TARGETS = {-1: "neg", 0: "zero", 1: "pos"}
CLASSES = ("BELOW_NEG", "AT_NEG", "NEGATIVE", "ZERO", "POSITIVE", "AT_POS", "ABOVE_POS")


def sign(x):
    return int(x > 0) - int(x < 0)


def larger(direction):
    return {1: "FORECAST", 0: "EQUAL", -1: "ALLOCATION"}[direction]


def constant_class(ratio):
    return CLASSES[3 + sum(sign(ratio - D**s) for s in TARGETS)]


def events(p, a):
    """p и a здесь представлены точными exp(12g/10000)"""
    for name, (_, cp, ca, cd) in CUTS.items():
        for s, suffix in TARGETS.items():
            yield name + "_" + suffix, (cp, ca, cd*s), p**cp * a**ca * D**(cd*s)
    yield "absolute_average", (0, 2, 0), a**2
    yield "absolute_forecast_first", (1, 1, 0), p*a


def partition(p, a):
    # Нечетные номера - точки, четные - открытые интервалы, включая оба луча
    cuts = list(events(p, a))
    keys = sorted({key for _, _, key in cuts})
    order = {k: i for i, k in enumerate(keys, 1)}
    positions = {event: 2 * order[key] - 1 for event, _, key in cuts}
    levels = {i: text(log_bp(key, 24)) for key, i in order.items()}
    check(len(set(levels.values())) == len(keys), "boundary precision")
    borders = [dict(cut_id=order[k], event=event, cut_bp=levels[order[k]],
                    coef_p=Q(cp, 2), coef_a=Q(ca, 2), coef_delta=Q(cd, 2))
               for event, (cp, ca, cd), k in sorted(cuts, key=lambda row: row[2])]
    info = dict(p_bp=text(log_bp(p, 12)), a_bp=text(log_bp(a, 12)),
                d_bp=text(log_bp(p*a, 12)), delta_bp=text(DELTA),
                forecast_second=constant_class(p), allocation_first=constant_class(a),
                larger_rule_first=larger(sign(p*a-1) * sign(p-a)))
    info.update({event + "_bp": levels[(i+1)//2] for event, i in positions.items()})
    cells = []
    for i in range(2 * len(keys) + 1):
        l, r = (i+1)//2, i//2+1
        row = dict(region=i, kind="POINT" if i % 2 else "OPEN", left_id=l or None,
                   right_id=r if r <= len(keys) else None,
                   left_bp=levels.get(l, "-INF"), right_bp=levels.get(r, "+INF"))
        for name, (direction, _, _, _) in CUTS.items():
            # Сумма трех знаков однозначно различает семь областей относительно -δ, 0, δ
            code = sum(sign(i - positions[name + "_" + suffix]) for suffix in TARGETS.values())
            row[name] = CLASSES[3 + direction * code]
        for tag in ("average", "forecast_first"):
            row["larger_" + tag] = larger(sign(p*a-1) * sign(i - positions["absolute_" + tag]))
        cells.append(row)
    return info, borders, cells


def month_constraints(first, second):
    # Строгое неравенство на диагонали, нестрогое на отдельной границе нуля
    j, f = first, second
    return dict(jan_zero_bp=text(log_bp(1/j, 12)), feb_zero_bp=text(log_bp(1/f, 12)),
                sum_zero_bp=text(log_bp(1/(j*f), 12)),
                jan_plus_bp=text(log_bp(D**2/j, 12)), feb_plus_bp=text(log_bp(D**2/f, 12)),
                sum_plus_bp=text(log_bp(D**4/(j*f), 12)),
                positive_one_nonpositive="z1+z2>sum_zero AND (z1<=jan_zero OR z2<=feb_zero)",
                both_above_delta="z1>jan_plus AND z2>feb_plus")


def unknown_tables(factors):
    out = {k: [] for k in ("conditions", "boundaries", "regions", "months")}
    for b in FEES:
        for mode in MODES:
            common = dict(scope=SCOPE, fee_bp=b, mode=mode, pair="B-M", status="FIXED", missing="UNKNOWN")
            values = {}
            for period in PERIODS:
                power = 6 if period == "mean" else 12
                p, a, d = (factors[b, mode, pair, period] ** power for pair in PAIRS)
                check(p * a == d, "exact path")
                values[period] = p
                info, borders, cells = partition(p, a)
                keys = dict(**common, period=period)
                out["conditions"].append(keys | info)
                out["boundaries"].extend(keys | r for r in borders)
                out["regions"].extend(keys | r for r in cells)
            check(values["jan"] * values["feb"] == values["mean"]**2, "month relation")
            out["months"].append(common | month_constraints(values["jan"], values["feb"]))
    return out
