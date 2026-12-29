"""R91 Astra. Формирование числового раздела для единого экрана"""

import csv
import json
import sys
from collections import Counter
from decimal import localcontext
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from archive import PAIRS, SCREEN, WINDOWS, YEARS, load, require, usd
from chapter import section
from cuts import sensitivity
from growth import windows

BASE = "d514967cf24541b1e4406b4f94a77ce922c656c6"
MANIFEST = "b99f41e22044aae53577d42f4051a162df22a065c1349990980f370a0ac3b559"


def display(name, value):
    if value is None:
        return ""
    if name.endswith("_usd"):
        return usd(value)
    if name.endswith("_bp"):
        return format(value, ".15f")
    return str(value)


def table(path, rows):
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({f: display(f, x) for f, x in row.items()})


def summary(screen, ratios, orders, contributions, nearest, trace):
    expected = [(y, w, p) for y in YEARS for w in WINDOWS for p in PAIRS]
    require([(r["year"], r["window"], r["pair"]) for r in screen] == expected, "screen order")
    require(all(tuple(r) == SCREEN for r in screen), "screen fields")
    totals = [r for r in orders if r["window"] in ("YEAR", "CORE")]
    cut_lengths = [r["dropped"] for r in nearest if r["status"] == "REVERSED"]
    minimum = min(cut_lengths, default=None)
    return dict(
        base_sha=BASE, manifest_sha256=MANIFEST, role="astra", market="US",
        scope="R70_ARCHIVE_R78_WINDOWS", status="CONDITIONAL", unit="10000 * natural log",
        screen_rows=len(screen), year_and_core=totals,
        unchanged_sign=sum(r["same_sign"] for r in contributions),
        edge_interaction=Counter(r["edge_interaction"] for r in contributions),
        core_edges_interaction=Counter(r["core_edges_interaction"] for r in contributions),
        growth_change_opposite=sum(r["growth_sign"]*r["change_gap_sign"] < 0 for r in ratios),
        growth_end_opposite=sum(r["growth_sign"]*r["end_gap_sign"] < 0 for r in ratios),
        scans=len(nearest), statuses=Counter(r["status"] for r in nearest),
        cuts=len(trace), results=Counter(r["result"] for r in trace),
        ties=sum(r["ties"] for r in nearest),
        closest=[{k: r[k] for k in ("year", "pair", "direction", "fixed", "cut", "dropped", "period")}
                 for r in nearest if r["dropped"] is not None and r["dropped"] == minimum],
        no_reversal=[{k: r[k] for k in ("year", "pair", "direction", "fixed", "tested")}
                     for r in nearest if r["status"] == "NO_REVERSAL"],
        limits=dict(new_trading="STOP", alternative_path="UNKNOWN",
                    causal_effect="UNKNOWN", out_of_sample="UNKNOWN"))


def run(root, out):
    if not out.is_absolute():
        raise ValueError("Output must be an absolute path")
    with localcontext() as ctx:
        ctx.prec = 75
        screen, ratios, orders, contributions, nearest, trace = [], [], [], [], [], []
        for cal in load(root):
            for target, rows in zip((screen, ratios, orders, contributions), windows(cal), strict=True):
                target.extend(rows)
            events, paths = sensitivity(cal)
            nearest.extend(events)
            trace.extend(paths)
        report = summary(screen, ratios, orders, contributions, nearest, trace)
        text = section(screen, orders, contributions, nearest, report)
        out.mkdir()
        for name, rows in (
            ("screen", screen), ("ratios", ratios), ("orders", orders),
            ("contributions", contributions), ("nearest", nearest), ("cuts", trace),
        ):
            table(out / (name+".csv"), rows)
        (out/"summary.json").write_text(json.dumps(report, ensure_ascii=False, indent=2,
                                                   sort_keys=True) + "\n", encoding="utf-8")
        (out/"section.md").write_text(text, encoding="utf-8")


if __name__ == "__main__":
    run(Path(sys.argv[1]), Path(sys.argv[2]))
