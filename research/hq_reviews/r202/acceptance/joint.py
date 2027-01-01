"""R202. Переоценка остатка и сравнение лимитов в выбранной панели"""

from collections import defaultdict, Counter
from fractions import Fraction as Q
import argparse, csv, io, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r202.acceptance import app
from r202.feed import require, DELAYS, SIZES
from r202.acceptance.figure import chart


def group(rows):
    panels = {p["panel"] for p in rows}
    require(
        len(panels) == 1 and sorted(p["delay_ms"] for p in rows) == list(DELAYS),
        "время и размер",
    )
    head = rows[0]
    info = {k: head[k] for k in ("signal_id", "side", "shares", "panel")}
    if head["panel"] == "NO_MARK":
        return info
    kinds = {r["order"] for r in rows}
    statuses = {r["status"] for r in rows}
    return dict(
        info,
        order=next(iter(kinds))
        if len(kinds) == 1 and kinds <= {"WIN", "LOSS", "EQUAL"}
        else "OTHER",
        all_delays="FAIL"
        if "FAIL" in statuses
        else "UNKNOWN"
        if "UNKNOWN" in statuses
        else "PASS",
        base_all_delays="FAIL"
        if any(r["base_status"] == "FAIL" for r in rows)
        else "PASS",
        max_lower_bp=str(max(Q(r["lo_bp"]) for r in rows)),
        max_upper_bp=str(max(Q(r["hi_bp"]) for r in rows)),
    )


def summarize(label, rows, tasks):
    keep = lambda x: label in ("ALL", x["shares"], x["side"])
    selected = [r for r in rows if keep(r) and r["panel"] == "PAIRED"]
    combined = [r for r in tasks if keep(r) and r["panel"] == "PAIRED"]
    fail = [r for r in selected if r["status"] == "FAIL"]
    count = dict(
        group=label,
        n=len(selected),
        base_fail=sum(r["base_status"] == "FAIL" for r in selected),
        fail_signals=len({r["signal_id"] for r in fail}),
        tasks=len(combined),
        interior=sum(r["interior"] for r in selected),
        rescued=sum(
            r["status"] == "PASS" and r["base_status"] == "FAIL" for r in selected
        ),
        new_fail=sum(
            r["status"] == "FAIL" and r["base_status"] == "PASS" for r in selected
        ),
    )
    for pool, key in [
        (selected, "status"),
        (selected, "visible_status"),
        (combined, "all_delays"),
        (combined, "order"),
    ]:
        freq = Counter(r[key] for r in pool)
        for k in (
            ("WIN", "LOSS", "EQUAL", "OTHER")
            if key == "order"
            else ("PASS", "FAIL", "UNKNOWN")
        ):
            count[key + "_" + k.lower()] = freq[k]
    return count


def build():
    rows = list(app.panel())
    groups = defaultdict(list)
    for r in rows:
        groups[r["signal_id"], r["shares"]].append(r)
    tasks = [group(v) for v in groups.values()]
    summary = [
        summarize(label, rows, tasks) for label in ("ALL", "BUY", "SELL", *SIZES)
    ]
    require(len(rows) == 864 and len(tasks) == 288 and summary[0]["n"] == 792, "охват")
    samples = "\n\n".join(
        app.inspect(key, True)
        for key in ("AMZN-37800-BUY-2000-1000", "MSFT-37800-SELL-10000-1000")
    )
    return {
        "summary.csv": csv_bytes(summary),
        "pairs.csv": csv_bytes(rows),
        "tasks.csv": csv_bytes(tasks),
        "example.txt": (samples + "\n").encode(),
        "shortfall.svg": chart(summary).encode(),
    }


def csv_bytes(rows):
    out = io.StringIO()
    w = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    return out.getvalue().encode()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path)
    target = parser.parse_args().out
    files = build()
    if target:
        target.mkdir()
    for name, value in files.items():
        if target:
            (target / name).write_bytes(value)
        else:
            require((HERE / "output" / name).read_bytes() == value, name)
    if not target:
        print("MATCH R202", len(files), "files, 792 paired, 72 no mark, 288 tasks")
