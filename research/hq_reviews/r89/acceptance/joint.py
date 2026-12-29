"""Единая проверка ранжирования и сравнение с вероятностью 1/2"""

import csv
import sys
from collections import Counter, defaultdict
from fractions import Fraction as F
from itertools import product
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = Path(sys.argv[1])
PAIR = "year signal i j security_i security_j"
DAY = "year signal"
D = 14400


def read(p):
    with p.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def index(rows, key=PAIR):
    by = {tuple(r[s] for s in key.split()): r for r in rows}
    assert len(by) == len(rows)
    return by


def part(role, table, key=PAIR):
    return index(read(ROOT / "results" / role / "output" / (table + ".csv")), key)


def write(name, fields, rows):
    with (OUT / name).open("x", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(fields.split())
        w.writerows(rows)


def fmt(x):
    return f"{F(x):.12f}"


def agree(v, x):
    return abs(F(v) - x) <= F(1, 10**9)


def avg(values):
    return F(sum(values), len(values))


def result(x):
    return "I" if x > 0 else "J" if x < 0 else "TIE"


def loss(p, side):
    return {"I": (120 - p) ** 2, "J": p * p, "TIE": (p - 60) ** 2 + 3600}[side]


def credit(p, w):
    return 1 if p == 60 or w == "TIE" else 2 * int(result(p - 60) == w)


def domains(known, n):
    # Равенства с наблюдаемыми значениями и по n точек в каждом свободном интервале
    cuts = sorted({F(-1), *known})
    assert cuts[0] >= -1
    nodes = set(cuts)
    for i in range(1, n + 1):
        nodes.add(cuts[-1] + i)
        for a, b in zip(cuts, cuts[1:]):
            nodes.add(a + (b - a) * i / (n + 1))
    return sorted(nodes)


def totals(rows, values):
    h = b = 0
    for i, j, p, q in rows:
        w = result(values[i] - values[j])
        h += loss(p, w)
        b += loss(q, w)
    return h, b


def joint_bounds(day, rows, obs, author, examples):
    missing = sorted(i for i, v in obs.items() if v is None)
    assert len(missing) <= 2 and len(obs) == 16 and len(rows) == 120
    complete = [r for r in rows if r[0] not in missing and r[1] not in missing]
    rest = [r for r in rows if r[0] in missing or r[1] in missing]
    assert len(complete) == int(author["known"]) and len(rest) == int(author["unknown"])
    h0, b0 = totals(complete, obs)
    nodes = domains([v for v in obs.values() if v is not None], len(missing))
    vals = []
    for z in product(nodes, repeat=len(missing)):
        h, b = totals(rest, {**obs, **dict(zip(missing, z))})
        h += h0
        b += b0
        vals.append((b - h, h - 120 * 3600, b - 120 * 3600, z))
    bounds = []
    for col, name in enumerate(("B-H", "H-0.5", "B-0.5")):
        for choose, label in [(min, "LOWER"), (max, "UPPER")]:
            pick = choose(vals, key=lambda v: v[col])
            val = F(pick[col], 120 * D)
            bounds.append(val)
            for i, y in zip(missing, pick[3]):
                examples.append([*day, name, label, i, y, val])
    assert [F(author[t]) for t in ("lower_exact", "upper_exact")] == bounds[:2]
    return bounds


def rights_day(r):
    start = F(r["entry_cents"])
    ratio = F(r["exit_cents"]) / start
    return tuple(
        ratio - 1 + 100 * F(c) / start
        for c in (r["accrued_usd"], r["paid_by_exit_usd"], r["available_at_exit_open_usd"], 0)
    )


def compare():
    forecasts = index(read(ROOT / "shared/forecasts.csv"))
    actual = index(read(ROOT / "shared/outcomes.csv"))
    score = part("astra", "scores")
    order = part("sol_1", "directions")
    cash = part("sol_3", "rights")
    fees = part("sol_4", "thresholds")
    assert len(forecasts) == 4320 and all(
        d.keys() == forecasts.keys() for d in (actual, score, order, cash, fees)
    )
    ref = index(
        read(ROOT.parent / "r80/results/sol_3/output/intervals.csv"), "year signal ordinal security_id"
    )
    dates = part("sol_2", "timeline", DAY)
    timing = part("sol_2", "timing", DAY)
    rates = part("sol_2", "date_scores", DAY)
    official = part("astra", "bounds", DAY)
    assert (
        dates.keys() == timing.keys()
        and rates.keys() == official.keys()
        and len(dates) == 36
        and len(rates) == 33
    )
    count = Counter()
    periods = defaultdict(list)
    values = defaultdict(dict)
    known = defaultdict(list)
    cases = defaultdict(lambda: defaultdict(list))
    for k, f in forecasts.items():
        day = k[:2]
        i, j = k[2:4]
        r = actual[k]
        phase = r["status"]
        count[day, phase] += 1
        assert all(t[k]["status"] == phase for t in [score, order, cash, fees])
        h, b = int(f["h_numerator"]), int(f["b_numerator"])
        assert 0 <= h <= 120 and 0 <= b <= 120
        for model, x in zip(("h", "b"), (h, b)):
            assert order[k][model + "_mean"] == result(F(f[model + "_mean_gap"]))
            assert order[k][model + "_probability"] == result(x - 60)
        if phase == "NO_HORIZON":
            assert not r["exit"] and not dates[day]["available_after"]
            continue
        assert (
            r["exit"] == dates[day]["available_after"] == dates[day]["exit"]
            and r["entry"] == dates[day]["entry"]
        )
        periods[day].append((i, j, h, b))
        for t, field in [(i, "y_i"), (j, "y_j")]:
            val = F(r[field]) if r[field] else None
            assert values[day].setdefault(t, val) == val
        if phase != "CONDITIONAL":
            assert (
                phase == "UNKNOWN"
                and not score[k]["delta"]
                and cash[k]["accrued"] == "UNKNOWN"
                and not fees[k]["after_fee"]
            )
            continue
        w = result(F(r["y_i"]) - F(r["y_j"]))
        assert (
            w
            == r["winner"]
            == score[k]["winner"]
            == order[k]["winner"]
            == cash[k]["accrued"]
            == fees[k]["winner"]
        )
        s1, s2 = loss(h, w), loss(b, w)
        assert all(
            agree(score[k][field], F(x, D))
            for field, x in zip(("h_score", "b_score", "delta"), (s1, s2, s2 - s1))
        )
        known[day].append((s1, s2, credit(h, w), credit(b, w), credit(60 + F(f["b_mean_gap"]), w)))
        a1, a2 = [rights_day(ref[(*day, num, code)]) for num, code in [(i, k[4]), (j, k[5])]]
        assert a1[0] == F(r["y_i"]) and a2[0] == F(r["y_j"])

        def include(label, v):
            cases[label][day].append((int(w != v), loss(b, v) - loss(h, v)))

        for pos, label in enumerate(["accrued", "paid", "available", "price_only"]):
            observed = result(a1[pos] - a2[pos])
            assert cash[k][label] == observed
            include(label, observed)

        def pair_net(a):
            return (1 + a[3]) * F(9997, 10000), a[0] - a[3]

        (x, t), (y, u) = pair_net(a1), pair_net(a2)
        after = x + t - y - u
        assert fees[k]["after_fee"] == result(after)
        for bp in (0, 1, 10, 100):
            m = F(bp, 10000)
            include("common_" + str(bp), result((x - y) * (1 - m) + t - u))
            if after > 0:
                shifted = (x * (1 - m) + t) - (y + u) * (1 + m)
            elif after < 0:
                shifted = (x + t) * (1 + m) - (y * (1 - m) + u)
            else:
                shifted = F(0)
            include("one_" + str(bp), result(shifted))
    assert len(periods) == 33 and sum(map(len, known.values())) == 3752
    days = []
    daily = {}
    extrema = {}
    assignments = []
    for day, t in sorted(dates.items()):
        n, m, o = (count[day, s] for s in ("CONDITIONAL", "UNKNOWN", "NO_HORIZON"))
        assert (n, m, o) == tuple(
            int(t[c]) for c in ("known", "unknown", "no_horizon")
        ) and n + m + o == 120
        if o:
            continue
        row = known[day]
        means = [avg(v) / unit for v, unit in zip(zip(*row), [D, D, 2, 2, 2])]
        assert (
            agree(rates[day]["delta"], means[1] - means[0])
            and agree(rates[day]["h_brier"], means[0])
            and agree(rates[day]["b_brier"], means[1])
        )
        bounds = joint_bounds(day, periods[day], values[day], official[day], assignments)
        extrema[day] = bounds
        daily[day] = means
        days.append([*day, n, m, *map(fmt, means), fmt(means[1] - means[0]), *map(fmt, bounds)])
    cols = "h_score b_score h_credit b_credit b_mean_credit b_minus_h"
    spans = "delta_lo delta_hi h_vs_half_lo h_vs_half_hi b_vs_half_lo b_vs_half_hi"
    write("dates.csv", "year signal known missing " + cols + " " + spans, days)
    write("imputations.csv", "year signal comparison side ordinal assigned_y mean_gap_exact", assignments)
    summary = []
    roll = []
    metrics = part("astra", "metrics", "year weighting")
    directions = part("sol_1", "accuracy", "year panel weighting criterion")
    rights = part("sol_3", "scores", "year scope before after weighting")
    slippage = part("sol_4", "scores", "scope mode shift_bp weight")
    assert all(F(f["h_mean_gap"]) == 0 for f in forecasts.values())
    for year in ("2019", "2020", "2021", "ALL"):
        cohort = [d for d in daily if year == "ALL" or year == d[0]]
        v = [avg(x) for x in zip(*(daily[d] for d in cohort))]
        sums = [avg(x) for x in zip(*(extrema[d] for d in cohort))]
        n = sum(len(known[d]) for d in cohort)
        summary.append(
            [year, len(cohort), n, 120 * len(cohort) - n, *map(fmt, v), fmt(v[1] - v[0]), *map(fmt, sums)]
        )
        for weight, kind in [
            ("DATE", "DATE_EQUAL"),
            ("PAIR", "PAIR_EQUAL"),
            ("COMPLETE", "COMPLETE_DATES"),
        ]:
            sample = [d for d in cohort if weight != "COMPLETE" or len(known[d]) == 120]
            rows = [r for d in sample for r in known[d]]
            ref = metrics[year, weight]
            if weight == "PAIR":
                scores = [avg(col) / unit for col, unit in zip(zip(*rows), [D, D, 2, 2, 2])]
            else:
                scores = [avg(col) for col in zip(*(daily[d] for d in sample))]
            assert int(ref["dates"]) == len(sample) and int(ref["pairs"]) == len(rows)
            assert all(agree(ref[name], value) for name, value in zip(cols.split()[:4], scores))
            for method, value in zip(
                ["H_PROBABILITY", "B_PROBABILITY", "B_MEAN", "H_MEAN"], scores[2:] + [F(1, 2)]
            ):
                item = directions[year, "ALL_SIGNALS", kind, method]
                assert F(item["accuracy_exact"]) == value
        for label, table in sorted(cases.items()):
            num = sum(t[0] for d in cohort for t in table[d])
            gap = avg([avg([x[1] for x in table[d]]) for d in cohort]) / D
            if label == "accrued":
                assert num == 0 and gap == v[1] - v[0]
            elif label in ("price_only", "available", "paid"):
                item = rights[year, "ALL_SIGNALS", "accrued", label, "EQUAL_DATE"]
                assert num == int(item["strict_reversals"]) + int(item["tie_transitions"])
                assert agree(item["brier_b_minus_h_after"], gap)
            else:
                kind, shift = label.split("_")
                item = slippage[year, "ONE_SIDE" if kind == "one" else "COMMON", shift, "DATE_EQUAL"]
                assert int(item["order_changed_vs_no_cost"]) == num and F(item["delta_exact"]) == gap
            roll.append([year, label, n, num, fmt(gap)])
    write("comparison.csv", "year dates known missing " + cols + " " + spans, summary)
    write("sensitivity.csv", "year case pairs changed_vs_accrued b_minus_h", roll)
    for day, t in timing.items():
        prior = [d for d in daily if d[0] == day[0] and d[1] < day[1]]
        matured = [d for d in prior if dates[d]["exit"] < day[1]]
        for k, sub in (("actual", matured), ("early", prior)):
            assert len(sub) == int(t[k + "_dates"])
            if sub:
                assert agree(t[k + "_delta"], avg([daily[d][1] - daily[d][0] for d in sub]))
            else:
                assert t[k + "_delta"] == ""
    print("R89 4320 forecasts, 3752 known, 33 joint intervals, 36 timed signals")


if __name__ == "__main__":
    if not __debug__:
        raise ValueError("Нужны включенные проверки")
    OUT.mkdir()
    compare()
