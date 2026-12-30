"""Первая стадия R112. Предсказания без чтения целевых исходов."""

import hashlib
import importlib.util
import sys
from collections import defaultdict
from itertools import combinations
from math import fsum, isfinite
from pathlib import Path

P = Path(__file__).resolve().parent
OLD = P.parent / "r111"
ROOT = P.parents[2]
SPEC = importlib.util.spec_from_file_location("r111_frame", OLD / "frame.py")
old = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(old)
need, read, save = old.need, old.read, old.save
KS = (3, 6, 12)


def check(name):
    for line in (P / name).read_text().splitlines():
        sha, path = line.split("  ", 1)
        need(hashlib.sha256((ROOT / path).read_bytes()).hexdigest() == sha, path)


def predict(cols):
    n = len(cols[0])
    need(
        n == 60
        and len(cols) >= 2
        and all(len(c) == n and all(map(isfinite, c)) for c in cols),
        "matrix",
    )
    ordered = [sorted(c) for c in cols]
    shifted = [c[7 * j % n :] + c[: 7 * j % n] for j, c in enumerate(cols)]
    variants = {"SYNC": cols, "SHIFT": shifted, "SORT": ordered}
    limits = {(j, k): c[k - 1] for j, c in enumerate(ordered) for k in KS}
    hits = {}
    for mode, values in variants.items():
        for j, c in enumerate(values):
            for k in KS:
                hit = sum(1 << s for s, v in enumerate(c) if v <= limits[j, k])
                hits[mode, j, k] = hit
    counts = {(j, k): hits["SYNC", j, k].bit_count() for j, k in limits}
    pairs = []
    dispersion = []
    for i, j in combinations(range(len(cols)), 2):
        for k in KS:
            scores = {
                m: 60 * (hits[m, i, k] & hits[m, j, k]).bit_count() for m in variants
            }
            pairs.append(
                {"k": k, "i": i, "j": j, **scores, "IND": counts[i, k] * counts[j, k]}
            )
        spread = {
            m: fsum(abs(x - y) for x, y in zip(c[i], c[j], strict=True)) / n
            for m, c in variants.items()
        }
        spread["IND"] = fsum(abs(x - y) for x in cols[i] for y in cols[j]) / (n * n)
        dispersion.append({"i": i, "j": j, **spread})
    return limits, counts, pairs, dispersion


def build(dest):
    check("inputs.sha256")
    slots = defaultdict(list)
    for r in read(OLD / "frame/members.csv"):
        key = int(r["t"]), r["group"]
        need(int(r["slot"]) == len(slots[key]), key)
        slots[key].append(r["key"])
    dates = {
        int(r["t"]): r
        for r in read(OLD / "frame/calendar.csv")
        if r["status"] == "READY"
    }
    matrices = defaultdict(list)
    for r in read(OLD / "shared/matrix.csv.gz"):
        t, g = int(r["t"]), r["group"]
        rows = matrices[t, g]
        need(int(r["s"]) == t - 61 + len(rows), t)
        rows.append([float(r[f"x{j}"]) for j in range(16)])
    need(
        matrices.keys()
        == slots.keys()
        == {(t, g) for t in range(425, 600) for g in ("FIRST", "LAST")},
        "panel",
    )
    thresholds, forecasts, spreads = [], [], []
    common = {}
    for (t, g), keys in slots.items():
        need(len(keys) == len(set(keys)) == 16, (t, g))
        tag = {"t": t, "group": g}
        limits, counts, pairs, dispersion = predict(
            [list(c) for c in zip(*matrices[t, g], strict=True)]
        )
        for (j, k), limit in limits.items():
            key = keys[j]
            need(
                common.setdefault((t, key, k), (limit, counts[j, k]))
                == (limit, counts[j, k]),
                "overlap",
            )
            thresholds.append(
                {
                    **tag,
                    "slot": j,
                    "key": key,
                    "signal": dates[t]["signal"],
                    "cutoff": dates[t]["cutoff"],
                    "k": k,
                    "threshold": limit,
                    "hits": counts[j, k],
                }
            )
        forecasts.extend({**tag, **row} for row in pairs)
        spreads.extend({**tag, **row} for row in dispersion)
    need(len(common) == 5591 * 3, "unique")
    dest.mkdir()
    save(dest / "thresholds.csv.gz", thresholds)
    save(dest / "pairs.csv.gz", forecasts)
    save(dest / "spread.csv.gz", spreads)
    print("LOCK", len(thresholds), len(forecasts), len(spreads))


if __name__ == "__main__":
    build(Path(sys.argv[1]))
