"""Минимальный перенос массы уровней, устраняющий преимущество MID"""

from decimal import Decimal as D, localcontext
from fractions import Fraction as F
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r214 import feed


MODELS = ("H", "B")
LEVELS = feed.QUANTILES
BASE = F(1, len(LEVELS))
SINGLE = tuple((q,) for q in LEVELS)
SYMMETRIC = tuple((q, 100 - q) if q < 50 else (q,) for q in LEVELS if q <= 50)


def _decimal(value):
    with localcontext() as ctx:
        ctx.prec = 60
        return format(D(value.numerator) / D(value.denominator), "f")


def _losses(c):
    nodes = c.get("nodes") or {}
    losses = {m: {} for m in feed.MODELS}
    for q in LEVELS:
        row = nodes.get(str(q)) or {}
        for m in feed.MODELS:
            source = row.get(m + "_bp")
            if source is not None and source != "":
                value = D(source)
                feed.require(value.is_finite() and value >= 0, "потеря уровня")
                losses[m][q] = F(value)
        if all(q in losses[m] for m in feed.MODELS):
            h, b, mid = (losses[m][q] for m in feed.MODELS)
            feed.require(mid <= (h + b) / 2 + F(feed.TOL), "выпуклость потери")
    return losses


def _witness(weights, gap, removed, receiver):
    radius = sum(abs(weights[q] - BASE) for q in LEVELS) / 2
    return dict(
        status="OK", radius=_decimal(radius), radius_exact=str(radius),
        weights={str(q): _decimal(weights[q]) for q in LEVELS},
        weights_exact={str(q): str(weights[q]) for q in LEVELS},
        active_levels=dict(donors=removed, receiver=list(receiver)),
        gap_at_witness_bp=_decimal(gap),
    )


def _unsolved(status, reason):
    return dict(
        status=status, reason=reason, radius=None, radius_exact=None,
        weights=None, weights_exact=None, active_levels=None, gap_at_witness_bp=None,
    )


def _challenge(gaps, groups):
    weights = dict.fromkeys(LEVELS, BASE)
    if len(gaps) != len(LEVELS):
        return dict(_unsolved("UNKNOWN", "MISSING_LEVEL_LOSS"), gap_bp=None)
    initial = sum(gaps.values()) * BASE
    scores = {group: sum(gaps[q] for q in group) / len(group) for group in groups}
    receiver = min(groups, key=scores.__getitem__)
    minimum = scores[receiver]
    common = dict(
        gap_bp=_decimal(initial), gap_exact_bp=str(initial), minimum_gap_bp=_decimal(minimum),
    )
    if initial <= 0:
        return dict(common, **_witness(weights, initial, [], ()))
    if minimum > 0:
        return dict(common, **_unsolved("NONE", "STRICTLY_POSITIVE_MINIMUM_GAP"))

    balance = initial
    donors = []
    moved = F(0)
    for group in sorted(groups, key=lambda group: (-scores[group], group)):
        improvement = scores[group] - minimum
        if not improvement:
            break
        amount = min(len(group) * BASE, balance / improvement)
        for q in group:
            weights[q] -= amount / len(group)
        donors.extend(group)
        moved += amount
        balance -= amount * improvement
        if balance == 0:
            break
    for q in receiver:
        weights[q] += moved / len(receiver)

    feed.require(balance == 0 and sum(weights.values()) == 1, "граница переноса")
    touch = sum(weights[q] * gaps[q] for q in LEVELS)
    feed.require(touch == 0 and min(weights.values()) >= 0, "свидетель переноса")
    return dict(common, **_witness(weights, touch, donors, receiver))


def _fixed_groups(gaps):
    result = {}
    for name in ("THREE", "OTHER_SIX"):
        levels = feed.GROUPS[name]
        if all(q in gaps for q in levels):
            gap = sum(gaps[q] for q in levels) / len(levels)
            radius = F(len(LEVELS) - len(levels), len(LEVELS))
            result[name] = dict(
                status="OK", gap_bp=_decimal(gap), gap_exact_bp=str(gap),
                mass_from_nine=_decimal(radius), mass_from_nine_exact=str(radius),
            )
        else:
            result[name] = dict(status="UNKNOWN", reason="MISSING_LEVEL_LOSS", gap_bp=None)
    return result


def robustness(c):
    """Радиус потери строгого преимущества для каждого исходного прогноза"""
    losses = _losses(c)
    comparators = {}
    for m in MODELS:
        gaps = {q: value - losses["MID"][q] for q, value in losses[m].items() if q in losses["MID"]}
        comparators[m] = dict(
            _challenge(gaps, SINGLE), symmetric=_challenge(gaps, SYMMETRIC),
            groups=_fixed_groups(gaps),
        )
    result = dict(status="OK", comparators=comparators)
    if any(row["status"] == "UNKNOWN" for row in comparators.values()):
        result.update(status="UNKNOWN", reason="MISSING_LEVEL_LOSS")
    return result


def _minimum(rows):
    known = [(key, m, row) for key, m, row in rows if row["status"] == "OK"]
    missing = any(row["status"] == "UNKNOWN" for _, _, row in rows)
    if not known:
        reason = "MISSING_LEVEL_LOSS" if missing else "STRICTLY_POSITIVE_MINIMUM_GAP"
        return dict(status="UNKNOWN" if missing else "NONE", reason=reason, radius=None)
    key, model, row = min(known, key=lambda entry: F(entry[2]["radius_exact"]))
    if missing and F(row["radius_exact"]) > 0:
        return dict(status="UNKNOWN", reason="MISSING_LEVEL_LOSS", radius=None)
    return dict(
        status="OK", case=key, comparator=model, radius=row["radius"],
        radius_exact=row["radius_exact"], active_levels=row["active_levels"],
        gap_at_witness_bp=row["gap_at_witness_bp"],
    )


def _window_summary(cases, period):
    def estimates(models, symmetric):
        rows = []
        for weight in feed.WEIGHTS:
            key = f"{period}/{weight}"
            for m in models:
                row = cases[key]["comparators"][m]
                rows.append((key, m, row["symmetric"] if symmetric else row))
        return _minimum(rows)

    def comparison(models):
        return dict(unrestricted=estimates(models, False), symmetric=estimates(models, True))

    fixed = {}
    for group in ("THREE", "OTHER_SIX"):
        fixed[group] = {}
        for m in MODELS:
            values = [cases[f"{period}/{w}"]["comparators"][m]["groups"][group] for w in feed.WEIGHTS]
            if any(row["status"] == "UNKNOWN" for row in values):
                fixed[group][m] = dict(status="UNKNOWN", reason="MISSING_LEVEL_LOSS", gap_bp=None)
            else:
                gaps = [F(row["gap_exact_bp"]) for row in values]
                fixed[group][m] = dict(
                    status="OK", low=_decimal(min(gaps)), high=_decimal(max(gaps)),
                )
    return dict(
        active_months=feed.PERIODS[period][1],
        against_each={m: comparison((m,)) for m in MODELS},
        against_both=comparison(MODELS), fixed_group_gap_bp=fixed,
    )


def _percent(row):
    if row["status"] == "NONE":
        return "Недостижимо"
    if row["status"] == "UNKNOWN":
        return "UNKNOWN"
    return f'{100 * D(row["radius"]):.2f}'.replace(".", ",")


def _panel(cases, summary):
    main = summary["STRICT"]["against_both"]
    free, symmetric = main["unrestricted"], main["symmetric"]
    answer = "Порог потери преимущества MID на 205 активных месяцах STRICT"
    if free["status"] == symmetric["status"] == "OK":
        weight = free["case"].split("/")[1]
        answer = (
            f'На 205 активных месяцах STRICT минимальный перенос массы равен {_percent(free)}% '
            f'для сравнения с {free["comparator"]} при схеме {weight}. '
            f'При симметричных весах минимум {_percent(symmetric)}%'
        )
    rows = []
    for key, result in cases.items():
        comparators = result["comparators"]
        rows.append([
            key.replace("/", " "), _percent(comparators["H"]), _percent(comparators["B"]),
            _percent(comparators["H"]["symmetric"]), _percent(comparators["B"]["symmetric"]),
        ])
    return dict(
        title="Сколько веса квантилей нужно перенести для потери преимущества MID",
        answer=answer,
        columns=[
            "Окно и веса бумаг", "Против H, масса %", "Против B, масса %",
            "Симметрия против H, масса %", "Симметрия против B, масса %",
        ],
        rows=rows,
        note=(
            "Старт с равных весов девяти уровней. Ноль означает, что исходного строгого "
            "преимущества уже нет. Недостижимо означает строго меньшую потерю при любом "
            "допустимом наборе весов. MID и веса бумаг фиксированы. LATE включает известные "
            "исходы последних 30 месяцев, ALL объединяет его со STRICT"
        ),
    )


def study():
    cases = {c["id"]: robustness(c) for c in feed.cases()}
    summary = {period: _window_summary(cases, period) for period in feed.PERIODS}
    return dict(cases=cases, summary=summary, panel=_panel(cases, summary))
