"""Счетное разложение логарифмического эффекта по наблюдавшимся дням."""

from dataclasses import dataclass
from decimal import Context, Decimal, ROUND_HALF_EVEN, localcontext
from fractions import Fraction

from inputs import Issue, MODELS, SOURCE, YEARS


BP = 10_000
PRECISION = 90
PAIRS = (("B", "M"), ("B", "H"), ("H", "M"))


@dataclass(frozen=True)
class Path:
    gross: Fraction
    contributions: tuple[Fraction, ...]


@dataclass(frozen=True)
class Effect:
    ratio: Fraction
    days: tuple[str, ...]
    contributions: tuple[Fraction, ...]

    @property
    def total(self):
        return sum(self.contributions, Fraction(0))

    @property
    def absolute(self):
        return sum(map(abs, self.contributions), Fraction(0))


def fixed(value, places=6):
    units = round(value * 10**places)
    whole, tail = divmod(abs(units), 10**places)
    prefix = "-" if units < 0 else ""
    if not places:
        return prefix + str(whole)
    return prefix + f"{whole}.{tail:0{places}d}"


def sign(value):
    return (value > 0) - (value < 0)


def pct(numerator, denominator):
    return None if denominator == 0 else fixed(100 * numerator / denominator)


def account_path(nav, precision=PRECISION):
    """Один коэффициент на весь интервал, включая равные граничные NAV."""
    start, end = nav[0], nav[-1]
    gross = Fraction(end, start)
    if start == end:
        coefficient = Fraction(BP, start)
    else:
        with localcontext(Context(prec=precision, rounding=ROUND_HALF_EVEN)):
            logarithm = (Decimal(gross.numerator) / Decimal(gross.denominator)).ln()
        coefficient = BP * Fraction(logarithm) / (end - start)
    return Path(gross, tuple(coefficient * (b - a) for a, b in zip(nav, nav[1:])))


def issue_as_row(issue):
    return {"status": issue.status, "reason": issue.reason}


def window_data(period, source):
    boundary = f"{period.year}/{period.i}"
    series = {
        model: {
            day: nav for day, nav in source[period.year, model].items()
            if period.start <= day <= period.end
        }
        for model in MODELS
    }
    days = sorted(set().union(*(set(daily) for daily in series.values())))
    if len(days) > period.sessions + 1:
        return Issue("STOP", f"{boundary}: more distinct dates than the common grid")
    if len(days) < period.sessions + 1 or days[0] != period.start or days[-1] != period.end:
        return Issue("UNKNOWN", f"{boundary}: incomplete common grid {period.start} to {period.end}")
    for model, daily in series.items():
        absent = next((day for day in days if day not in daily), None)
        if absent is not None:
            return Issue("UNKNOWN", f"{boundary}/{model}/{absent}: missing close on the common grid")
    return days, series


def effects(period, source, precision=PRECISION):
    window = window_data(period, source)
    if isinstance(window, Issue):
        return {f"{x}-{y}": window for x, y in PAIRS}
    dates, series = window
    paths, faults = {}, {}
    for model, by_date in series.items():
        nav = tuple(by_date[day] for day in dates)
        issues = [value for value in nav if isinstance(value, Issue)]
        if issues:
            faults[model] = next((issue for issue in issues if issue.status == "STOP"), issues[0])
        elif nav[0] <= 0 or nav[-1] <= 0:
            failed = dates[0] if nav[0] <= 0 else dates[-1]
            faults[model] = Issue("STOP", f"{period.year}/{period.i}/{model}/{failed}: nonpositive boundary NAV")
        else:
            paths[model] = account_path(nav, precision)

    result = {}
    for x, y in PAIRS:
        key = f"{x}-{y}"
        issues = [faults[m] for m in (x, y) if m in faults]
        if issues:
            result[key] = next((issue for issue in issues if issue.status == "STOP"), issues[0])
        else:
            left, right = paths[x], paths[y]
            result[key] = Effect(
                left.gross / right.gross, tuple(dates[1:]),
                tuple(a - b for a, b in zip(left.contributions, right.contributions, strict=True)),
            )
    return result


def detail(effect):
    if isinstance(effect, Issue):
        return issue_as_row(effect)
    days, values = effect.days, effect.contributions
    early, last = effect.total - values[-1], values[-1]
    absolute = effect.absolute
    strongest = sorted(range(len(days)), key=lambda t: (-abs(values[t]), days[t]))[:3] if absolute else []
    early_sign, full_sign = sign(early), sign(effect.ratio - 1)
    return {
        "status": "OK",
        "endpoint_growth_ratio": str(effect.ratio),
        "d_bp": fixed(effect.total),
        "before_last_bp": fixed(early),
        "last_day_bp": fixed(last),
        "abs_all_days_bp": fixed(absolute),
        "last_day_abs_share_pct": pct(abs(last), absolute),
        "largest_day": days[strongest[0]] if strongest else None,
        "largest_day_bp": fixed(values[strongest[0]]) if strongest else None,
        "largest_day_abs_share_pct": pct(abs(values[strongest[0]]), absolute) if strongest else None,
        "top3_days": [days[t] for t in strongest],
        "top3_days_abs_share_pct": pct(sum(abs(values[t]) for t in strongest), absolute),
        "sign_full": full_sign,
        "sign_before_last": early_sign,
        "sign_differs": early_sign != full_sign,
        "opposite_signs": early_sign * full_sign == -1,
    }


def audit_chain(pairwise):
    if not all(isinstance(effect, Effect) for effect in pairwise.values()):
        return None
    bm, bh, hm = pairwise["B-M"], pairwise["B-H"], pairwise["H-M"]
    if bm.ratio != bh.ratio * hm.ratio:
        raise ArithmeticError("Endpoint ratio chain does not reconcile")
    if any(x != y + z for x, y, z in zip(bm.contributions, bh.contributions, hm.contributions, strict=True)):
        raise ArithmeticError("Daily pair chain does not reconcile before rounding")
    return len(bm.days)


def calendar_rows(period, pairwise, count):
    known = next((effect for effect in pairwise.values() if isinstance(effect, Effect)), None)
    if known is None:
        return
    for t, day in enumerate(known.days):
        cells = {
            f"{pair.replace('-', '_')}_bp": fixed(effect.contributions[t]) if isinstance(effect, Effect) else None
            for pair, effect in pairwise.items()
        }
        yield {
            "year": period.year, "period": period.i, "start": period.start, "end": period.end,
            "date": day, "end_execution_close": day == period.end,
            **cells, "pair_identity": "EXACT" if count is not None else "UNKNOWN",
        }


def annual_summary(keys, pair):
    items = [(p, effects[pair], metrics[pair]) for p, effects, metrics in keys]
    known = [(p, effect, result) for p, effect, result in items if isinstance(effect, Effect)]
    report = {"periods": len(items), "observed_periods": len(known)}
    if len(known) != len(items):
        missing = [(p.i, effect.status) for p, effect, _ in items if isinstance(effect, Issue)]
        status = "STOP" if any(state == "STOP" for _, state in missing) else "UNKNOWN"
        return report | {"status": status, "unavailable_periods": dict(missing)}

    absolute = sum(effect.absolute for _, effect, _ in known)
    edge_absolute = sum(abs(effect.contributions[-1]) for _, effect, _ in known)
    biggest = sum(max(map(abs, effect.contributions)) for _, effect, _ in known)
    biggest_three = sum(
        sum(sorted(map(abs, effect.contributions), reverse=True)[:3])
        for _, effect, _ in known
    )
    return report | {
        "status": "OK",
        "transitions": sum(p.sessions for p, _, _ in known),
        "mean_d_bp": fixed(sum(effect.total for _, effect, _ in known) / len(known)),
        "mean_before_last_bp": fixed(
            sum(effect.total - effect.contributions[-1] for _, effect, _ in known) / len(known)
        ),
        "mean_last_day_bp": fixed(sum(effect.contributions[-1] for _, effect, _ in known) / len(known)),
        "absolute_sum_bp": fixed(absolute),
        "last_day_absolute_sum_bp": fixed(edge_absolute),
        "last_day_abs_share_pct": pct(edge_absolute, absolute),
        "largest_day_per_period_abs_share_pct": pct(biggest, absolute),
        "top3_days_per_period_abs_share_pct": pct(biggest_three, absolute),
        "last_day_sign_changes": sum(result["sign_differs"] for _, _, result in known),
        "last_day_strict_reversals": sum(result["opposite_signs"] for _, _, result in known),
    }


def analyze(periods, source, precision=PRECISION):
    rows, intervals, signs, cases, records = [], [], [], [], []
    checked_dates = 0
    pair_keys = tuple(f"{x}-{y}" for x, y in PAIRS)
    for period in periods:
        pairwise = effects(period, source, precision)
        count = audit_chain(pairwise)
        checked_dates += count or 0
        details = {pair: detail(effect) for pair, effect in pairwise.items()}
        records.append((period, pairwise, details))
        rows.extend(calendar_rows(period, pairwise, count))
        coordinates = {
            "year": period.year, "period": period.i, "start": period.start,
            "end": period.end, "sessions": period.sessions,
        }
        for pair, metrics in details.items():
            item = coordinates | {"pair": pair} | metrics
            intervals.append(item)
            if metrics.get("sign_differs"):
                signs.append(item)
        bm = pairwise["B-M"]
        if count is not None:
            cases.append((abs(bm.contributions[-1]), coordinates | {
                "pairs": {
                    pair: {k: item[k] for k in ("before_last_bp", "last_day_bp", "d_bp", "sign_differs")}
                    for pair, item in details.items()
                },
            }))

    ranked = sorted(cases, key=lambda case: (-case[0], case[1]["year"], case[1]["period"]))
    by_year = {
        year: {pair: annual_summary([item for item in records if item[0].year == year], pair) for pair in pair_keys}
        for year in YEARS
    }
    balanced = len(cases) == len(periods)
    return {
        "source_commit": SOURCE,
        "version": "R70_ARCHIVE",
        "scope": "US_DEVELOPMENT",
        "period_kind": "complete",
        "date_window": "(start,end]",
        "units": {"nav": "USD", "effect": "log_bp", "absolute_share": "percent"},
        "archived_fee_bp_per_side": 3,
        "s01_at_10bp": "UNKNOWN",
        "periods_total": len(periods),
        "expected_transitions": sum(period.sessions for period in periods),
        "dates_with_exact_pair_identity": checked_dates,
        "pair_interval_status_counts": {
            status: sum(row["status"] == status for row in intervals) for status in ("OK", "STOP", "UNKNOWN")
        },
        "yearly": by_year,
        "intervals": intervals,
        "sign_changes": signs,
        "two_largest_B_minus_M_last_day_shifts_status": "OK" if balanced else "UNKNOWN",
        "two_largest_B_minus_M_last_day_shifts": [case for _, case in ranked[:2]] if balanced else [],
    }, rows
