"""Статическая диагностика годовой панели H, B и M"""

import csv
import hashlib
import json
import sys
from fractions import Fraction as Q
from math import prod
from pathlib import Path

HERE = Path(__file__).resolve().parent
if __name__ == "__main__":
    sys.path.insert(0, str(HERE))

from bootstrap import (TARGET, TAILS, bp, check_symmetry, degenerate, design,
                       distribution, judgment, masses, quantile, to_target)
from chapter import figure, section

BASE = "25d76b8e8e760ef5231ff916e05be01f41d5e37e"
INPUT_SHA = "7674110ff5b2421c4102721369ce70760d7fa3501372cb855f8932acec9bdc73"
P = Path("research/hq_reviews/r68")
PAIRS = ("B-M", "B-H", "H-M")
BLOCKS = (6, 3, 12)
CALENDARS = {11: "execution_11", 12: "calendar_12"}


def digest(file):
    return hashlib.sha256(file.read_bytes()).hexdigest()


def verify(root):
    manifest = HERE / "inputs.sha256"
    if digest(manifest) != INPUT_SHA:
        raise ValueError("STOP inputs.sha256")
    for line in manifest.read_text(encoding="utf-8").splitlines():
        expected, name = line.split("  ", 1)
        if digest(root / name) != expected:
            raise ValueError("STOP " + name)


def read(file):
    with file.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def panel(accounts, batches):
    nav = {m: {} for m in "HBM"}
    for r in accounts:
        book, date = nav[r["model"]], r["date"]
        if date in book or not r["nav_micro"] or int(r["nav_micro"]) <= 0:
            raise ValueError("STOP NAV " + date)
        book[date] = int(r["nav_micro"])
    dates = sorted(nav["H"])
    if (len(dates) != 253 or dates[0] != "2019-12-31" or dates[-1] != "2020-12-30"
            or any(sorted(v) != dates or v[dates[0]] != 10**11 for v in nav.values())):
        raise ValueError("STOP NAV_CALENDAR")
    # Последнее наблюдаемое закрытие каждого месяца и первое после сигнала
    ends = list({d[:7]: d for d in dates}.values())
    schedule = list(zip(ends[:-1], [dates[dates.index(d) + 1] for d in ends[:-1]]))
    by_book = {m: [] for m in nav}
    for r in batches:
        by_book[r["model"]].append((r["signal"], r["execution"]))
    if len(ends) != 13 or any(sorted(v) != schedule for v in by_book.values()):
        raise ValueError("STOP EXECUTION_CALENDAR")
    return nav, {11: [d for _, d in schedule], 12: ends}


def start_table(rows, n):
    blocks = {b: [] for b in BLOCKS if b <= n}
    for r in rows:
        block = int(r["block"])
        if block not in blocks or int(r["draw"]) != len(blocks[block]):
            raise ValueError("STOP START_KEY")
        blocks[block].append(tuple(map(int, r["starts"].split())))
    if any(len(s) != 10_000 for s in blocks.values()):
        raise ValueError("STOP DRAW_COUNT")
    return blocks


def period(nav, pair, start, end) -> dict:
    x, y = pair.split("-")
    x0, x1 = nav[x][start], nav[x][end]
    y0, y1 = nav[y][start], nav[y][end]
    ratio = Q(x1 * y0, y1 * x0)
    return dict(start=start, end=end, x_start_micro=x0, x_end_micro=x1,
                y_start_micro=y0, y_end_micro=y1, x_change_micro=x1 - x0,
                y_change_micro=y1 - y0, gap_change_micro=x1 - x0 - y1 + y0,
                ratio=ratio, gap_bp=bp(ratio))


def sample(nav, pair, dates):
    n = len(dates) - 1
    periods = [period(nav, pair, d, e) for d, e in zip(dates, dates[1:])]
    ratios = [r["ratio"] for r in periods]
    total = prod(ratios)
    if total != period(nav, pair, dates[0], dates[-1])["ratio"]:
        raise ArithmeticError("TELESCOPE")
    result = []
    for i, record in enumerate(periods):
        dropped = total / ratios[i]
        # Смещение среднего при удалении i равно ln(P / r_i^n) / [n(n-1)]
        result.append(dict(calendar=CALENDARS[n], pair=pair, i=i, **record,
                           mean_bp=bp(total, n), without_bp=bp(dropped, n - 1),
                           change_bp=bp(total / ratios[i]**n, n * (n - 1)),
                           without_gt_zero=dropped > 1, without_ge_delta=to_target(dropped, n-1) >= 0))
    return ratios, result


def reconcile(nav, pair, dates, ratios, control):
    start, end = dates[12][0], dates[12][-1]
    opening = period(nav, pair, start, dates[11][0])
    closing = period(nav, pair, dates[11][-1], end)
    full = period(nav, pair, start, end)
    middle, year = prod(ratios[11]), prod(ratios[12])
    reference = control["pairs"][pair]["log_growth_gap_bp"]
    if (opening["ratio"] * middle * closing["ratio"] != year or year != full["ratio"]
            or abs(Q(full["gap_bp"]) - Q(reference)) > Q(1, 10**14)):
        raise ArithmeticError("STOP RECONCILIATION " + pair)
    edges = [dict(pair=pair, part=part, **r) for part, r in (("start", opening), ("end", closing))]
    summary = dict(pair=pair, start_bp=opening["gap_bp"], inner_sum_bp=bp(middle),
                   inner_mean_bp=bp(middle, 11), end_bp=closing["gap_bp"],
                   calendar_sum_bp=bp(year), calendar_mean_bp=bp(year, 12),
                   r67_bp=reference, full_gap_micro=full["gap_change_micro"],
                   full_ratio=year, product_identity=True)
    return edges, summary


def summarize(key, ratios, plan):
    n, block = key["n"], key["block"]
    total = prod(ratios)
    atoms = distribution(ratios, plan)
    vectors = sum(a.vectors for a in atoms)
    draws = sum(a.draws for a in atoms)
    if (len(atoms) == 1) != degenerate(ratios, block):
        raise ArithmeticError("DEGENERACY")
    if block < n <= 2 * block:
        check_symmetry(atoms, total)
    row = dict(key, status="OK", reason="", vectors=vectors, draws=draws,
               distinct=len(atoms), sim_distinct=sum(a.draws > 0 for a in atoms),
               degenerate=len(atoms) == 1, estimate_bp=bp(total, n),
               threshold_bp=bp(TARGET, 12), ge_delta=to_target(total, n) >= 0,
               le_minus_delta=to_target(1 / total, n) >= 0, **masses(atoms, n))
    audit, support = [], []
    for i, atom in enumerate(atoms, 1):
        support.append(dict(key, atom=i, mean_bp=bp(atom.ratio, n),
                            vectors=atom.vectors, weight=str(Q(atom.vectors, vectors)),
                            draws=atom.draws, frequency=str(Q(atom.draws, draws)),
                            witness_counts=" ".join(map(str, atom.witness))))
    for method in ("sim", "exact", "linear"):
        low, high = [quantile(atoms, n, p, method).audit() for p in TAILS]
        for side, q in (("lo", low), ("hi", high)):
            audit.append(dict(key, method=method, side=side, **q))
            row[method + "_" + side + "_bp"] = q["value_bp"]
        row[method + "_excludes_zero"] = low["vs_zero"] > 0 or high["vs_zero"] < 0
        row[method + "_contains_delta"] = low["vs_delta"] <= 0 <= high["vs_delta"]
    row["growth_only"] = ("NOT_INFORMATIVE" if len(atoms) == 1
                          else judgment(total, n, audit[0], audit[1]))
    row["use"] = ("PRIMARY" if (n, block) == (11, 6) else
                  "DEGENERATE" if len(atoms) == 1 else "SENSITIVITY" if n == 11 else "DESCRIPTIVE")
    return row, audit, support


def compute(root):
    verify(root)
    shared = root / P / "shared"
    nav, dates = panel(read(shared / "accounts.csv"), read(shared / "batches.csv"))
    control = json.loads((root / P.parent / "r67/year3/record/record/measures.json").read_text())
    months, gaps, edges, intervals, audit, support = [], [], [], [], [], []
    ratios = {}
    for pair in PAIRS:
        ratios[pair] = {}
        for n in CALENDARS:
            ratios[pair][n], sample_rows = sample(nav, pair, dates[n])
            months.extend(sample_rows)
        frontier, check = reconcile(nav, pair, dates, ratios[pair], control)
        edges.extend(frontier)
        gaps.append(check)
    for n, calendar in CALENDARS.items():
        if any(bm != bh * hm for bm, bh, hm in zip(*(ratios[p][n] for p in PAIRS), strict=True)):
            raise ArithmeticError("STOP PAIR_IDENTITY")
        starts = start_table(read(shared / f"starts_{n}.csv"), n)
        for block in BLOCKS:
            plan = design(n, block, starts[block]) if block <= n else None
            for pair in PAIRS:
                key = dict(calendar=calendar, pair=pair, n=n, block=block)
                if plan is None:
                    intervals.append(dict(key, status="NOT_AVAILABLE", reason="BLOCK_GT_N"))
                    continue
                row, bounds, atoms = summarize(key, ratios[pair][n], plan)
                intervals.append(row)
                audit.extend(bounds)
                support.extend(atoms)
    return dict(periods=months, edges=edges, reconciliation=gaps, intervals=intervals,
                quantiles=audit, outcomes=support)


def save_tables(out, tables):
    out.mkdir(parents=True, exist_ok=False)
    for name, rows in tables.items():
        with (out / (name + ".csv")).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)


def main(root, out):
    tables = compute(root)
    save_tables(out, tables)
    (out / "figure.svg").write_text(figure(tables), encoding="utf-8")
    (out / "section.md").write_text(section(tables), encoding="utf-8")
    primary = {r["pair"]: r["growth_only"] for r in tables["intervals"]
               if r.get("use") == "PRIMARY"}
    summary = dict(base=BASE, input_manifest_sha256=INPUT_SHA, version="1.0", market="US",
                   scope="DEVELOPMENT_PLAN_CLOSE_3", from_date="2019-12-31", through="2020-12-30",
                   fee_bp=3, shared_seed=1729, draws=10000, alpha="1/20", primary_block=6,
                   primary_calendar=CALENDARS[11], primary_growth=primary,
                   threshold_bp=bp(TARGET, 12), abs_error_bp="1e-15",
                   strict_FE="STOP", inference_other_years="UNKNOWN", policy_at_10bp="UNKNOWN",
                   annual_risk="UNKNOWN", trading_runs=0, policy_ranking="NOT_ASSESSED",
                   rows={k: len(v) for k, v in tables.items()})
    text = json.dumps(summary, sort_keys=True, indent=2, allow_nan=False)
    (out / "summary.json").write_text(text + "\n", encoding="utf-8")
    lines = [digest(f) + "  " + f.name + "\n" for f in sorted(out.iterdir())]
    (out / "sha256.txt").write_text("".join(lines), encoding="utf-8")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
