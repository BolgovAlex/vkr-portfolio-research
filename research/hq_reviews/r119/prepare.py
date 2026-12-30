"""Выпустить обезличенные численности по двум раздельным слоям R119"""

import csv
import hashlib
import importlib.util
import json
import sys
from bisect import bisect_right
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("extract119", HERE / "extract.py")
e = importlib.util.module_from_spec(spec)
spec.loader.exec_module(e)
need = e.need


def emit(dest, name, fields, table):
    with (dest / (name + ".csv")).open("x", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(fields.split())
        writer.writerows(table)


def load_layer(path):
    with np.load(path, allow_pickle=False) as data:
        return {k: data[k] for k in data.files}


def observation(times, month, horizon, last):
    j = bisect_right(times, month)
    if j < len(times) and times[j] - month <= horizon:
        return str(times[j] - month)
    return "NO" if month + horizon <= last else "CENSORED"


def bounds(t, years):
    first = max(600 - 12 * years, 70)
    return max(0, min(t + 61, 599) - max(t + 2, first) + 1)


def membership(t, years, band):
    w = bounds(t, years)
    p60 = int(band == "60" and t >= max(600 - 12 * years, 60))
    shared = int(p60 and t >= 70)
    return (int(w > 0), w, p60, shared, int(w > 0 and p60))


def history(folder):
    full = defaultdict(list)
    quote = defaultdict(list)
    prior = defaultdict(list)
    months = []
    cells = Counter()
    gaps = []
    known = e.rows(e.HQ / "r118/shared/wide.csv")
    labels = e.rows(e.HQ / "r114/shared/labels.csv")
    public = {
        (r["month"], r["group"]): r for r in e.rows(e.HQ / "r114/shared/outcomes.csv")
    }
    for t, m in enumerate(e.MONTHS):
        row = known[t]
        f = load_layer(folder / "signals" / (m + ".npz"))
        k, run = f["key"], f["run"]
        # Состав до раскрытия текущего результата
        for test, store in ((9, prior), (60, full)):
            for i in k[run >= test].tolist():
                store[i].append(t - 1)
        p = load_layer(folder / "outcomes" / (m + ".npz"))
        e.control(t, f, p, row, labels[t], public)
        x = e.align(f, p)
        for i in p["key"][p["price"] == 1].tolist():
            quote[i].append(t)
        counts = [m, row["signal"], row["end"]]
        for h in (0, 9, 60):
            use = run >= h
            counts.extend(
                [
                    int(use.sum()),
                    int(x["strict"][use].sum()),
                    int(x["quoted"][use].sum()),
                ]
                if t >= h
                else ["UNKNOWN"] * 3
            )
        months.append(counts)
        for z in np.flatnonzero(~x["strict"]):
            i = int(k[z])
            band = "60" if run[z] >= 60 else "9" if run[z] >= 9 else "short"
            price = e.PRICE[x["price"][z]]
            ret = e.RET[x["ret"][z]]
            q = int(x["quoted"][z])
            cells[m, band, price, ret, q] += 1
            if band != "short":
                gaps.append((t, i, band, price, q))
    return months, cells, gaps, {"p9": prior, "p60": full, "price": quote}


def aggregate(gaps, calendar):
    horizons = {"p9": (12, 60), "p60": (60, 120), "price": (1, 3, 12)}
    returns = Counter()
    hist = Counter()
    for years in (25, 35, 40, 50):
        seen = {s: defaultdict(lambda: [0] * 5) for s in ("P", "Q")}
        for t, i, band, price, q in gaps:
            amounts = membership(t, years, band)
            study, _weight, now, common, _ = amounts
            if not (study or now):
                continue
            for case, z in seen.items():
                if case == "P" or not q:
                    z[i] = [a + b for a, b in zip(z[i], amounts, strict=True)]
            for task, n in (("train", study), ("current", now), ("common", common)):
                if not n:
                    continue
                for target in ("price", "p9" if task == "train" else "p60"):
                    last = 599 if target == "price" else 598
                    for h in horizons[target]:
                        time = observation(calendar[target].get(i, []), t, h, last)
                        if target != "price" and time.isdigit():
                            need(
                                int(time) >= (9 if target == "p9" else 60),
                                "early admission",
                            )
                        returns[years, task, price, q, target, h, time] += 1
        for case, z in seen.items():
            hist.update((years, case, *counts) for counts in z.values())
    return hist, returns


def controls(hist):
    levels = e.rows(e.HQ / "r118/results/astra/output/levels.csv")
    base = e.rows(e.HQ / "r118/acceptance/output/history.csv")
    for row in base:
        years = int(row["years"])
        sums = [
            sum(k[j] * n for k, n in hist.items() if k[:2] == (years, "P"))
            for j in (2, 3, 4)
        ]
        need(
            sums
            == [
                int(row[x]) for x in ("pair_missing", "use_missing", "incomplete_pairs")
            ],
            "queues",
        )
        for r in levels:
            if r["years"] == row["years"]:
                need(int(r["missing"]) == sums[int(r["unit"] == "USE")], "levels")


def counted(table):
    return [(*k, n) for k, n in sorted(table.items())]


def run(folder, dest):
    e.verify_public()
    digest = (folder / "complete").read_text().strip()
    need(len(bytes.fromhex(digest)) == 32, "manifest")
    months, cells, gaps, calendar = history(folder)
    hist, returns = aggregate(gaps, calendar)
    controls(hist)
    dest.mkdir(parents=True, exist_ok=False)
    emit(
        dest,
        "months",
        "month signal end full strict quoted p9 strict9 quoted9 p60 strict60 quoted60",
        months,
    )
    emit(dest, "gaps", "month band end_price end_ret q n", counted(cells))
    emit(
        dest,
        "incidence",
        "years scenario train_pairs train_uses current common same issues",
        counted(hist),
    )
    emit(
        dest,
        "follow",
        "years population end_price q target horizon first n",
        counted(returns),
    )
    details = {
        "monthly_manifest_sha256": digest,
        "first": "1972-01",
        "last": "2021-12",
        "packages": len(months),
        "last_admission_close": "2021-11",
        "last_price_close": "2021-12",
        "actual_portfolio": "UNKNOWN",
        "wind_requests": 0,
        "public": {
            p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(dest.glob("*.csv"))
        },
    }
    (dest / "scope.json").write_text(
        json.dumps(details, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    try:
        run(*map(Path, sys.argv[1:]))
    except Exception as exc:  # noqa: BLE001 - не выводить внутренние сведения
        print("STOP", type(exc).__name__)
        raise SystemExit(1) from None
