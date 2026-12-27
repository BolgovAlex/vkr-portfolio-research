"""Повтор расчетов R73 Сол 3 на стандартной библиотеке CPython 3.13"""

import csv
from hashlib import sha256
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from adapter import process
from chapter import section
from rights_checks import assemblies
from study import (BASE_CASH_MICRO, CAPITAL_MICRO, PAYMENT_MICRO, SCOPE, boundary_rows, funding_rows, funds_request,
                   intervals, ledger_rows, require)


BASE_SHA = "2e37827873a9844e8678d87b75c321373ab1b54d"
ASSEMBLY_SOURCE_SHA = "c2162facf06821a7fe9de02d1195776b2c275dd9"
HQ = Path("research/hq_reviews")


def sha(path):
    return sha256(path.read_bytes()).hexdigest()


def verify_inputs(root):
    for line in (HERE / "inputs.sha256").read_text(encoding="utf-8").splitlines():
        digest, relative = line.split("  ", 1)
        require(sha(root / relative) == digest, relative)


def write_rows(path, rows):
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=tuple(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def analyze(root):
    hq = root / HQ
    units, build, rights = assemblies(hq)
    bounds, joint = intervals(units)
    funding = funding_rows(units)
    ledger = ledger_rows(units)
    request = funds_request(BASE_CASH_MICRO, PAYMENT_MICRO, "AVAILABLE")
    example = dict(scope=SCOPE, request=request, response=process(request))
    tables = dict(assembly=build, rights=rights, intervals=bounds, shared_intervals=joint,
                  funding=funding, boundaries=boundary_rows(units), ledger=ledger)
    counts = {}
    for row in funding:
        case, bp = row["case"], str(row["bp"])
        counts.setdefault(case, {}).setdefault(bp, {})[row["state"]] = row["affordable_lots"]
    report = dict(scope=SCOPE, assignment_sha=BASE_SHA, assembly_source_sha=ASSEMBLY_SOURCE_SHA,
                  assembly_inventory_sha256=sha(hq / "r73/sources.sha256"), capital_micro=CAPITAL_MICRO,
                  tariffs_bp=list(units), unit_reserve_micro=units, shared_payment_micro=PAYMENT_MICRO,
                  common_cash_micro=BASE_CASH_MICRO, hypothetical_affordable_lots=counts,
                  rights_module_same_bytes=build[0]["rights_sha256"] == build[1]["rights_sha256"],
                  rights_case_rows=len(rights), s01_remaining_configuration_budget="UNKNOWN", annual_run="NOT_GRANTED",
                  actual_spendability="UNKNOWN", optimization_calls=0, trading_path_calls=0)
    return report, tables, example


def run(root, out):
    verify_inputs(root)
    report, tables, example = analyze(root)
    out.mkdir(parents=True, exist_ok=False)
    for name, rows in tables.items():
        write_rows(out / f"{name}.csv", rows)
    write_json(out / "summary.json", report)
    write_json(out / "example.json", example)
    (out / "section.md").write_text(section(report, tables), encoding="utf-8")
    checksums = [f"{sha(path)}  {path.name}" for path in sorted(out.iterdir())]
    (out / "sha256.txt").write_text("\n".join(checksums) + "\n", encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("python3.13 -I -B run.py КОРЕНЬ НОВЫЙ_КАТАЛОГ")
    run(Path(sys.argv[1]).resolve(), Path(sys.argv[2]))
