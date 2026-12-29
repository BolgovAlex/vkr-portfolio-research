"""Статическая выдача прогнозов, без чтения исходов до завершения парных оценок"""

import csv
import hashlib
import math
import struct
import sys
from collections import Counter, defaultdict
from fractions import Fraction as F
from itertools import combinations
from pathlib import Path

HERE = Path(__file__).resolve().parent
OLD = HERE.parent / "r79"
KEY = "year signal i j security_i security_j".split()
METHODS = ["history", "boosted_market"]


def require(condition, error):
    if not condition:
        raise ValueError("STOP " + error)


def read(file):
    with file.open(encoding="utf-8", newline="") as src:
        items = list(csv.DictReader(src))
    require(all(None not in r and None not in r.values() for r in items), file.name)
    return items


def unique(rows, fields):
    d = {tuple(r[v] for v in fields.split()): r for r in rows}
    require(len(d) == len(rows), "duplicate")
    return d


def save(file, cols, rows):
    with file.open("x", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(cols)
        writer.writerows(rows)


def summaries(matrix, expected):
    require(
        len(matrix) == 60
        and all(len(r) == 16 and all(math.isfinite(x) and x >= -1 for x in r) for r in matrix),
        "matrix",
    )
    digest = hashlib.sha256(b"".join(struct.pack("<16d", *row) for row in matrix)).hexdigest()
    require(digest == expected, "order/hash")
    means = [sum(map(F.from_float, col), F(0)) / 60 for col in zip(*matrix, strict=True)]
    out = {}
    for i, j in combinations(range(16), 2):
        wins = sum(r[i] > r[j] for r in matrix)
        draws = sum(r[i] == r[j] for r in matrix)
        out[i + 1, j + 1] = [wins, draws, 2 * wins + draws, means[i] - means[j]]
    return out


def predict():
    active = unique(read(OLD / "shared/active.csv"), "year signal ordinal")
    agenda = sorted(unique(read(OLD / "decision_dates.csv"), "year signal"))
    checks = unique(read(OLD / "shared/matrices.csv"), "year signal method mode")
    require(len(active) == 576 and len(agenda) == 36 and len(checks) == 144, "calendar")
    pairs = []
    for year in ["2019", "2020", "2021"]:
        times = [s for y, s in agenda if y == year]
        require(len(times) == 12, "signals")
        matrices = defaultdict(list)
        for r in read(OLD / "shared" / ("returns_" + year + ".csv")):
            if r["mode"] != "separate":
                continue
            sig, tag = r["signal"], r["method"]
            data = matrices[sig, tag]
            require(sig in times and tag in METHODS and r["scenario"] == str(len(data) + 1), "scenario")
            data.append(tuple(float(r[f"r{i:02d}"]) for i in range(1, 17)))
        require(len(matrices) == 24, "matrices")
        for sig in times:
            ids = [active[year, sig, str(i)]["security_id"] for i in range(1, 17)]
            require(len(set(ids)) == 16, "ambiguous roster")
            h, b = [
                summaries(matrices[sig, tag], checks[year, sig, tag, "separate"]["sha256"])
                for tag in METHODS
            ]
            for (i, j), values in h.items():
                pairs.append([year, sig, i, j, ids[i - 1], ids[j - 1], *values, *b[i, j]])
    require(len(pairs) == 4320, "pairs")
    return pairs


def release(out):
    out.mkdir()
    forecasts = predict()
    save(
        out / "forecasts.csv",
        KEY + "h_wins h_ties h_numerator h_mean_gap b_wins b_ties b_numerator b_mean_gap".split(),
        forecasts,
    )
    obs = unique(read(HERE.parent / "r80/outcomes.csv"), "year signal ordinal")
    require(len(obs) == 576, "outcomes")
    rows = []
    for y, s, i, j, si, sj, *_ in forecasts:
        left, right = (obs[y, s, str(t)] for t in (i, j))
        require((si, sj) == (left["security_id"], right["security_id"]), "ids")
        require(all(left[k] == right[k] for k in ("entry", "exit", "sessions")), "horizon")
        statuses = {left["status"], right["status"]}
        require(statuses <= {"CONDITIONAL", "UNKNOWN", "NO_HORIZON"}, "status")
        if "NO_HORIZON" in statuses:
            require(len(statuses) == 1, "date")
            state = "NO_HORIZON"
        else:
            state = "UNKNOWN" if "UNKNOWN" in statuses else "CONDITIONAL"
        for a in (left, right):
            require((a["status"] == "CONDITIONAL") == bool(a["outcome"]), "missing")
        label = ""
        if state == "CONDITIONAL":
            diff = F(left["outcome"]) - F(right["outcome"])
            label = "I" if diff > 0 else "J" if diff < 0 else "TIE"
        rows.append(
            [
                y,
                s,
                i,
                j,
                si,
                sj,
                left["entry"],
                left["exit"],
                left["sessions"],
                left["outcome"],
                right["outcome"],
                state,
                label,
            ]
        )
    save(out / "outcomes.csv", KEY + "entry exit sessions y_i y_j status winner".split(), rows)
    print("R89", len(rows), dict(Counter(r[-2] for r in rows)))


if __name__ == "__main__":
    release(Path(sys.argv[1]))
