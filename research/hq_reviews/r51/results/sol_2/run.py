from argparse import ArgumentParser
import csv
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from figure import render
from ledger import SCOPE, bridge, compare_deals, decompose, require


INPUTS = (
    "research/hq_reviews/r51/inputs/positions.csv",
    "research/hq_reviews/r50/inputs/panel.csv",
    "research/hq_reviews/r50/inputs/trades.csv",
    "research/hq_reviews/r33/results/terra_b/output/rights.csv",
)
BASE = "fa35a3658e1e9a7ab84d16b0dd1db2580ac378a9"


def load_inputs(root):
    pins = {}
    for line in (HERE / "inputs.sha256").read_text(encoding="utf-8").splitlines():
        digest, path = line.split()
        require(path not in pins, f"Дубликат хеша {path}")
        pins[path] = digest
    require(pins.keys() == set(INPUTS), "Изменилась опись входов Сол 2")
    tables = []
    for path in INPUTS:
        data = (root / path).read_bytes()
        require(sha256(data).hexdigest() == pins[path], f"Хеш входа не совпал {path}")
        tables.append(list(csv.DictReader(StringIO(data.decode("utf-8"), newline=""))))
    return tables


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def write_status(out, **result):
    status = {
        "source_revision": BASE, "scope": SCOPE,
        "strict_transition_2020_03_02": "STOP", "S09-M2": "STOP",
        "annual_slots": {"status": "NOT_GRANTED", "count": 72},
        "annual_risk": "UNKNOWN", "market_execution": "UNKNOWN",
        "new_event_coverage": "UNKNOWN", "actual_credit": "UNKNOWN", "cash_available": "UNKNOWN",
        **result,
    }
    (out / "status.json").write_text(json.dumps(status, ensure_ascii=False, indent=2) + "\n",
                                     encoding="utf-8", newline="\n")


def write_manifest(out):
    manifest = "".join(
        f"{sha256(path.read_bytes()).hexdigest()}  {path.name}\n" for path in sorted(out.iterdir())
    )
    (out / "output.sha256").write_text(manifest, encoding="utf-8", newline="\n")


def run(root, out):
    out.mkdir(parents=True, exist_ok=False)
    try:
        levels, deals = decompose(*load_inputs(root))
        gaps = bridge(levels)
        issues, drivers = compare_deals(deals, gaps)
        figure = render(gaps)
    except (OSError, KeyError, ValueError, ArithmeticError, csv.Error) as error:
        write_status(out, calculation="STOP", reason=str(error))
        write_manifest(out)
        return 2

    for filename, rows in (
        ("levels.csv", levels), ("bridge.csv", gaps), ("deals.csv", deals),
        ("pair_effects.csv", issues), ("drivers.csv", drivers),
    ):
        write_csv(out / filename, rows)
    (out / "gap_waterfall.svg").write_text(figure, encoding="utf-8", newline="\n")
    write_status(out, calculation="PASS", positions=66, levels=len(levels),
                 second_package_deals=len(deals), pairs=len(gaps),
                 full_reconciles_r50_nav=True)
    write_manifest(out)
    return 0


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("repo", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    raise SystemExit(run(args.repo.resolve(), args.out.resolve()))
