"""Проверка двух внешних оценок без определения целевых весов"""

import json
import sys
from collections import Counter
from fractions import Fraction as F
from pathlib import Path

HQ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(HQ / "r66/results/astra"))
from kelly.scenarios import matrices

FEE = F(3, 10000)
K = FEE / (1 - FEE * F(4, 5))
MARGIN = K / (1 - K / 10)
TICK = F(1, 10**40)


def need(ok, *key):
    if not ok:
        raise ValueError(key)


def pair(values):
    top = sorted([max(0, r) for r in values], reverse=True)
    return F(sum(top[:8]), 10), F(4 * top[0], 5)


def calc(rows, model):
    # Все 960 двоичных дробей точно переводятся на единую целую шкалу
    scale = max(r.as_integer_ratio()[1] for row in rows for r in row)
    y = [[int(v * scale) for v in row] for row in rows]
    need(min(map(min, y)) >= -scale and (1 - F(14, 5) * FEE) / 5 > F(1, 10**9), "gross")
    sums = list(map(sum, zip(*y, strict=True)))
    for i, x in enumerate(zip(*y, strict=True)):
        rest = [r[:i] + r[i + 1 :] for r in y]
        if model != "M":
            correction = [F(), F()]
            for v, others in zip(x, rest, strict=True):
                # Сверка на целых числах избегает округления около нуля
                low = v >= 0
                factors = pair([-w for w in others] if low else others)
                for j, amount in enumerate(factors):
                    denominator = scale - amount if low else scale + amount
                    need(denominator > 0, "denominator")
                    correction[j] += F(v, denominator)
            yield [MARGIN + z / 60 for z in correction]
        else:
            av = [F(s, 60 * scale) for j, s in enumerate(sums) if j != i]
            opposite = [
                F(sums[i] * sums[j] - 60 * sum(u * v for u, v in zip(x, col, strict=True)), 3600 * scale**2)
                for j, col in enumerate(zip(*y, strict=True))
                if j != i
            ]
            mean_pos, mean_neg = pair(av), pair([-v for v in av])
            covariance = pair(opposite)
            variance = [F(), F()]
            for line in rest:
                pos, neg = pair(line), pair([-v for v in line])
                for j in (0, 1):
                    variance[j] += max(pos[j], neg[j]) ** 2 / (60 * scale**2)
            yield [
                F(sums[i], 60 * scale)
                + 3 * covariance[j]
                + K * (1 + max(mean_pos[j], mean_neg[j]) + 3 * variance[j])
                for j in (0, 1)
            ]


def audit(rows, rosters):
    fields = ("year", "signal", "model", "security_id", "variant")
    index = {tuple(r[k] for k in fields): r for r in rows}
    need(len(index) == len(rows) == 2304, "duplicates")
    summary, strict = [], set()
    for year in ("2019", "2021"):
        snapshots = json.loads((HQ / f"r81/shared/signals_{year}.json").read_bytes())
        need(len(snapshots) == 12, year)
        totals = Counter()
        for signal, docs in snapshots.items():
            for model in "HBM":
                source = docs["boosted_market" if model == "B" else "history"]
                doc = source["forecast"]
                need(doc["ids"] == rosters[year, signal], signal, model)
                mat = matrices(("H" if model == "M" else model, signal), doc)
                controls = {k: list(calc(v["rows"], model)) for k, v in mat.items()}
                for i, code in enumerate(doc["ids"]):
                    limits = []
                    for j, variant in enumerate(("BOX", "TOTAL")):
                        key = year, signal, model, code, variant
                        r = index.pop(key)
                        need(int(r["ordinal"]) == i + 1, key)
                        for mode in ("once", "separate"):
                            need(
                                source["matrix_sha256"][mode] == mat[mode]["sha256"] == r[mode + "_sha256"],
                                key,
                                mode,
                            )
                            delta = F(r["upper_" + mode]) - controls[mode][i][j]
                            need(0 <= delta < TICK if model != "M" else delta == 0, key, mode, "round")
                        upper = F(r["upper"])
                        limits.append(upper)
                        need(upper == max(F(r["upper_once"]), F(r["upper_separate"])), key, "upper")
                        need(r["status"] == ("STRICT" if upper < 0 else "UNKNOWN"), key, "status")
                        if upper < 0:
                            totals[model, variant] += 1
                            if j == 0:
                                strict.add(key[:4])
                    need(limits[0] <= limits[1], key, "box")
                    totals[model, "tighter"] += int(limits[0] < limits[1])
        for model in "HBM":
            summary.append(
                {
                    "year": year,
                    "model": model,
                    "columns": 192,
                    "total_strict": totals[model, "TOTAL"],
                    "box_strict": totals[model, "BOX"],
                    "lower_upper": totals[model, "tighter"],
                }
            )
    need(not index, "extra bounds")
    return summary, strict
