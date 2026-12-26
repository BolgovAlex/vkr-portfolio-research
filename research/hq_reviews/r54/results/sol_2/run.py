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
from fixture import SCOPE, require
from reconcile import calculate


BASE = "66bbe6a432e4d31c155669e1b73d6e2ecda2b981"
INPUT_DIR = "research/hq_reviews/r54/inputs"
NAMES = ("cash.csv", "certificate.csv", "events.csv", "old.csv", "packets.csv",
         "universe.csv", "versions.csv")
INPUTS = tuple(f"{INPUT_DIR}/{name}" for name in NAMES)


def load_pinned(root):
    pins = {}
    for line in (HERE / "inputs.sha256").read_text(encoding="utf-8").splitlines():
        digest, path = line.split()
        require(path not in pins, f"Дубликат хеша {path}")
        pins[path] = digest
    require(pins.keys() == set(INPUTS), "Изменилась опись входов Сол 2")
    tables = {}
    for path in INPUTS:
        data = (root / path).read_bytes()
        require(sha256(data).hexdigest() == pins[path], f"Хеш входа не совпал {path}")
        rows = list(csv.DictReader(StringIO(data.decode("utf-8"), newline="")))
        require(all(None not in row and None not in row.values() and row["scope"] == SCOPE
                    for row in rows), f"Неполная строка или область входа {path}")
        tables[Path(path).name] = rows

    certificate = tables["certificate.csv"]
    require(len(certificate) == 1, "Ожидается одно свидетельство теста")
    paper = certificate[0]
    require(paper["completeness"] == "FIXTURE_ONLY" and paper["market_completeness"] == "UNKNOWN"
            and paper["authorization"] == "NOT_GRANTED"
            and all(paper[f"{table}_sha256"] == pins[f"{INPUT_DIR}/{table}.csv"]
                    for table in ("universe", "events")), "Свидетельство отделено от исходных байтов")
    return tables


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def write_status(out, **result):
    status = {
        "source_revision": BASE, "scope": SCOPE,
        "strict": "STOP", "strict_transition_2020_03_02": "STOP", "S09-M2": "STOP",
        "annual_slots": {"status": "NOT_GRANTED", "count": 72},
        "annual_risk": "UNKNOWN", "market_prices": "UNKNOWN", "market_availability_time": "UNKNOWN",
        "market_execution": "UNKNOWN", "event_completeness": "UNKNOWN", "actual_credit": "UNKNOWN",
        "cash_available": "UNKNOWN", **result,
    }
    (out / "status.json").write_text(json.dumps(status, ensure_ascii=False, indent=2) + "\n",
                                     encoding="utf-8", newline="\n")
    manifest = "".join(
        f"{sha256(path.read_bytes()).hexdigest()}  {path.name}\n" for path in sorted(out.iterdir())
    )
    (out / "output.sha256").write_text(manifest, encoding="utf-8", newline="\n")


def run(root, out):
    out.mkdir(parents=True, exist_ok=False)
    try:
        tables = calculate(root / INPUT_DIR, load_pinned(root))
        diagram = render(tables["nav_bridge.csv"], tables["decomposition.csv"])
    except (OSError, KeyError, ValueError, ArithmeticError, csv.Error) as error:
        write_status(out, calculation="STOP", reason=str(error))
        return 2
    for filename, rows in tables.items():
        write_csv(out / filename, rows)
    (out / "nav_versions.svg").write_text(diagram, encoding="utf-8", newline="\n")
    write_status(out, calculation="PASS", session="S", ticks=20, ledger_rows=len(tables["ledger.csv"]))
    return 0


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("repo", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    raise SystemExit(run(args.repo.resolve(), args.out.resolve()))
