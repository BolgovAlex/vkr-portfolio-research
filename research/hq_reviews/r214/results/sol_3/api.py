"""Чувствительность преимущества MID к периоду оценки и пропущенной массе"""

from decimal import Context, Decimal, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_EVEN, localcontext
from fractions import Fraction
from pathlib import Path
import sys


reviews = str(Path(__file__).resolve().parents[3])
if reviews not in sys.path:
    sys.path.insert(0, reviews)

from r214 import feed


COMPARATORS = ("H", "B")
ZERO, ONE = Fraction(0), Fraction(1)
TOLERANCE = Fraction(feed.TOL)


def _number(value):
    if value is None or value == "":
        return None
    try:
        return Fraction(value)
    except (ValueError, TypeError, ZeroDivisionError, OverflowError):
        raise ValueError("STOP неверный формат числа") from None


def _text(value, rounding=ROUND_HALF_EVEN):
    if value is None:
        return None
    with localcontext(Context(prec=60, rounding=rounding)):
        return format(Decimal(value.numerator) / Decimal(value.denominator), "f")


def _gaps(c):
    levels = feed.GROUPS["NINE"]
    nodes = c.get("nodes") or {}
    means = {}
    for model in feed.MODELS:
        losses = [_number((nodes.get(str(level)) or {}).get(model + "_bp")) for level in levels]
        feed.require(all(loss is None or loss >= 0 for loss in losses), "отрицательная квантильная потеря")
        means[model] = None if None in losses else sum(losses) / len(levels)
    mid = means["MID"]
    gaps = {model: None if None in (means[model], mid) else means[model] - mid for model in COMPARATORS}
    if None not in gaps.values():
        feed.require(sum(gaps.values()) >= -TOLERANCE, "выпуклость потери MID")
    return gaps


def _mass(c):
    source = c.get("coverage") or {}
    missing = _number(source.get("mean_missing_share"))
    rows, known, positive_known, positive_unknown = (
        source.get(name) for name in ("rows", "known_rows", "positive_known", "positive_unknown")
    )
    feed.require(missing is None or 0 <= missing <= 1, "доля пропущенной массы")
    feed.require(all(n is None or (type(n) is int and n >= 0) for n in (rows, known, positive_known, positive_unknown)),
                 "число строк")
    if None not in (rows, known):
        feed.require(known <= rows, "покрытие строк")
    if None not in (known, positive_known):
        feed.require(positive_known <= known, "известные строки с положительным весом")
    if None not in (rows, known, positive_unknown):
        feed.require(positive_unknown <= rows - known, "неизвестные строки с положительным весом")
    if None not in (missing, positive_unknown):
        feed.require((missing == 0) == (positive_unknown == 0), "пропущенная масса и число строк")

    raw_ratio = Fraction(rows - known, rows) if rows and known is not None else None
    positive_rows = None if None in (positive_known, positive_unknown) else positive_known + positive_unknown
    positive_ratio = Fraction(positive_unknown, positive_rows) if positive_rows else None
    return missing, {
        "rows": rows,
        "known_rows": known,
        "positive_known": positive_known,
        "positive_unknown": positive_unknown,
        "mean_missing_share": _text(missing),
        "pooled_unknown_row_share": _text(raw_ratio),
        "pooled_positive_unknown_share": _text(positive_ratio),
    }


def _interval(low, high):
    return {"low": _text(low, ROUND_FLOOR), "high": _text(high, ROUND_CEILING),
            "low_closed": True, "high_closed": True}


def _sign(gap):
    if gap is None:
        return "UNKNOWN"
    return "POSITIVE" if gap > 0 else "NEGATIVE" if gap < 0 else "ZERO"


def _comparison(gap, missing):
    reason = None
    if gap is None:
        reason = "не хватает потерь девяти уровней"
    elif missing is None:
        reason = "неизвестна средняя доля пропущенной массы"

    at_one = None
    critical = ZERO if gap == 0 else None
    critical_status = "ZERO_GAP" if gap == 0 else "UNKNOWN"
    unrestricted = {"status": "UNKNOWN", "interval_bp": None,
                    "reason": reason or "для пропущенной массы неизвестна граница отклонения потерь"}
    if reason is None:
        at_one = _interval(gap - missing, gap + missing)
        if gap != 0:
            if missing == 0:
                critical_status = "NO_MISSING_MASS"
            else:
                critical, critical_status = abs(gap) / missing, "FINITE"
        if missing == 0:
            unrestricted = {"status": "OK", "interval_bp": _interval(gap, gap), "reason": None}

    return {
        "status": "UNKNOWN" if reason else "OK",
        "reason": reason,
        "gap_bp": _text(gap),
        "observed_sign": _sign(gap),
        "critical_k_bp": _text(critical),
        "critical_k_status": critical_status,
        "lower_slope": _text(-missing) if missing is not None else None,
        "upper_slope": _text(missing),
        "interval_at_k_1_bp": at_one,
        "without_k_bound": unrestricted,
    }


def _coverage(c, gaps):
    missing, mass = _mass(c)
    comparisons = {model: _comparison(gap, missing) for model, gap in gaps.items()}
    problems = [row["reason"] for row in comparisons.values() if row["reason"]]
    return {
        "status": "UNKNOWN" if problems else "OK",
        "reason": problems[0] if problems else None,
        "active_months": c.get("active"),
        "coverage": mass,
        "comparisons": comparisons,
    }


def coverage(c):
    """Преимущество по NINE и диапазон при условном пределе K"""
    return _coverage(c, _gaps(c))


def _region(start, end):
    if start > 0 and end > 0:
        return ZERO, ONE, True, True
    if start <= 0 and end <= 0:
        return None
    tie = start / (start - end)
    return (ZERO, tie, True, False) if start > 0 else (tie, ONE, False, True)


def _show_region(region):
    if region is None:
        return {"status": "EMPTY"}
    low, high, low_closed, high_closed = region
    return {
        "status": "OK",
        "low": _text(low, ROUND_CEILING),
        "high": _text(high, ROUND_FLOOR),
        "low_closed": low_closed,
        "high_closed": high_closed,
    }


def _intersection(regions):
    if any(region is None for region in regions):
        return None
    low, high = max(region[0] for region in regions), min(region[1] for region in regions)
    low_closed = all(row[0] < low or row[2] for row in regions)
    high_closed = all(row[1] > high or row[3] for row in regions)
    if low > high or (low == high and not (low_closed and high_closed)):
        return None
    return low, high, low_closed, high_closed


def _mix(strict, late, combined, share):
    observed = {
        "strict_gap_bp": _text(strict),
        "late_gap_bp": _text(late),
        "all_gap_bp": _text(combined),
        "change_without_late_bp": _text(strict - combined) if None not in (strict, combined) else None,
    }
    if strict is None or late is None:
        return {**observed, "status": "UNKNOWN", "reason": "не хватает потерь STRICT или LATE",
                "critical_late_share": None, "strict_win": {"status": "UNKNOWN"}}, None

    actual = (1 - share) * strict + share * late
    if combined is not None:
        feed.require(abs(combined - actual) <= TOLERANCE, "средние STRICT, LATE и ALL расходятся")

    threshold = None
    if strict == late == 0:
        kind = "ALL_TIE"
    elif strict * late > 0:
        kind = "NONE"
    else:
        threshold = strict / (strict - late)
        kind = "TOUCH" if threshold in (ZERO, ONE) else "CROSS"

    region = _region(strict, late)
    return {
        "status": "OK" if combined is not None else "UNKNOWN",
        "reason": None if combined is not None else "не хватает опубликованной оценки ALL",
        **observed,
        "at_actual_share_bp": _text(actual),
        "critical_late_share": _text(threshold),
        "threshold_status": kind,
        "strict_win": _show_region(region),
    }, region


def _panel(cases, summary):
    def display(value, places):
        return "UNKNOWN" if value is None else format(Decimal(value), f".{places}f").replace(".", ",")

    def percent(value):
        return "UNKNOWN" if value is None else display(Decimal(value) * 100, 4)

    rows = []
    for weight, group in summary["by_weight"].items():
        for model, row in group.items():
            threshold = row["critical_late_share"]
            if threshold is not None:
                crossing = percent(threshold)
            else:
                labels = {"NONE": "Без порога", "ALL_TIE": "Всегда равны"}
                crossing = labels.get(row.get("threshold_status"), "UNKNOWN")
            k = cases[f"ALL/{weight}"]["comparisons"][model]
            k_value = ("Без порога" if k["critical_k_status"] == "NO_MISSING_MASS"
                       else display(k["critical_k_bp"], 2))
            rows.append([f"{weight} / {model}", display(row.get("strict_gap_bp"), 3), display(row.get("late_gap_bp"), 3),
                         display(row.get("all_gap_bp"), 3), crossing, k_value])

    share = percent(summary["actual_late_share"])
    common = summary["common_strict_win"]
    if summary["mid_beats_both_at_actual_share"]:
        answer = f"На 235 активных месяцах при {share}% LATE полусумма MID опережает обе модели"
        if common["status"] == "OK" and common["low_closed"] and common["low"] == "0" and not common["high_closed"]:
            answer += f", первое касание при {percent(common['high'])}% LATE"
    else:
        answer = f"Средние потери полусуммы при доле LATE {share}% на всех активных месяцах"
    return {
        "title": "Сохраняется ли преимущество MID при добавлении последних месяцев",
        "answer": answer,
        "columns": ["Веса / соперник", "STRICT, б.п.", "LATE, б.п.", "ALL, б.п.",
                    "Порог LATE, %", "Порог K в ALL, б.п."],
        "rows": rows,
        "note": ("Потеря соперника минус потеря MID по девяти уровням. Месяцы имеют равный вес. "
                 "K - условная граница отклонения разности потерь на пропущенной массе. "
                 "Порог означает касание нуля"),
    }


def study():
    records = feed.cases()
    inputs = {c["id"]: c for c in records}
    ids = [f"{period}/{weight}" for period in feed.PERIODS for weight in feed.WEIGHTS]
    feed.require(len(records) == len(inputs) and inputs.keys() == set(ids), "ключи девяти разрезов")
    active = {period: values[1] for period, values in feed.PERIODS.items()}
    feed.require(all(c["active"] == active[key.split("/")[0]] for key, c in inputs.items())
                 and active["STRICT"] + active["LATE"] == active["ALL"], "число активных месяцев")
    share = Fraction(active["LATE"], active["ALL"])

    gaps = {key: _gaps(inputs[key]) for key in ids}
    cases = {key: _coverage(inputs[key], gaps[key]) for key in ids}
    mixtures, regions = {}, []
    complete_mixing = True
    all_gaps_known = []
    for weight in feed.WEIGHTS:
        mixtures[weight] = {}
        for model in COMPARATORS:
            strict, late, combined = (gaps[f"{period}/{weight}"][model] for period in ("STRICT", "LATE", "ALL"))
            mix, region = _mix(strict, late, combined, share)
            mixtures[weight][model] = mix
            if None in (strict, late):
                complete_mixing = False
            else:
                regions.append(region)
            all_gaps_known.append(combined)

    all_thresholds = [
        (Fraction(row["critical_k_bp"]), weight, model)
        for weight in feed.WEIGHTS
        for model, row in cases[f"ALL/{weight}"]["comparisons"].items()
        if row["critical_k_bp"] is not None
    ]
    k_floor = None
    if all(cases[f"ALL/{weight}"]["status"] == "OK" for weight in feed.WEIGHTS) and all_thresholds:
        limit, weight, model = min(all_thresholds)
        k_floor = {"bp": _text(limit), "weight": weight, "comparator": model}

    summary = {
        "status": "OK" if all(c["status"] == "OK" for c in cases.values()) else "UNKNOWN",
        "active_months": active,
        "actual_late_share": _text(share),
        "by_weight": mixtures,
        "common_strict_win": _show_region(_intersection(regions)) if complete_mixing else {"status": "UNKNOWN"},
        "mid_beats_both_at_actual_share": None if None in all_gaps_known else min(all_gaps_known) > 0,
        "all_min_critical_k": k_floor,
    }
    return {"cases": cases, "summary": summary, "panel": _panel(cases, summary)}
