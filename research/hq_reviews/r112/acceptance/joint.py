"""Сверка прогноза по истории и отдельного расчета на следующем наблюдении."""

import csv
import gzip
import importlib.util
import json
import math
import shutil
import sys
import tempfile
from collections import Counter, defaultdict
from datetime import UTC, date, datetime, time
from itertools import combinations, product
from pathlib import Path
from zoneinfo import ZoneInfo

P = Path(__file__).resolve().parents[1]
ROOT = P.parents[2]
D = 3600
MODES = ("SYNC", "IND", "SHIFT", "SORT")
PAIRS = list(combinations(range(16), 2))


def load(role, name):
    spec = importlib.util.spec_from_file_location(
        name, P / "results" / role / f"{name}.py"
    )
    obj = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(obj)
    return obj


brier = load("astra", "brier")
dispersion = load("sol_1", "dispersion")
app = load("sol_2", "lookup")
coverage = load("sol_3", "coverage")
calibration = load("sol_4", "calibration")


def require(ok, where):
    if not ok:
        raise ValueError(f"STOP {where}")


def close(x, y):
    require(math.isclose(float(x), float(y), abs_tol=1e-14, rel_tol=1e-11), (x, y))


def rows(path):
    with (gzip.open if path.endswith(".gz") else open)(
        P / path, "rt", encoding="utf-8", newline=""
    ) as src:
        yield from csv.DictReader(src)


def index(path, fields):
    data = {}
    for row in rows(path):
        key = tuple(
            int(row[k]) if k in ("t", "k", "slot", "i", "j") else row[k]
            for k in fields.split()
        )
        require(key not in data, (path, key))
        data[key] = row
    return data


def contrasts(p, q, bits):
    # Прямые квадраты на каждом полном назначении, без разложения по коэффициентам
    scores = []
    partial = 0
    known = 0
    absent = [i for i, v in enumerate(bits) if v is None]
    for fill in product((0, 1), repeat=len(absent)):
        full = bits.copy()
        for i, v in zip(absent, fill, strict=True):
            full[i] = v
        total = 0
        for (i, j), a, b in zip(combinations(range(len(bits)), 2), p, q, strict=True):
            z = D * full[i] * full[j]
            term = (a - z) ** 2 - (b - z) ** 2
            total += term
            if not scores and bits[i] is not None and bits[j] is not None:
                partial += term
                known += 1
        scores.append((total, full))
    low, u = min(scores)
    high, v = min(scores, key=lambda item: (-item[0], item[1]))
    return (low, high, u, v), known, partial


def source():
    dates = {
        r["signal_date"][:7]: r["signal_date"]
        for r in rows("../r101/reference/cohorts.csv")
    }
    obs = index("shared/outcomes.csv", "t key")
    paths = index("../r111/shared/paths.csv", "t key")
    events = defaultdict(list)
    for r in rows("../r111/shared/events.csv"):
        events[int(r["t"]), r["key"]].append(r)
    ref = index("results/sol_3/output/coverage.csv", "t key")
    require(set(events) <= set(paths) <= set(obs) == set(ref), "keys")
    table = Counter()
    values = {}
    for key, r in obs.items():
        t = key[0]
        stamp = dates[f"{1972 + t // 12:04d}-{t % 12 + 1:02d}"]
        require(stamp == r["end_expected"], (key, "calendar"))
        known, status, n, c, b = coverage.combine(
            r["state"], paths.get(key), events[key]
        )
        row = ref[key]
        require(
            row["path"] == status
            and (int(known), n, c, b)
            == tuple(
                int(row[f])
                for f in ("known", "events", "cash_failure", "basis_failure")
            ),
            key,
        )
        table[status + ("_known" if known else "_unknown")] += 1
        values[key] = None
        if known:
            end = datetime.combine(
                date.fromisoformat(stamp), time(16), tzinfo=ZoneInfo("America/New_York")
            )
            value = float(r["value"])
            require(
                r["source"]
                in ("observed_archive_proxy", "observed_saved_snapshot_proxy")
                and r["end"] == stamp
                and end
                < datetime.fromisoformat(r["available"])
                < datetime(2022, 1, 1, tzinfo=UTC)
                and math.isfinite(value),
                key,
            )
            values[key] = value
        else:
            require(r["value"] == "", key)
    return values, table


def isolated(request):
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        dest = base / P.relative_to(ROOT) / "frame"
        dest.parent.mkdir(parents=True)
        shutil.copytree(P / "frame", dest)
        before = app.lookup(base, *request)
    after = app.lookup(ROOT, *request, evaluate=True)
    require(
        before == {k: v for k, v in after.items() if k != "result"}
        and "result" not in before,
        "isolation",
    )
    return {"before": before, "after": after["result"]}


def join():
    first = isolated((425, "FIRST", 6, 0, 1))
    require(first["after"]["pair"] == 0, "first")
    values, table = source()
    labels = index("frame/thresholds.csv.gz", "t group k slot")
    pairs = index("frame/pairs.csv.gz", "t group k i j")
    spreads = index("frame/spread.csv.gz", "t group i j")
    losses = index("results/astra/output/bounds.csv", "t group k other")
    scores = index("results/sol_1/output/scores.csv", "t group mode")
    checks = index("results/sol_2/output/examples.csv", "t group")
    frequencies = index("results/sol_4/output/frequency.csv", "t group k")
    witness = None
    seen = set()
    report = []
    for t, g in product(range(425, 600), ("FIRST", "LAST")):
        keys = [labels[t, g, 6, j]["key"] for j in range(16)]
        require(len(set(keys)) == 16, (t, g))
        seen.update((t, name) for name in keys)
        x = [values[t, k] for k in keys]
        if None in x and witness is None:
            i, j = sorted(
                [x.index(None), next(l for l, v in enumerate(x) if v is not None)]
            )
            witness = isolated((t, g, 6, i, j))
            require(
                witness["after"]["absolute"] is None
                and witness["after"]["pair"] is None,
                (t, g),
            )
        actual = [
            abs(x[i] - x[j]) if x[i] is not None and x[j] is not None else None
            for i, j in PAIRS
        ]
        spread = [spreads.pop((t, g, i, j)) for i, j in PAIRS]
        sse = {}
        for mode in MODES:
            estimate = [float(s[mode]) for s in spread]
            n, err, pr, ac = dispersion.score(estimate, x)
            ref = scores.pop((t, g, mode))
            require(
                n == int(ref["known_pairs"]) == sum(v is not None for v in actual),
                (t, g, mode),
            )
            for val, k in ((err, "sse"), (pr, "pred_sum"), (ac, "actual_sum")):
                close(val, ref[k])
            close(
                err,
                math.fsum(
                    (v - u) ** 2
                    for v, u in zip(actual, estimate, strict=True)
                    if v is not None
                ),
            )
            sse[mode] = err
        for k in (3, 6, 12):
            tag = (t, g, k)
            thresholds = [labels.pop((*tag, j)) for j in range(16)]
            require(keys == [r["key"] for r in thresholds], tag)
            bits = [
                None if v is None else int(v <= float(l["threshold"]))
                for v, l in zip(x, thresholds, strict=True)
            ]
            freq = calibration.counts(bits)
            ref = frequencies.pop(tag)
            require(
                freq
                == tuple(
                    int(ref[k])
                    for k in (
                        "known",
                        "hit",
                        "known_pairs",
                        "joint",
                        "min_joint",
                        "max_joint",
                    )
                ),
                tag,
            )
            known, hits, joint_n, joint, min_joint, max_joint = freq
            require(
                known == 16 - bits.count(None)
                and hits == bits.count(1)
                and joint_n == n
                and math.comb(hits, 2) == joint == min_joint
                and max_joint == math.comb(hits + 16 - known, 2),
                tag,
            )
            records = [pairs.pop((*tag, i, j)) for i, j in PAIRS]
            p = {m: [int(r[m]) for r in records] for m in MODES}
            require(
                p["IND"]
                == [
                    int(thresholds[i]["hits"]) * int(thresholds[j]["hits"])
                    for i, j in PAIRS
                ],
                tag,
            )
            if k == 6:
                ex = checks.pop((t, g))
                require(
                    (int(ex["i"]), int(ex["j"]), int(ex["known_pairs"])) == (0, 1, n),
                    tag,
                )
                close(ex["sync"], p["SYNC"][0] / D)
                close(ex["ind"], p["IND"][0] / D)
                if actual[0] is None:
                    require(not ex["pair"] and not ex["absolute"], tag)
                else:
                    require(int(ex["pair"]) == bits[0] * bits[1], tag)
                    close(ex["absolute"], actual[0])
            for mode in MODES[1:]:
                result = brier.bounds(p["SYNC"], p[mode], bits)
                ref = losses.pop((*tag, mode))
                expected, count, partial = contrasts(p["SYNC"], p[mode], bits)
                require(
                    result == expected
                    and count == int(ref["known_pairs"]) == n
                    and partial == int(ref["known_delta"]),
                    tag,
                )
                lo, hi, u, v = result
                require(
                    (lo, hi) == (int(ref["lo"]), int(ref["hi"]))
                    and ("".join(map(str, u)), "".join(map(str, v)))
                    == (ref["arglo"], ref["arghi"]),
                    tag,
                )
                report.append(
                    {
                        "t": t,
                        "group": g,
                        "k": k,
                        "other": mode,
                        "known_pairs": n,
                        "joint": joint,
                        "max_joint": max_joint,
                        "sync_sum": sum(p["SYNC"]),
                        "known_delta": partial,
                        "lo": lo,
                        "hi": hi,
                        "sse_sync": sse["SYNC"],
                        "sse_other": sse[mode],
                    }
                )
    require(
        seen == set(values)
        and not any((labels, pairs, spreads, losses, scores, checks, frequencies)),
        "unmatched",
    )
    return report, {"first": first, "missing": witness, "coverage": table}


def summarize(data):
    for g, k, other in product(("FIRST", "LAST"), (3, 6, 12), MODES[1:]):
        sub = [r for r in data if (r["group"], r["k"], r["other"]) == (g, k, other)]
        total = len(sub) * 120
        count = sum(r["known_pairs"] for r in sub)
        lo, hi = (sum(r[f] for r in sub) for f in ("lo", "hi"))
        omitted_hi = max(sub, key=lambda r: hi - r["hi"])
        yield {
            "group": g,
            "k": k,
            "other": other,
            "count": count,
            "known_joint": sum(r["joint"] for r in sub),
            "possible_joint": sum(r["max_joint"] for r in sub),
            "p_sync": sum(r["sync_sum"] for r in sub) / (D * total),
            "known_delta": sum(r["known_delta"] for r in sub) / (D**2 * count),
            "lower": lo / (D**2 * total),
            "upper": hi / (D**2 * total),
            "omit_t": omitted_hi["t"],
            "max_upper_after_omission": (hi - omitted_hi["hi"])
            / (D**2 * (total - 120)),
            "mse_sync": math.fsum(r["sse_sync"] for r in sub) / count,
            "mse_other": math.fsum(r["sse_other"] for r in sub) / count,
        }


def main(out):
    data, examples = join()
    out.mkdir()
    for name, rows_ in (("contrasts", data), ("summary", list(summarize(data)))):
        with (out / (name + ".csv")).open("w", encoding="utf-8", newline="") as dst:
            writer = csv.DictWriter(dst, fieldnames=list(rows_[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows_)
    (out / "example.json").write_text(
        json.dumps(examples, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]))
