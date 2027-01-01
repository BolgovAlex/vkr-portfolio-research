from collections import Counter
from datetime import date
from decimal import Decimal, ROUND_HALF_EVEN, localcontext

from r190 import feed


YEAR = 12
MONTHS = 300


def _check_months(months):
    if not isinstance(months, (list, tuple)) or len(months) != MONTHS:
        raise ValueError("STOP")
    previous_end = "1996-12-31"
    previous_strict = True
    for step, month in enumerate(months, 1):
        if not isinstance(month, dict):
            raise ValueError("STOP")
        try:
            end = date.fromisoformat(month.get("end"))
        except (TypeError, ValueError):
            raise ValueError("STOP") from None
        strict = month.get("strict")
        year_offset, month_offset = divmod(step - 1, YEAR)
        if (
            type(month.get("step")) is not int
            or month["step"] != step
            or month.get("day") != previous_end
            or month["end"] != end.isoformat()
            or (end.year, end.month) != (1997 + year_offset, month_offset + 1)
            or not isinstance(month.get("ready"), bool)
            or not isinstance(strict, bool)
            or (strict and not previous_strict)
        ):
            raise ValueError("STOP")
        previous_end = month["end"]
        previous_strict = strict
    if previous_end != "2021-12-31":
        raise ValueError("STOP")


def _percentage(numerator, denominator):
    if not denominator:
        return None
    with localcontext() as ctx:
        ctx.prec = 60
        ctx.rounding = ROUND_HALF_EVEN
        return format(Decimal(100 * numerator) / denominator, ".12f")


def _risk_bounds(known, total, above_25):
    unknown = total - known
    maximum = total // 20
    worst = above_25 + unknown
    if above_25 > maximum:
        status = "BREACH"
    elif worst <= maximum:
        status = "PASS"
    else:
        status = "UNKNOWN"
    breach = max(0, maximum + 1 - above_25)
    return {
        "known": known,
        "total": total,
        "unknown": unknown,
        "above_25": above_25,
        "max_allowed": maximum,
        "lower_pct": _percentage(above_25, total),
        "upper_pct": _percentage(worst, total),
        "new_to_breach": breach if breach <= unknown else None,
        "safe_to_pass": max(0, worst - maximum) if above_25 <= maximum else None,
        "var_status": status,
    }


def _phase_counts(phases):
    if not isinstance(phases, (list, tuple)) or len(phases) != YEAR * len(feed.BOOKS):
        raise ValueError("STOP")
    counts = {}
    for row in phases:
        if not isinstance(row, dict):
            raise ValueError("STOP")
        phase = row.get("phase")
        book = row.get("book")
        known = row.get("windows")
        above = row.get("above_25")
        if (
            type(phase) is not int
            or not 0 <= phase < YEAR
            or not isinstance(book, str)
            or book not in feed.BOOKS
            or type(known) is not int
            or type(above) is not int
            or not 0 <= above <= known
            or (phase, book) in counts
        ):
            raise ValueError("STOP")
        counts[phase, book] = known, above
    return counts


def calendar(months, phases):
    """Размечает границы окон и считает эмпирические пределы по фазам"""
    _check_months(months)
    counts = _phase_counts(phases)
    windows = [
        {
            "window": i,
            "start": month["day"],
            "end": months[i + YEAR - 1]["end"],
            "phase": i % YEAR,
            "strict": months[i + YEAR - 1]["strict"],
            "strict_start": i == 0 or months[i - 1]["strict"],
            "ready_steps": sum(step["ready"] for step in months[i : i + YEAR]),
        }
        for i, month in enumerate(months[: MONTHS - YEAR + 1])
    ]
    strict_windows = sum(window["strict"] for window in windows)
    summaries = []
    phase_risk = []
    for phase in range(YEAR):
        chain = windows[phase::YEAR]
        known = sum(window["strict"] for window in chain)
        total = len(chain)
        if any(left["end"] != right["start"] for left, right in zip(chain, chain[1:])):
            raise ValueError("STOP")
        first_dependent = chain[known] if known < total else None
        summaries.append({
            "phase": phase,
            "start": chain[0]["start"],
            "end": chain[-1]["end"],
            "last_strict_end": chain[known - 1]["end"] if known else None,
            "first_dependent_start": first_dependent["start"] if first_dependent else None,
            "first_dependent_end": first_dependent["end"] if first_dependent else None,
            "known": known,
            "total": total,
            "unknown": total - known,
            "steps": total * YEAR,
            "shared_boundaries": total - 1,
            "cash_only_windows": sum(window["ready_steps"] == 0 for window in chain),
        })
        for book in feed.BOOKS:
            reported_known, above = counts[phase, book]
            if reported_known != known:
                raise ValueError("STOP")
            phase_risk.append({"book": book, "phase": phase, **_risk_bounds(known, total, above)})

    return {
        "windows": windows,
        "phases": phase_risk,
        "strict_windows": strict_windows,
        "dependent_windows": len(windows) - strict_windows,
        "boundary_counts": {
            "strict_start_dependent_end": sum(w["strict_start"] and not w["strict"] for w in windows),
            "dependent_start_and_end": sum(not w["strict_start"] and not w["strict"] for w in windows),
        },
        "phase_calendar": summaries,
    }


def _activity(windows):
    histogram = Counter(window["ready_steps"] for window in windows)
    ready_uses = sum(steps * count for steps, count in histogram.items())
    return {
        "windows": len(windows),
        "ready_steps_histogram": {str(n): histogram[n] for n in range(YEAR + 1)},
        "ready_step_uses": ready_uses,
        "cash_rule_step_uses": YEAR * len(windows) - ready_uses,
        "cash_only_windows": histogram[0],
        "cash_only_pct": _percentage(histogram[0], len(windows)),
    }


def study():
    months = feed.months()
    result = calendar(months, feed.phases())
    risks = feed.risks()
    accounts = feed.accounts()
    strict_months = [month for month in months if month["strict"]]
    windows = result["windows"]
    full_risk = {}
    for book in feed.BOOKS:
        for scope, segment in (("STRICT", strict_months), ("FLAT", months)):
            account = accounts[book][scope]
            if (
                not segment
                or account["months"] != len(segment)
                or account["end"] != segment[-1]["end"]
                or account["substitutions"] != sum(month[book] for month in segment)
            ):
                raise ValueError("STOP")
        risk = risks[book]
        above = sum(phase["above_25"] for phase in result["phases"] if phase["book"] == book)
        if risk["windows"] != result["strict_windows"] or risk["above_25"] != above:
            raise ValueError("STOP")
        full_risk[book] = _risk_bounds(risk["windows"], len(windows), above)

    strict_windows = windows[: result["strict_windows"]]
    dependent_windows = windows[result["strict_windows"] :]
    cash_only = [w for w in windows if w["ready_steps"] == 0]
    january = windows[1::YEAR]
    result.update({
        "full_calendar_risk": full_risk,
        "calendar_years": [{"year": int(w["end"][:4]), **w} for w in windows[::YEAR]],
        "january_close": {
            "first": january[0],
            "last_strict": next((w for w in reversed(january) if w["strict"]), None),
            "first_dependent": next((w for w in january if not w["strict"]), None),
        },
        "activity": {
            name: _activity(subset)
            for name, subset in (
                ("all", windows),
                ("strict", strict_windows),
                ("dependent", dependent_windows),
                ("calendar_years", windows[::YEAR]),
                ("january_close", january),
            )
        },
        "cash_only_span": {
            "first": cash_only[0] if cash_only else None,
            "last": cash_only[-1] if cash_only else None,
        },
        "month_counts": {
            "strict": len(strict_months),
            "dependent": len(months) - len(strict_months),
            "ready_in_strict": sum(month["ready"] for month in strict_months),
            "cash_rule_in_strict": sum(not month["ready"] for month in strict_months),
        },
        "adaptive_var_status": "UNKNOWN",
    })
    return result
