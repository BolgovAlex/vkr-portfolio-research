"""Вес даты, вклады квантилей и парная диагностика покрытия"""

from collections import Counter, defaultdict
from fractions import Fraction as F
from typing import Any

from adapter import QUANTILES, hits, level_losses


QUANTILE_FIELDS = tuple(f"d{level}_bp" for level in QUANTILES)
SCORE_FIELDS = ("h_bp", "b_bp", "delta_bp", *QUANTILE_FIELDS)
COVER_COUNTS = ("hit", "below", "above", "equal_lo", "equal_hi", "boundary", "common_width_hit")


def mean(values):
    values = list(values)
    return sum(values, F(0)) / len(values) if values else None


def grouped(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[row["signal"]].append(row)
    return dict(sorted(groups.items()))


def moment(rows):
    return {field: mean(F(row[field]) for row in rows) for field in SCORE_FIELDS}


def weighted_moment(dates):
    return {field: mean(row[field] for row in dates if row[field] is not None) for field in SCORE_FIELDS}


def month_rows(groups):
    result = []
    observed_dates = sum(any(row["status"] == "CONDITIONAL" for row in rows) for rows in groups.values())
    for signal, rows in groups.items():
        known = [row for row in rows if row["status"] == "CONDITIONAL"]
        incomplete = sum(row["status"] == "INCOMPLETE" for row in rows)
        unknown = sum(row["status"] == "UNKNOWN" for row in rows)
        values = moment(known)
        delta, median = values["delta_bp"], values["d50_bp"]
        relation = "UNKNOWN" if delta is None or median is None else (
            "OPPOSITE" if delta * median < 0 else "SAME" if delta * median > 0 else "TIE"
        )
        result.append(dict(
            signal=signal, entry=rows[0]["entry"], exit=rows[0]["exit"], observed=len(known),
            unknown=unknown, incomplete=incomplete, panel_keys=len(rows), **values,
            contribution_bp=delta / observed_dates if delta is not None else None, median_relation=relation,
            **{f"contribution_{field}": value / (3 * observed_dates) if value is not None else None
               for field, value in values.items() if field in QUANTILE_FIELDS},
        ))
    return result


def omission_rows(months, baseline):
    result = []
    for row in months:
        if row["incomplete"]:
            continue
        remaining = [other for other in months if other["observed"] and other["signal"] != row["signal"]]
        values = weighted_moment(remaining)
        without = values["delta_bp"]
        change = without - baseline if baseline is not None and without is not None else None
        result.append(dict(
            omitted_signal=row["signal"], entry=row["entry"], omitted_observed=row["observed"],
            remaining_dates=len(remaining), remaining_observed=sum(other["observed"] for other in remaining),
            remaining_delta_bp=without, change_from_baseline_bp=change,
            sign_reversed=(without * baseline < 0) if without is not None and baseline is not None else None,
            **{f"remaining_d{level}_bp": values[f"d{level}_bp"] for level in QUANTILES},
        ))
    return result


def coverage_counts(rows, method):
    buckets = Counter(row[f"{method}_bucket"] for row in rows)
    return dict(
        hit=sum(hits(row[f"{method}_bucket"]) for row in rows),
        below=buckets["BELOW"], above=buckets["ABOVE"],
        equal_lo=buckets["LOWER_BOUNDARY"] + buckets["BOTH_BOUNDARIES"],
        equal_hi=buckets["UPPER_BOUNDARY"] + buckets["BOTH_BOUNDARIES"],
        boundary=buckets["LOWER_BOUNDARY"] + buckets["UPPER_BOUNDARY"] + buckets["BOTH_BOUNDARIES"],
        common_width_hit=sum(row[f"{method}_common_width_hit"] is True for row in rows),
    )


def coverage_table(groups):
    observed = {signal: [row for row in rows if row["status"] == "CONDITIONAL"] for signal, rows in groups.items()}
    result = []
    for method in ("h", "b"):
        dates = []
        for signal, rows in observed.items():
            n = len(rows)
            counts = coverage_counts(rows, method)
            dates.append(dict(
                signal=signal, model=method.upper(), observed=n,
                width_bp=mean(F(row[f"{method}_width_bp"]) for row in rows),
                score90_bp=mean(F(row[f"{method}_interval_score_bp"]) for row in rows),
                **{f"{name}_count": counts[name] for name in COVER_COUNTS},
                **{f"{name}_pct": F(100 * counts[name], n) if n else None for name in COVER_COUNTS},
            ))
        nonempty = [row for row in dates if row["observed"]]
        result.extend(dates)
        result.append(dict(
            signal="ALL_DATES", model=method.upper(), observed=sum(row["observed"] for row in dates),
            width_bp=mean(row["width_bp"] for row in nonempty),
            score90_bp=mean(row["score90_bp"] for row in nonempty),
            **{f"{name}_count": sum(row[f"{name}_count"] for row in dates) for name in COVER_COUNTS},
            **{f"{name}_pct": mean(row[f"{name}_pct"] for row in nonempty) for name in COVER_COUNTS},
        ))
    return result


def width_groups(groups):
    days = [[row for row in rows if row["status"] == "CONDITIONAL"] for rows in groups.values()]
    days = [rows for rows in days if rows]
    labels = {"B_WIDER": [], "EQUAL": [], "B_NARROWER": []}
    for rows in days:
        weight = F(1, len(days) * len(rows))
        for row in rows:
            difference = F(row["b_width_bp"]) - F(row["h_width_bp"])
            label = "B_WIDER" if difference > 0 else "B_NARROWER" if difference < 0 else "EQUAL"
            labels[label].append((row, weight))
    result = []
    for label, rows in labels.items():
        hit_pairs = [(hits(row["h_bucket"]), hits(row["b_bucket"]), weight) for row, weight in rows]
        result.append(dict(
            width_relation=label, observed=len(rows),
            h_only=sum(h and not b for h, b, _ in hit_pairs), b_only=sum(b and not h for h, b, _ in hit_pairs),
            both=sum(h and b for h, b, _ in hit_pairs), neither=sum(not h and not b for h, b, _ in hit_pairs),
            contribution_coverage_gap_pp=100 * sum((int(b) - int(h)) * w for h, b, w in hit_pairs),
        ))
    return result


def forecast_repeats(groups):
    result = []
    for signal, rows in groups.items():
        vectors = {method: [tuple(row[f"{method}_q{level}"] for level in QUANTILES) for row in rows]
                   for method in ("h", "b")}
        hist, boost = (Counter(vectors[method]) for method in ("h", "b"))
        pairs = Counter(zip(vectors["h"], vectors["b"], strict=True))
        result.append(dict(signal=signal, issued_pairs=len(rows), unique_h=len(hist), unique_b=len(boost),
                           unique_joint_pairs=len(pairs), largest_h_group=max(hist.values()),
                           largest_b_group=max(boost.values()), largest_joint_group=max(pairs.values())))
    return result


def missing_range(row) -> dict[str, Any]:
    h, b = (tuple(F(row[f"{model}_q{level}"]) for level in QUANTILES) for model in ("h", "b"))
    # На каждом промежутке между узлами разность линейна, после последнего узла постоянна
    points = sorted({F(-1)} | {q for q in (*h, *b) if q >= -1})
    source = [(y, sum(level_losses(y, b)) / 3 - sum(level_losses(y, h)) / 3) for y in points]
    arg_lo, lo = min(source, key=lambda item: item[1])
    arg_hi, hi = max(source, key=lambda item: item[1])
    return dict(signal=row["signal"], security_id=row["security_id"], status="UNKNOWN",
                lo_bp=lo, hi_bp=hi, lower_witness_y=arg_lo, upper_witness_y=arg_hi)


def aggregate(rows) -> dict[str, Any]:
    groups = grouped(rows)
    months = month_rows(groups)
    primary = weighted_moment(months)
    complete_dates = [row for row in months if row["observed"] and not row["unknown"] and not row["incomplete"]]
    known = [row for row in rows if row["status"] == "CONDITIONAL"]
    missing = [missing_range(row) for row in rows if row["status"] == "UNKNOWN"]
    denominator = len(known) + len(missing)
    known_sum = sum((F(row["delta_bp"]) for row in known), F(0))
    upper = lower = known_contribution = None
    if denominator:
        known_contribution = known_sum / denominator
        lower = (known_sum + sum(row["lo_bp"] for row in missing)) / denominator
        upper = (known_sum + sum(row["hi_bp"] for row in missing)) / denominator
    summary = dict(
        primary=primary,
        quantile_contributions={field: value / 3 if value is not None else None
                                for field, value in primary.items() if field in QUANTILE_FIELDS},
        observed=len(known), observed_dates=sum(bool(row["observed"]) for row in months),
        calendar_pairs=denominator, unknown=len(missing), incomplete=len(rows) - denominator,
        median_reversals=[row["signal"] for row in months if row["median_relation"] == "OPPOSITE"],
        complete_dates=[row["signal"] for row in complete_dates],
        complete_only=weighted_moment(complete_dates),
        observed_equal_pair_weight=moment(known), known_contribution_at_fixed_weight_bp=known_contribution,
        all_calendar_pairs_bound_bp={"lower": lower, "upper": upper, "weight": F(1, denominator) if denominator else None},
    )
    return dict(summary=summary, months=months, leave_one=omission_rows(months, primary["delta_bp"]),
                coverage=coverage_table(groups), width_groups=width_groups(groups),
                forecast_repeats=forecast_repeats(groups), missing_bounds=missing)
