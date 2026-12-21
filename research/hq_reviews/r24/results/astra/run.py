"""Один расчет по замороженным входам, отдельно для каждой даты"""
from collections import defaultdict
import csv
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from books import DATES, controls, packet, read_inputs, sha, check
from ranges import portfolio

FIRST = "execution security_id side model radius mode".split()
ERRORS = (ValueError, KeyError, TypeError, IndexError, OSError, ArithmeticError, csv.Error)


def dump(folder, output):
    for name, rows in sorted(output.items()):
        if not rows:
            continue
        if name == "controls":
            rows.sort(key=lambda r: tuple(r[k] for k in FIRST))
        with (folder/(name+".csv")).open("x", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)


def calculate(source, folder):
    folder.mkdir()
    failures, complete = [], []
    tables = defaultdict(list)
    try:
        inputs, failures = read_inputs(source)
        pool_count, position_count = 0, 0
        for signal in DATES:
            try:
                books, pools, fees = packet(inputs, signal)
                part = defaultdict(list)
                part["controls"], part["control_accounts"] = controls(signal, books, pools, fees)
                portfolio(signal, books, pools, part["control_accounts"], part)
                for name, rows in part.items():
                    tables[name].extend(rows)
                pool_count += len(pools)
                position_count += sum(len(b.positions) for b in books.values())
                complete.append(signal)
            except ERRORS as err:
                failures.append(dict(status="STOP", key=signal, reason=str(err)))
        if not failures:
            check(pool_count == 32 and position_count == 106, "input", "coverage")
            for name, count in (("controls", 670), ("control_accounts", 60), ("bounds", 60),
                                ("accounts", 360), ("thresholds", 24), ("witnesses", 1920),
                                ("witness_fills", 5760)):
                check(len(tables[name]) == count, name, "coverage")
    except ERRORS as err:
        failures.append(dict(status="STOP", key="package", reason=str(err)))
    if failures:
        dest = folder/"partial"
        dest.mkdir()
    else:
        dest = folder
    dump(dest, tables)
    status = "STOP" if failures else "PASS"
    info = dict(status=status, complete=complete, errors=failures,
                rows={k: len(v) for k, v in tables.items()},
                sha256={p.name: sha(p.read_bytes()) for p in dest.glob("*.csv")})
    (folder/"result.json").write_text(json.dumps(info, sort_keys=True, indent=2)+"\n", encoding="utf-8")
    print(status, complete, failures)
    return 2 if failures else 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("run.py INPUT NEW_OUTPUT")
    sys.exit(calculate(*map(Path, sys.argv[1:])))
