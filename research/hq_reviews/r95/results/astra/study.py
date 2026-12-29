"""Календарные разности, классификация и независимые сводки по годам"""

from fractions import Fraction as Q
from math import prod

from circular import DELTA, TARGET, bp, fmt, sign, intervals, halves
from inputs import YEARS, PAIRS, LENGTHS, group, patterns, year_data


def monthly(key, left, right):
    rows, ratios = [], []
    for i, ((a, b, l), (_, _, r)) in enumerate(zip(left, right, strict=True), 1):
        ratio = l/r
        ratios.append(ratio)
        rows.append(dict(**key, month=i, start=a, end=b, left_growth_q=str(l),
                         right_growth_q=str(r), ratio_q=str(ratio),
                         d_bp=fmt(bp(ratio)), d_sign=sign(ratio-1)))
    return rows, ratios


def annual(key, left, right, series, main):
    l, r = (prod(x[2] for x in chain) for chain in (left,right))
    ratio = prod(series)
    if ratio != l/r:
        raise ValueError("monthly product")
    mean = bp(ratio)/12
    return dict(**key, status="OK", reason="", mean_bp=fmt(mean),
                mc6_low_bp=main["mc_low_bp"], mc6_high_bp=main["mc_high_bp"],
                exact6_low_bp=main["exact_low_bp"], exact6_high_bp=main["exact_high_bp"],
                effect_case=main["mc_case"], delta_bp=fmt(DELTA),
                year_left_q=str(l), year_right_q=str(r), year_ratio_q=str(ratio),
                year_diff_bp=fmt(bp(ratio)), year_sign=sign(ratio-1),
                practical_side="LEFT" if ratio>=TARGET else "RIGHT" if ratio<=1/TARGET else "INSIDE",
                mean_minus_delta_bp=fmt(mean-DELTA), mean_plus_delta_bp=fmt(mean+DELTA),
                abs_gap_bp=fmt(abs(mean)-DELTA), distance_bp=fmt(abs(abs(mean)-DELTA)))


def averages(means):
    rows = []
    for pair in PAIRS:
        if not all((y,pair) in means for y in YEARS):
            continue
        v = [means[y,pair] for y in YEARS]
        rows.append(dict(pair=pair, equal_mean_bp=fmt(sum(v)/3),
                         min_mean_bp=fmt(min(v)), max_mean_bp=fmt(max(v)),
                         min_year=YEARS[v.index(min(v))], max_year=YEARS[v.index(max(v))]))
    return rows


def analyze(raw, indices):
    groups = group(raw)
    plans = {n: patterns(n, indices[n]) for n in LENGTHS}
    tables = {name: [] for name in ("panel","monthly","intervals","support","percentiles",
                                    "halves","spread","averages")}
    means = {}
    for y in YEARS:
        books = year_data(groups, y)
        for pair in PAIRS:
            key = dict(year=y, pair=pair)
            a, b = (books[k] for k in pair.split("-"))
            if a[0] != "OK" or b[0] != "OK":
                status = "STOP" if "STOP" in (a[0], b[0]) else "UNKNOWN"
                reason = " / ".join(dict.fromkeys(r for r in (a[1],b[1]) if r))
                item = dict(**key, status=status, reason=reason, delta_bp=fmt(DELTA))
                for side, (state, _, chain) in (("left",a), ("right",b)):
                    if state == "OK":
                        item[f"year_{side}_q"] = str(prod(x[2] for x in chain))
                tables["panel"].append(item)
                continue
            left, right = a[2], b[2]
            rows, series = monthly(key, left, right)
            tables["monthly"].extend(rows)
            means[y,pair] = bp(prod(series))/12
            starts, spread = halves(key, series)
            tables["halves"].extend(starts)
            tables["spread"].append(spread)
            block_results = {n: intervals(key, series, n, plans[n]) for n in LENGTHS}
            panel = annual(key, left, right, series, block_results[6][0])
            tables["panel"].append(panel)
            for n, (result, support, witnesses) in block_results.items():
                for method in ("mc", "exact"):
                    result[method+"_change_vs_mc6"] = (int(result[method+"_case"] != panel["effect_case"])
                                                       if n != 12 else "")
                tables["intervals"].append(result)
                tables["support"].extend(support)
                tables["percentiles"].extend(witnesses)
    tables["averages"] = averages(means)
    return tables
