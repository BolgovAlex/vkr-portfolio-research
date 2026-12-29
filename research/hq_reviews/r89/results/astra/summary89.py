"""Веса наблюдений и исключение целых групп без пересчета прогноза"""

from fractions import Fraction as Q

from orders import pooled_bounds
from pairs89 import REPLACEMENT, YEARS, date_key

FIELDS = ("h_score", "b_score", "h_credit", "b_credit", "h_spread2", "b_spread2")
WEIGHTS = ("DATE", "PAIR", "COMPLETE")


def summarize(rows, weights):
    total = sum(weights)
    if not total:
        absent = (*FIELDS, "delta", "h_gain", "b_gain", "h_alignment", "b_alignment")
        return dict(status="UNKNOWN", **dict.fromkeys(absent))
    means = {f: sum(r[f]*w for r, w in zip(rows, weights, strict=True))/total for f in FIELDS}
    for model in ("h", "b"):
        gain = Q(1, 4) - means[model + "_score"]
        means[model + "_gain"] = gain
        means[model + "_alignment"] = gain + means[model + "_spread2"]
    return dict(status="CONDITIONAL", **means, delta=means["b_score"]-means["h_score"])


def daily_scores(groups):
    days = []
    for (year, signal), rows in groups.items():
        first = rows[0]
        observed = [r for r in rows if r["status"] == "CONDITIONAL"]
        d = summarize(observed, [1]*len(observed))
        if first["status"] == "NO_HORIZON":
            d["status"] = "NO_HORIZON"
        days.append(dict(year=year, signal=signal, entry=first["entry"], exit=first["exit"],
                         sessions=first["sessions"], known=len(observed),
                         unknown=sum(r["status"] == "UNKNOWN" for r in rows),
                         no_horizon=sum(r["status"] == "NO_HORIZON" for r in rows),
                         replacement=int(signal == REPLACEMENT), **d))
    return days


def aggregate(year, days, mode):
    selected = [r for r in days if r["known"] and (mode != "COMPLETE" or r["known"] == 120)]
    weights = [r["known"] if mode == "PAIR" else 1 for r in selected]
    return dict(year=year, weighting=mode, dates=len(selected),
                pairs=sum(r["known"] for r in selected),
                h_better_dates=sum(r["delta"] > 0 for r in selected),
                b_better_dates=sum(r["delta"] < 0 for r in selected),
                **summarize(selected, weights))


def sensitivity(year, days, bounds, baseline):
    drops = [(k, "YEAR", "") for k in YEARS] if year == "ALL" else []
    drops += [(r["year"], "DATE", r["signal"]) for r in days]
    for removed, unit, signal in drops:
        kept = [d for d in days if d["year"] != removed or (signal and d["signal"] != signal)]
        main = aggregate(year, kept, "DATE")
        limits = pooled_bounds([bounds[date_key(d)] for d in kept])
        yield dict(year=year, signal=signal, drop=unit, removed_year=removed,
                   replacement=int(signal == REPLACEMENT), dates=main["dates"], pairs=main["pairs"],
                   h_score=main["h_score"], b_score=main["b_score"], delta=main["delta"],
                   change=main["delta"]-baseline["delta"],
                   pair_delta=aggregate(year, kept, "PAIR")["delta"],
                   complete_delta=aggregate(year, kept, "COMPLETE")["delta"],
                   lower=limits["lower"], upper=limits["upper"],
                   lower_exact=limits["lower_exact"], upper_exact=limits["upper_exact"])


def summaries(days, bounds):
    by_key = {date_key(row): row for row in bounds}
    metrics, intervals, omissions = [], [], []
    for year in (*YEARS, "ALL"):
        span = [d for d in days if d["status"] != "NO_HORIZON" and (year == "ALL" or year == d["year"])]
        estimates = [aggregate(year, span, mode) for mode in WEIGHTS]
        metrics.extend(estimates)
        limits = [by_key[date_key(d)] for d in span]
        intervals.append(dict(year=year, **pooled_bounds(limits),
                              h_certain=sum(r["lower"] > 0 for r in limits),
                              b_certain=sum(r["upper"] < 0 for r in limits),
                              unresolved=sum(r["lower"] <= 0 <= r["upper"] for r in limits)))
        omissions.extend(sensitivity(year, span, by_key, estimates[0]))
    omissions.sort(key=lambda r: (r["year"], r["signal"], r["removed_year"]))
    return metrics, intervals, omissions
