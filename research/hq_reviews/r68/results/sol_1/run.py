"""Повторить статические проверки Sol 1 на закрепленных входах R68"""

import argparse
import csv
import hashlib
import json
import sys
from fractions import Fraction as F
from pathlib import Path
from typing import Any

ROLE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROLE))  # Локальные модули для запуска с -I

from adapter import BOOKS, FEE_BP, Defect, audit, need
from chapter import section
from metrics import diagnostics


BASE = "25d76b8e8e760ef5231ff916e05be01f41d5e37e"
ANNUAL = "fba6f05fbe67b1d51834559d9e3a492edd50eb5a"
REVIEWS = Path("research/hq_reviews")
SHARED = REVIEWS / "r68/shared"
CONTROL = REVIEWS / "r67/year3/record/record"
ROW_COUNTS = {"accounts": 759, "batches": 36, "dividends": 799, "lots": 7862, "orders": 431}
END = "2020-12-30"
CONTROL_FIELDS = {
    "start": "start", "end": "end", "start_nav_micro": "start_nav_micro", "end_nav_micro": "end_nav_micro",
    "buy_micro": "buy_micro", "sell_micro": "sell_micro", "turnover_micro": "gross_turnover_micro",
    "fee_micro": "commission_micro", "turnover_from_initial": "gross_turnover", "orders": "submitted",
    "filled": "filled", "refused": "rejected", "partial": "partial", "transitions": "transitions",
    "max_drawdown": "drawdown", "peak": "peak", "trough": "trough",
}


def verify_inputs(root):
    observed = {}
    for line in (ROLE / "inputs.sha256").read_text(encoding="utf-8").splitlines():
        expected, relative = line.split(maxsplit=1)
        path = root / relative
        need(path.is_file(), relative, "закрепленный файл отсутствует", "UNKNOWN")
        observed[relative] = hashlib.sha256(path.read_bytes()).hexdigest()
        need(expected == observed[relative], relative, "SHA-256 отличается от закрепленной версии")
    return observed


def read_data(root):
    data = {}
    for name in ROW_COUNTS:
        relative = SHARED / f"{name}.csv"
        with (root / relative).open(encoding="utf-8", newline="") as stream:
            data[name] = list(csv.DictReader(stream))
        need(len(data[name]) == ROW_COUNTS[name], str(relative), "число строк отличается от описи", "UNKNOWN")
    return data


def read_json(root, relative):
    return json.loads((root / relative).read_text(encoding="utf-8"))


def compare_r67(books, reference):
    key = "measures.json"
    need(reference["status"] == "OK" and reference["last_common"] == END,
         key, "в источнике нет общего годового участка", "UNKNOWN")
    need({book["model"] for book in books} == set(BOOKS), key, "требуются три книги")
    for book in books:
        model = book["model"]
        other = reference["accounts"][model]
        for field, control_field in CONTROL_FIELDS.items():
            saved = other.get(control_field)
            label = f"{key}/{model}/{control_field}"
            need(saved is not None, label, "нет контрольной величины", "UNKNOWN")
            value = F(saved) if isinstance(book[field], F) else saved
            need(book[field] == value, label, "расходится с годовой квитанцией R67")
        need(book["batches"] == 12, f"{key}/{model}", "ожидаются 12 партий")


def calculate(root: Path) -> tuple[dict[str, Any], dict[str, list[dict[str, Any]]]]:
    receipt: dict[str, Any] = dict(
        base_revision=BASE, source_annual_revision=ANNUAL, role="sol_1", fee_bp_per_side=FEE_BP,
        scope="PLAN_CLOSE_3_DEVELOPMENT_US", adaptive_at_s01_10bp="UNKNOWN",
        annual_var="UNKNOWN", annual_es="UNKNOWN", strict_source_transition="STOP",
        actual_liquidity_and_payments="UNKNOWN",
    )
    try:
        receipt["inputs_sha256"] = verify_inputs(root)
        manifest = read_json(root, SHARED / "manifest.json")
        need(manifest["annual"] == ANNUAL, "shared/manifest.json/annual", "отличается годовая версия")
        checked = audit(read_data(root))
        if checked["status"] != "OK":
            return dict(receipt, status=checked["status"], issues=checked["issues"]), {}
        tables = diagnostics(checked)
        reference = read_json(root, CONTROL / "measures.json")
        compare_r67(tables["books"], reference)
        boundary = read_json(root, CONTROL / "nominal_boundary.json")
        need(boundary["last_common"] == END, "nominal_boundary.json/last_common", "отличается последняя общая дата")
    except Defect as error:
        return dict(receipt, status=error.status, issues=[error.issue]), {}
    receipt.update(
        status="OK", issues=[], common_end=checked["dates"][-1], start=checked["dates"][0],
        verified_rows=ROW_COUNTS, two_way_nav_checks=len(checked["batches"]), r67_totals="MATCH",
        raw_orders=len(checked["executions"]), filled_orders=sum(book["filled"] for book in tables["books"]),
        refusals=sum(book["refused"] for book in tables["books"]),
        scenario_boundary=boundary,
        r67_log_gap_bp={row["pair"]: reference["pairs"][row["pair"]]["log_growth_gap_bp"] for row in tables["limits"]},
    )
    return receipt, {"batches": checked["batches"], **tables}


def as_text(value):
    return str(value) if isinstance(value, F) else value


def write_results(destination, receipt, tables):
    destination.mkdir(parents=True, exist_ok=False)
    for name, rows in tables.items():
        if rows:
            with (destination / f"{name}.csv").open("w", encoding="utf-8", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=tuple(rows[0]), lineterminator="\n")
                writer.writeheader()
                writer.writerows({key: as_text(value) for key, value in row.items()} for row in rows)
    (destination / "receipt.json").write_text(
        json.dumps(receipt, default=as_text, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    (destination / "section.md").write_text(section(receipt, tables), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    receipt, tables = calculate(args.root)
    write_results(args.destination, receipt, tables)
    return 0 if receipt["status"] == "OK" else 1


if __name__ == "__main__":
    raise SystemExit(main())
