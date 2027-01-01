"""Одна защищенная цена для трех альтернативных задержек"""

from collections import defaultdict, Counter
import argparse, csv, io, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r201.acceptance import app
from r201.feed import require, all_delays, DELAYS, SIZES
from r201.acceptance.figure import chart

STEPS = ("baseline", "single", "joint", "full", "ten_outer")


def build():
    pairs = list(app.results())
    groups = defaultdict(list)
    for row in pairs:
        groups[row["signal_id"], row["shares"]].append(row)
    require(len(pairs) == 864 and len(groups) == 288, "охват")
    tasks = []
    for (signal, size), rows in sorted(groups.items()):
        require(tuple(r["delay_ms"] for r in rows) == DELAYS, "задержки")
        answers = {k: all_delays([r[k] for r in rows]) for k in STEPS}
        require(
            answers["baseline"] != "PASS" or answers["full"] == "PASS",
            "исходная граница",
        )
        tasks.append(
            dict(
                signal_id=signal,
                side=rows[0]["side"],
                shares=size,
                safe_cents=rows[0]["safe_cents"],
                min_guaranteed=min(r["lo"] for r in rows),
                min_upper=min(r["hi"] for r in rows),
                **answers,
            )
        )
    summary = []
    for label in ("ALL", "BUY", "SELL", *SIZES):
        section = [t for t in tasks if label in ("ALL", t["shares"], t["side"])]
        counts = dict()
        for step in STEPS:
            c = Counter(t[step] for t in section)
            for k in ("PASS", "FAIL", "UNKNOWN"):
                counts[step + "_" + k.lower()] = c[k]
        summary.append(dict(group=label, total=len(section), **counts))
    examples = "\n\n".join(
        app.describe(app.inspect("AMZN-37800-BUY", size, True)) for size in (500, 2000)
    )
    return {
        "summary.csv": csv_bytes(summary),
        "pairs.csv": csv_bytes(pairs),
        "tasks.csv": csv_bytes(tasks),
        "example.txt": (examples + "\n").encode(),
        "volume.svg": chart(summary).encode(),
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
        print("MATCH R201", len(files), "files, 864 pairs, 288 tasks")
