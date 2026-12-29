"""Материалы R100 на двух выданных таблицах архивных оценок"""

import csv
import hashlib
import json
import sys
from collections import Counter
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

if __name__ == "__main__" and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from r100_sol4_analysis import bridge, close_row, pairs
from r100_sol4_demo import render_demo
from r100_sol4_inputs import BASE_SHA, BOOKS, MONTHS, SCOPE, YEARS, Issue, Month, read
from r100_sol4_math import DEMO_RATES, FEES, SLIPPAGE
from r100_sol4_report import section

CLOSE_FIELDS = ("year", "month", "model", "b", "f", "slip_micro", "fee_micro", "overstatement_micro", "value_micro")
BRIDGE_FIELDS = ("year", "model", "once_log_bp", "repeated_log_bp", "error_bp")


def collect(root: Path) -> tuple[dict[str, list[dict]], dict, dict]:
    source, failures = {}, {}
    for table in ("months", "end"):
        try:
            source[table] = read(root, table)
        except Issue as error:
            source[table] = {}
            failures[table] = error
    months, unusable = {}, {}
    rows, focus = [], {}
    for y, model in BOOKS:
        for m in MONTHS:
            key = y, model, m
            raw = source["months"].get(key)
            state = None
            if raw is not None:
                try:
                    state = Month.read(raw, y, m)
                except Issue as error:
                    unusable[key] = error
                else:
                    months[key] = state
            for b in SLIPPAGE:
                for f in FEES:
                    record = close_row((*key, b, f), state, source["end"].get((y, model, b, f)),
                                       unusable.get(key, failures.get("months")))
                    rows.append(record)
                    if (b, f) == DEMO_RATES:
                        focus[key] = record
    paired = [r for y in YEARS for m in MONTHS for r in pairs(y, m, focus)]
    bridges, monthly_bridges = [], []
    for y, model in BOOKS:
        try:
            result, timeline = bridge(y, model, months, focus)
        except Issue as error:
            result, timeline = {"year": y, "model": model, "status": error.status, "reason": error.reason}, []
        bridges.append(result)
        monthly_bridges.extend(timeline)
    tables = {"close": rows, "monthly_pairs": paired, "bridge": bridges, "bridge_months": monthly_bridges}

    checked = Counter(r.get("year_end_check") or "UNKNOWN" for r in rows if r["month"] == 12)
    issue_counts = {table: dict(Counter(r["status"] if "status" in r else r["month_status"] for r in data))
                    for table, data in tables.items()}
    good_bridges = [r for r in bridges if r.get("error_bp")]
    good_pairs = [r for r in paired if r.get("change_log_bp")]
    biggest_error = min(good_bridges, key=lambda a: Decimal(a["error_bp"]), default=None)
    biggest_correction = max(good_pairs, key=lambda a: abs(Decimal(a["change_log_bp"])), default=None)
    high_additive_error = max((r for r in rows if r.get("overstatement_micro")),
                              key=lambda a: Fraction(a["overstatement_micro"]), default=None)
    counts_known = (len(months) == len(BOOKS) * len(MONTHS)
                    and all(m.submitted is not None and m.recorded is not None for m in months.values()))
    statuses = {r["status"] for data in (rows, paired, bridges) for r in data}
    manifest = root / SCOPE / "sol_4.sha256"
    stats = {
        "role": "sol_4", "status": "OK" if statuses == {"OK"} and checked == {"PASS": 270} else "PARTIAL" if months else "STOP",
        "base_sha": BASE_SHA, "manifest_sha256": hashlib.sha256(manifest.read_bytes()).hexdigest() if manifest.is_file() else "UNKNOWN",
        "scope": "US_FIXED_ARCHIVE_ALTERNATIVE_SINGLE_EXIT", "row_counts": {name: len(data) for name, data in tables.items()},
        "status_counts": issue_counts, "year_end_controls": dict(checked), "focus_rates_bp": DEMO_RATES,
        "pair_sign_changes_at_focus": sum(r.get("changed_sign") == 1 for r in paired),
        "largest_monthly_pair_change": biggest_correction, "largest_repeated_cost_error": biggest_error,
        "largest_additive_rate_overstatement": high_additive_error,
        "missing_execution_records": sum(m.submitted - m.recorded for m in months.values()
                                         if m.submitted is not None and m.recorded is not None) if counts_known else "UNKNOWN",
        "source_issues": {name: {"status": e.status, "reason": e.reason} for name, e in failures.items()},
        "actual_execution": "UNKNOWN", "actual_spendable_cash": "UNKNOWN", "market_admission": "STOP",
    }
    return tables, stats, months


def run(root: Path, out: Path) -> None:
    tables, stats, months = collect(root)
    out.mkdir()
    required = {"close": CLOSE_FIELDS, "bridge": BRIDGE_FIELDS}
    for name, rows in tables.items():
        fields = list(dict.fromkeys([*required.get(name, ()), *(k for r in rows for k in r)]))
        with (out / f"{name}.csv").open("w", newline="", encoding="utf-8") as file:
            writer = csv.DictWriter(file, fieldnames=fields, lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    (out / "summary.json").write_text(json.dumps(stats, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (out / "section.md").write_text(section(stats, tables), encoding="utf-8")
    (out / "demo.html").write_text(render_demo(months, tables["close"]), encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Использование: run.py КОРЕНЬ НОВЫЙ_КАТАЛОГ")
    run(Path(sys.argv[1]), Path(sys.argv[2]))
