"""R52 Astra. Расчет из корня ветки в новый каталог"""

import csv
import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from plot import figure
from report import calculate
from source import END, SCOPE, START, prepare, read


def run(root, out):
    keys, claims = prepare(read(root))
    results, stats = calculate(keys, claims)
    svg = figure(keys, results)
    out.mkdir(parents=True, exist_ok=False)
    for name, rows in results.items():
        if not rows:
            continue
        with (out / (name+".csv")).open("w", newline="", encoding="utf-8") as file:
            csv_out = csv.DictWriter(file, fieldnames=[*rows[0], "scope"], lineterminator="\n")
            csv_out.writeheader()
            for row in rows:
                csv_out.writerow(dict(**row, scope=SCOPE))
    (out/"prices.svg").write_text(svg, encoding="utf-8")
    info = dict(scope=SCOPE, market="US", start=START, end=END, keys=len(keys), verified_forms=9,
                known_micro={n: f.known for n, f in claims.items()}, regimes=stats,
                rows={k: len(v) for k, v in results.items()}, new_observations=0, new_trades=0,
                portfolio_searches=0, event_coverage="UNKNOWN", actual_execution="UNKNOWN",
                actual_credit="UNKNOWN", actual_available="UNKNOWN", annual_M_risk="UNKNOWN",
                policy="STRICT", transition="STOP", submission="STOP", S09_M2="STOP",
                authorization="NOT_GRANTED", slots_not_granted=72)
    (out/"result.json").write_text(json.dumps(info, indent=2)+"\n", encoding="utf-8")
    hashes = [f"{hashlib.sha256(f.read_bytes()).hexdigest()}  {f.name}\n" for f in sorted(out.iterdir())]
    (out/"sha256.txt").write_text("".join(hashes), encoding="utf-8")


if __name__ == "__main__":
    root, destination = map(Path, sys.argv[1:])
    run(root, destination)
