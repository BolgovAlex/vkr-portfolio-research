"""Границы касания для одних и тех же корзин и сводки календарей"""

from collections import Counter

from api import bounds, three_union_bounds
from inputs import AXES, difference


SIZES = (8, 16)
YEARS = (25, 35, 40, 50)
MEASURES = ("incomplete", "no_positive", "after_incomplete", "after_no_positive")


def _labeled(prefix, interval):
    a, b = interval if interval is not None else (None, None)
    return {prefix + "_min": a, prefix + "_max": b}


def _state(interval, n, k):
    if n is not None and n < k:
        return "INSUFFICIENT"
    if interval is None:
        return "UNKNOWN"
    low, high = interval
    if low > 0:
        return "INEVITABLE"
    return "POSSIBLE" if high > 0 else "NO_TOUCH"


def _strict_end_out(row):
    return bounds(row["p_label"], row["p_left"], row["strict_p60"])


def _monthly(row, k):
    n, incomplete, no_positive = (row[name] for name in ("p60", "p60_incomplete", "p60_no_positive"))
    last_only = row["last_only"]
    after_incomplete = difference(incomplete, last_only)
    after_no_positive = difference(no_positive, last_only)
    result = dict(
        month=row["month"], signal=row["signal"], end=row["end"], k=k, n=n, strict=row["strict_p60"],
        incomplete=incomplete, no_positive=no_positive, incomplete_positive=row["p60_incomplete_positive"],
        last_only=last_only, last_no_ret=row["last_no_ret"], prior_break=row["prior_break"],
        after_incomplete=after_incomplete, after_no_positive=after_no_positive,
        p9_strict=row["p_label"], p9_strict_end_out=row["p_left"],
    )
    for metric in MEASURES:
        population = result[metric]
        interval = bounds(n, population, k)
        result.update(
            _labeled(metric, interval),
            **_labeled(metric + "_union3", three_union_bounds(n, population, k)),
        )
        result[metric + "_state"] = _state(interval, n, k)
        result[metric + "_sum3_marginal_max"] = 3 * interval[1] if interval is not None else None
    removed = bounds(n, last_only, k)
    result.update(_labeled("repair_reduction", removed))
    result.update(_labeled("incomplete_positive", bounds(n, result["incomplete_positive"], k)))
    after = result["after_incomplete_min"]
    result["repair_clears_same_basket"] = (
        removed[1] > 0 and after == 0 if after is not None and removed is not None else None
    )
    strict_end = _strict_end_out(row)
    result.update(_labeled("p60_strict_end_out", strict_end))
    end_out_in_k = None
    if strict_end is not None:
        lower = bounds(n, strict_end[0], k)
        upper = bounds(n, strict_end[1], k)
        if lower is not None and upper is not None:
            end_out_in_k = lower[0], upper[1]
    result.update(_labeled("selected_strict_end_out", end_out_in_k))
    return result


def _reason_rows(wide, reasons):
    facts, margins = [], []
    for row in wide:
        n = row["p60"]
        if n is None or row["p60_no_positive"] is None:
            continue
        month = row["month"]
        counts = {axis: Counter() for axis in AXES}
        for cell, pairs in sorted(reasons.get(month, {}).items()):
            categories = dict(zip(AXES, cell, strict=True))
            facts.append(dict(month=month, **categories, **_reason_bounds(n, pairs)))
            for axis, category in categories.items():
                counts[axis][category] += pairs
        for axis, levels in AXES.items():
            for category in levels:
                margins.append(dict(month=month, axis=axis, category=category,
                                    **_reason_bounds(n, counts[axis][category])))
    return facts, margins


def _reason_bounds(n, pairs):
    row = dict(n=n, pairs=pairs)
    for k in SIZES:
        row.update(_labeled(f"k{k}", bounds(n, pairs, k)))
    return row


def _slice_first(years):
    return f"{2022 - years}-01"


def _horizons(monthly):
    rows = []
    for years in YEARS:
        first = _slice_first(years)
        for k in SIZES:
            part = [r for r in monthly if r["k"] == k and r["month"] >= first]
            for metric in MEASURES:
                counts = Counter(r[metric + "_state"] for r in part)
                known = [r for r in part if r[metric + "_min"] is not None]
                rows.append(dict(
                    years=years, start=first, end="2021-12", k=k, metric=metric, planned_months=len(part),
                    p60_months=sum(r["n"] is not None for r in part),
                    scored_months=len(known), missing_months=counts["UNKNOWN"],
                    insufficient=counts["INSUFFICIENT"], no_touch=counts["NO_TOUCH"],
                    possible=counts["POSSIBLE"], inevitable=counts["INEVITABLE"],
                    first_scored=known[0]["month"] if known else None,
                    last_scored=known[-1]["month"] if known else None,
                    eligible_month_issue_pairs=sum(r["n"] for r in known),
                    problem_month_issue_pairs=sum(r[metric] for r in known),
                    sum_monthly_min=sum(r[metric + "_min"] for r in known),
                    sum_monthly_max=sum(r[metric + "_max"] for r in known),
                ))
    return rows


def _repair(monthly):
    result = []
    for years in YEARS:
        for k in SIZES:
            part = [r for r in monthly if r["k"] == k and r["month"] >= _slice_first(years)]
            cleared = {}
            for metric in MEASURES[:2]:
                cleared[metric] = [
                    r["month"] for r in part
                    if r[metric + "_state"] in ("POSSIBLE", "INEVITABLE")
                    and r["after_" + metric + "_state"] == "NO_TOUCH"
                ]
            result.append(dict(
                years=years, k=k, ideal_repair_pairs=sum(r["last_only"] for r in part if r["last_only"] is not None),
                possible_reduction_months=sum((r["repair_reduction_max"] or 0) > 0 for r in part),
                can_clear_same_basket_months=sum(r["repair_clears_same_basket"] is True for r in part),
                sum_monthly_reduction_min=sum(r["repair_reduction_min"] or 0 for r in part),
                sum_monthly_reduction_max=sum(r["repair_reduction_max"] or 0 for r in part),
                max_reduction_per_basket=max((r["repair_reduction_max"] or 0 for r in part), default=0),
                no_longer_possible=cleared,
            ))
    return result


def _union_examples(monthly):
    examples = []
    for k in SIZES:
        for metric in MEASURES[:2]:
            part = [r for r in monthly if r["k"] == k and r["month"] >= "1997-01"
                    and r[metric + "_union3_max"] is not None]
            if not part:
                continue
            row = max(part, key=lambda r: r[metric + "_sum3_marginal_max"] - r[metric + "_union3_max"])
            examples.append(dict(
                month=row["month"], k=k, metric=metric, n=row["n"], b=row[metric],
                one_min=row[metric + "_min"], one_max=row[metric + "_max"],
                union_min=row[metric + "_union3_min"], union_max=row[metric + "_union3_max"],
                separate_sum=row[metric + "_sum3_marginal_max"],
            ))
    return examples


def analyze(wide, reasons):
    monthly = [_monthly(row, k) for row in wide for k in SIZES]
    facts, margins = _reason_rows(wide, reasons)
    horizons = _horizons(monthly)
    totals = {
        str(years): {
            axis: {
                category: sum(r["pairs"] for r in margins if r["month"] >= _slice_first(years)
                              and r["axis"] == axis and r["category"] == category)
                for category in allowed
            }
            for axis, allowed in AXES.items()
        }
        for years in YEARS
    }
    end_out = {}
    for years in YEARS:
        part = [r for r in monthly if r["k"] == SIZES[0] and r["month"] >= _slice_first(years)
                and r["p60_strict_end_out_min"] is not None]
        end_out[str(years)] = dict(
            scored_months=len(part), p9=sum(r["p9_strict_end_out"] for r in part),
            p60_sum_monthly_min=sum(r["p60_strict_end_out_min"] for r in part),
            p60_sum_monthly_max=sum(r["p60_strict_end_out_max"] for r in part),
            p60_possible_months=sum(r["p60_strict_end_out_max"] > 0 for r in part),
        )
    data = dict(
        horizons=horizons, repair=_repair(monthly), reasons_by_horizon=totals, union_examples_25y=_union_examples(monthly),
        strict_end_out=end_out,
        first_p60=next(row["month"] for row in wide if row["p60"] is not None),
        min_unaffected_p60=min(r["strict_p60"] for r in wide if r["strict_p60"] is not None),
    )
    return (monthly, horizons, facts, margins), data
