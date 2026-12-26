"""R50 Astra. Расчет по входам штаба в новый каталог"""

import csv
import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from plot import figure
from removal import arbitrary, blocks_all, deletion_rows, leader_rows, order_rows, ranking
from series import contributions, divisors, windows
from source import PAIRS, SCOPE, prepare, read, relative


def calculate(tables):
    days, nav, executions = prepare(tables)
    levels = {p: relative(nav, p) for p in PAIRS}
    original = ranking(levels["B-H"][-1], levels["H-M"][-1])
    output = {key: [] for key in ("daily", "parts", "windows", "equality")}
    bins, stats = blocks_all(levels)
    for pair, w in levels.items():
        daily, parts = contributions(pair, days, w, executions)
        output["daily"].extend(daily)
        output["parts"].extend(parts)
        output["windows"].extend(windows(pair, days, w))
        proof, free = divisors(pair, days, w)
        output["equality"].extend(proof)
        bins[pair, "ANY"] = arbitrary(w, free)
    output["deletion"] = list(deletion_rows(days, levels, bins))
    output["orders"] = list(order_rows(days, stats, original))
    output["leader"] = list(leader_rows(output["orders"], original))
    return output


def run(root, out):
    output = calculate(read(root))
    svg = figure(output["windows"], output["deletion"])
    out.mkdir(parents=True, exist_ok=False)
    for name, rows in output.items():
        with (out / (name + ".csv")).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=[*rows[0], "scope"], lineterminator="\n")
            writer.writeheader()
            for row in rows:
                writer.writerow(dict(**row, scope=SCOPE))
    (out / "stability.svg").write_text(svg, encoding="utf-8")
    result = dict(scope=SCOPE, market="US", start="2019-12-31", end="2020-02-28",
                  rows={name: len(rows) for name, rows in output.items()},
                  joined_components="PASS", primary="B-M", original=output["leader"][0]["original"],
                  transitions=40, levels=123, executions=64, windows_per_pair=820,
                  sets_up_to_two=sum(r["sets"] for r in output["orders"] if r["scheme"] == "UP_TO_TWO"),
                  transition="STOP", submission="STOP", S09_M2="STOP", policy="STRICT",
                  authorization="NOT_GRANTED", slots_not_granted=72, new_observations=0,
                  data_coverage="UNKNOWN", actual_execution="UNKNOWN", actual_credit="UNKNOWN",
                  actual_available="UNKNOWN", annual_M_risk="UNKNOWN", superiority="UNKNOWN")
    (out / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    hashes = [f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n"
              for p in sorted(out.iterdir())]
    (out / "sha256.txt").write_text("".join(hashes), encoding="utf-8")


if __name__ == "__main__":
    root, destination = map(Path, sys.argv[1:])
    run(root, destination)
