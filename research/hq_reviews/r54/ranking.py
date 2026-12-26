"""Вклад пар акций в разность результатов первого полного удержания."""
from collections import Counter
import csv
from fractions import Fraction as F
from itertools import combinations
import json
from pathlib import Path
import sys

HQ = Path(__file__).resolve().parents[1]
SCOPE = "PREFIX_R25_R33"


def require(ok, *where):
    if not ok:
        raise ValueError(("STOP", *where))


def read(name, *fields):
    rows = {}
    with (HQ / "r53" / "inputs" / (name + ".csv")).open(encoding="utf-8", newline="") as src:
        for x in csv.DictReader(src):
            key = tuple(x[k] for k in fields)
            require(key not in rows and x["scope"] == SCOPE, name, key)
            rows[key] = x
    return rows


def write(folder, name, rows):
    with (folder / (name + ".csv")).open("x", encoding="utf-8", newline="") as dst:
        table = csv.DictWriter(dst, list(rows[0]), lineterminator="\n")
        table.writeheader()
        table.writerows(rows)


def sign(x):
    return int(x > 0) - int(x < 0)


def run(folder):
    data = read("assets", "security_id")
    portfolio = read("portfolio", "model", "security_id")
    src = HQ / "r21/market/2019-12-31/forecast.json"
    forecasts = json.loads(src.read_bytes())
    ids = forecasts["ids"]
    n = len(ids)
    require(forecasts["signal"] == "2019-12-31" and n == len(set(ids)) == len(data) == 16,
            "signal")
    require(len(portfolio) == 3 * n, "holdings")
    asset, returns, costs = {}, {"y": {}, "p": {}}, Counter()
    for i, k in enumerate(ids):
        row = data[k,]
        require(int(row["index0"]) == i, k)
        start = 10000 * int(row["entry_cents"])
        end = 10000 * int(row["end_cents"])
        right = int(row["amount_micro"]) if "2020-01-02" < row["ex"] <= "2020-02-03" else 0
        returns["p"][k] = F(end - start, start)
        returns["y"][k] = F(end - start + right, start)
        for m in "HBM":
            asset[m, k] = start * int(portfolio[m, k]["shares"])
            costs[m] += int(portfolio[m, k]["fee_micro"])
    pairs, totals = [], []
    for fc, col in (("HIST", "history"), ("ML", "boosted_market")):
        q = dict(zip(ids, (F(r[1]) for r in forecasts["forecasts"][col]), strict=True))
        for basis, r in returns.items():
            for a, b in ("BH", "HM", "BM"):
                z = {k: asset[a, k] - asset[b, k] for k in ids}
                details = dict(pair=a + "-" + b, forecast=fc, basis=basis, scope=SCOPE)
                tally, values = Counter(), Counter()
                for k, l in combinations(ids, 2):
                    tilting = sign((z[k] - z[l]) * (q[k] - q[l]))
                    direction = sign((q[k] - q[l]) * (r[k] - r[l]))
                    group = {1: "same", -1: "reverse", 0: "tie"}[direction]
                    term = (z[k] - z[l]) * (r[k] - r[l]) / n
                    tally[group] += 1
                    values[group] += term
                    pairs.append(dict(details, i=data[k,]["symbol"], j=data[l,]["symbol"],
                                      median_sign=sign(q[k] - q[l]), realized_sign=sign(r[k] - r[l]),
                                      exposure_diff_micro=z[k] - z[l], tilt_vs_median=tilting,
                                      group=group, term_micro=term))
                scale = sum(z.values()) * sum(r.values()) / n
                diff = sum(z[k] * r[k] for k in ids)
                require(sum(tally.values()) == 120 and scale + sum(values.values()) == diff,
                        fc, basis, a, b)
                fee = costs[a] - costs[b]
                totals.append(dict(details, same=tally["same"], reverse=tally["reverse"],
                                   tie=tally["tie"], same_micro=values["same"],
                                   reverse_micro=values["reverse"], tie_micro=values["tie"],
                                   mix_micro=sum(values.values()), size_micro=scale,
                                   fee_diff_micro=fee, net_micro=diff - fee))
    folder.mkdir()
    write(folder, "ranking", totals)
    write(folder, "issue_pairs", pairs)


if __name__ == "__main__":
    run(Path(sys.argv[1]))
