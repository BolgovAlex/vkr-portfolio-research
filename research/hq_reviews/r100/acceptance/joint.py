"""Общая сверка пяти расчетов без обращения к движку портфеля"""

import csv
import math
import sys
from collections import defaultdict
from fractions import Fraction as Q
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
P = ["B-M", "B-H", "H-M"]
D = 10_000
MODELS = "HBM"


def check(valid, key):
    if not valid:
        raise ValueError(f"STOP {key}")


def read(role, name, key, size):
    src = ROOT / "results" / role / "output" if role else ROOT / "shared"
    data = {}
    with (src / f"{name}.csv").open(encoding="utf-8") as file:
        for row in csv.DictReader(file):
            k = tuple(row[c] for c in key.split())
            check(k not in data and None not in row and None not in row.values(), (role, name, k))
            data[k] = row
    check(len(data) == size, (role, name, len(data)))
    return data


def same(row, **expected):
    for k, q in expected.items():
        check((row[k] == q if isinstance(q, str) else Q(row[k]) == q), (k, row[k], q))


def mdd(path):
    peak = 0
    worst = Q(0)
    for v in path:
        peak = max(peak, v)
        worst = max(worst, 1 - Q(v, peak))
    return worst


def testval(v, lim):
    return "PASS" if v <= lim else "FAIL"


def main(dst):
    key = "year model b f"
    end = read("", "end", key, 270)
    daily = defaultdict(list)
    for (y, m, d), row in sorted(read("", "days", "year model date", 2280).items()):
        v = int(row["nav_micro"])
        check(v == sum(int(row[k + "_micro"]) for k in ("cash", "rights", "sales", "stocks")), (y, m, d))
        daily[y, m].append((v, int(row["stocks_micro"])))
    stages = read("sol_3", "stages", key, 270)
    dd = read("sol_2", "drawdown", key, 270)
    gaps = read("astra", "gaps", "year pair b f", 270)
    roots = read("astra", "roots", "year pair target", 27)
    pairs = read("sol_2", "pairs", "year pair b f", 270)
    months = read("", "months", "year model month", 108)
    close = read("sol_4", "close", "year model month b f", 3240)
    bridge = read("sol_4", "bridge", "year model", 9)
    claims = read("sol_3", "claims", "year month pair", 108)
    turn = read("", "turnover", "year model month", 108)
    totals = read("sol_1", "turnover", "year model b", 45)
    limits = read("sol_1", "limits", "year pair b", 45)
    results = []
    for y in ("2019", "2020", "2021"):
        for month in map(str, range(1, 13)):
            for pair in P:

                def amount(m):
                    x = close[y, m, month, "10", "3"]
                    v = Q(x["value_micro"])
                    return v - int(x["rights_micro"]), v

                u, w = amount(pair[0]), amount(pair[-1])
                lo, hi = sorted([u[0] - w[0], u[1] - w[1]])
                same(
                    claims[y, month, pair],
                    low_micro=lo,
                    high_micro=hi,
                    gap_v0_micro=u[0] - w[0],
                    gap_v1_micro=u[1] - w[1],
                )
        for model in MODELS:
            history = daily[y, model]
            V, S = history[-1]
            original = mdd(v for v, s in history)
            first, rest = 0, 0
            error = Q(1)
            for month in map(str, range(1, 13)):
                r = turn[y, model, month]
                step = Q(int(r["gross_micro"]), int(r["proxy_micro"]))
                if month == "1":
                    first = step
                else:
                    rest += step
                t = months[y, model, month]
                v, s = int(t["nav_micro"]), int(t["stocks_micro"])
                w = Q(close[y, model, month, "10", "3"]["value_micro"])
                if month != "12":
                    error *= w / v
            once = Q(close[y, model, "12", "10", "3"]["value_micro"])
            same(
                bridge[y, model],
                error_ratio_q=error,
                once_value_micro=once,
                repeated_value_micro=once * error,
            )
            for b in ("0", "10", "50", "100", "500"):
                add = Q(S * (D - int(b)), D * V)
                same(
                    totals[y, model, b],
                    total=first + rest + add,
                    total_low=first + rest * Q(10, 11) + add,
                    total_high=first + rest * Q(10, 9) + add,
                    addition=add,
                    strict_status="UNKNOWN",
                )
                for f in ("0", "3", "5", "10", "25", "50"):
                    k = (y, model, b, f)
                    z = 1 - Q((D - int(b)) * (D - int(f)), D**2)
                    value = V - S * z
                    same(end[k], value_micro=value, nav_micro=V, stocks_micro=S)
                    same(
                        stages[k],
                        cash_micro=int(end[k]["cash_micro"]),
                        after_sales_micro=value - int(end[k]["rights_micro"]),
                        value_micro=value,
                        actual_spendable_status="UNKNOWN",
                    )
                    draw = max(original, 1 - value / max(v for v, s in history))
                    alt = mdd(v - s * z for v, s in history)
                    same(
                        dd[k],
                        original=original,
                        once=draw,
                        series=alt,
                        exit_value_micro=value,
                        spendable_cash_status="UNKNOWN",
                    )
                    for month in map(str, range(1, 13)):
                        row = months[y, model, month]
                        s = int(row["stocks_micro"])
                        slip = Q(s * int(b), D)
                        fee = Q((s - slip) * int(f), D)
                        same(
                            close[y, model, month, b, f],
                            value_micro=int(row["nav_micro"]) - s * z,
                            slip_micro=slip,
                            fee_micro=fee,
                            overstatement_micro=slip * int(f) / D,
                            actual_spendable_cash="UNKNOWN",
                        )
            results.append(
                [y, model, V, S, V - once, once, original, Q(dd[y, model, "10", "3"]["once"]), error]
            )
        for pair in P:
            l, r = pair.split("-")
            for label, ratio in (("LEFT", Q(201, 200)), ("RIGHT", Q(200, 201)), ("EQUAL", Q(1))):
                v, s = daily[y, l][-1]
                v2, s2 = daily[y, r][-1]
                root = (v - ratio * v2) / (s - ratio * s2)
                if 0 <= root <= 1:
                    same(roots[y, pair, label], z=root, status="ROOT")
                else:
                    same(roots[y, pair, label], z="", status="NONE", reason="OUTSIDE_UNIT")
            for (yr, p, b, f), g in gaps.items():
                if yr != y or pair != p:
                    continue
                q, t = (Q(end[y, m, b, f]["value_micro"]) for m in (l, r))
                band = "LEFT" if q * 200 >= 201 * t else "RIGHT" if t * 200 >= 201 * q else "SMALL"
                same(g, difference_micro=q - t, band=band)
                check(abs(float(g["log_bp"]) - D * math.log(q / t)) < 1e-6, (y, p, b, f))
                for phase in ("original", "once"):
                    diff = Q(dd[y, l, b, f][phase]) - Q(dd[y, r, b, f][phase])
                    same(
                        pairs[y, p, b, f],
                        **{phase + "_gap": diff, phase + "_test": testval(diff, Q(1, 20))},
                    )
                a, c = totals[y, l, b], totals[y, r, b]
                gap = Q(a["total"]) - Q(c["total"])
                low = Q(a["total_low"]) - Q(c["total_high"])
                high = Q(a["total_high"]) - Q(c["total_low"])
                bound = "FAIL_ALL" if low > Q(1, 4) else "PASS_ALL" if high <= Q(1, 4) else "MIXED"
                same(
                    limits[y, p, b],
                    gap=gap,
                    low=low,
                    high=high,
                    proxy_test=testval(gap, Q(1, 4)),
                    strict_status="UNKNOWN",
                    range_test=bound,
                )
    dst.mkdir()
    with (dst / "summary.csv").open("w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow(
            "year model nav_micro stocks_micro exit_loss_micro value_micro original_mdd once_mdd repeated_to_once".split()
        )
        writer.writerows(results)
    print("R100 OK 270 конечных оценок, 3240 месячных, 108 пар прав, 45 границ оборота")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
