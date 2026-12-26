"""Воспроизводимый расчет R53 Astra в новом каталоге"""

import csv
import hashlib
import json
import sys
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from caps import calculate_caps
from plot import figure, limits
from scoring import comparison, distributions, quantiles
from source import END, JAN, SCOPE, SIGNAL, START, prepare, read


def calculate(sample):
    q, pinball = quantiles(sample)
    c, crps = distributions(sample)
    summaries, deltas = comparison(sample, pinball | crps, c["crps"])
    bounds = calculate_caps(sample, deltas)
    return q | c | summaries | bounds, figure(sample, deltas), limits(bounds)


def serialize(value):
    if isinstance(value, Fraction):
        return f"{value.numerator}/{value.denominator}"
    return value


def run(root, out):
    results, svg, caps = calculate(prepare(read(root)))
    out.mkdir(parents=True, exist_ok=False)
    for name, rows in results.items():
        with (out / (name+".csv")).open("w", newline="", encoding="utf-8") as file:
            csv_out = csv.DictWriter(file, fieldnames=[*rows[0], "scope"], lineterminator="\n")
            csv_out.writeheader()
            for row in rows:
                csv_out.writerow({k: serialize(x) for k, x in row.items()} | {"scope": SCOPE})
    (out/"positions.svg").write_text(svg, encoding="utf-8")
    (out/"limits.svg").write_text(caps, encoding="utf-8")
    info = dict(scope=SCOPE, market="US", signal=SIGNAL, entry=START, interim=JAN, end=END,
                completed_intervals=1, securities=16, scenarios_per_matrix=60, row_mass="1/60",
                arithmetic="exact_binary64_fraction", gap="ML-HIST", positions="fixed",
                rows={k: len(v) for k, v in results.items()}, new_observations=0, new_trades=0,
                portfolio_searches=0, label_identity="UNKNOWN", independent_validation="NOT_RUN",
                market_admission="UNKNOWN", event_coverage="UNKNOWN", actual_execution="UNKNOWN", queue="UNKNOWN",
                actual_credit="UNKNOWN", actual_available="UNKNOWN", annual_M_risk="UNKNOWN",
                policy="STRICT", transition="STOP", submission="STOP", S09_M2="STOP",
                authorization="NOT_GRANTED", slots_not_granted=72)
    (out/"result.json").write_text(json.dumps(info, indent=2)+"\n", encoding="utf-8")
    hashes = [f"{hashlib.sha256(f.read_bytes()).hexdigest()}  {f.name}\n" for f in sorted(out.iterdir())]
    (out/"sha256.txt").write_text("".join(hashes), encoding="utf-8")


if __name__ == "__main__":
    root, destination = map(Path, sys.argv[1:])
    run(root, destination)
