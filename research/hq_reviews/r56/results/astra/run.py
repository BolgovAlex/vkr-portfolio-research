"""R56 Astra - расчет из корня репозитория в новую папку"""

import csv
import json
import sys
from hashlib import sha256
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from joint import joint_tables
from pairs import DELTA, pair_tables
from plot import chart
from values import DATE, FEES, PAIRS, RADII, SCOPE, load, marked, text


def run(root, dest):
    names, books = load(root)
    result = pair_tables(names, books) | joint_tables(names, books)
    result["accounts"] = list(marked(books))
    svg = chart(result)
    summary = dict(scope=SCOPE, market="US", end=DATE, valuation="EXIT_ESTIMATE",
                   fee_bp=FEES, pairs=PAIRS, radii_bp=RADII, symbols=names, delta_bp=text(DELTA),
                   limits=len(result["limits"]), joint_fee_bp=10,
                   submission="STOP", continuation="STOP", new_orders=0, new_executions=0,
                   market_execution="UNKNOWN", depth="UNKNOWN", credit="UNKNOWN",
                   spendability="UNKNOWN", strategy_reselection="UNKNOWN", s01_winner="UNKNOWN")
    dest.mkdir(parents=True, exist_ok=False)
    for name, rows in result.items():
        with (dest / (name + ".csv")).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    (dest / "joint.svg").write_text(svg, encoding="utf-8")
    (dest / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    hashes = [f"{sha256(p.read_bytes()).hexdigest()}  {p.name}\n" for p in sorted(dest.iterdir())]
    (dest / "sha256.txt").write_text("".join(hashes), encoding="utf-8")


if __name__ == "__main__":
    run(Path(sys.argv[1]), Path(sys.argv[2]))
