"""Арифметика лимитов, шагов цены и комиссии на архиве R98"""

import csv
import hashlib
import json
import sys
from collections import Counter, defaultdict
from dataclasses import replace
from pathlib import Path

if __name__ == "__main__" and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from r98_sol4_analysis import costs_at, groups_10, illustrative_pair, limit_row, price_boundary
from r98_sol4_inputs import BOOKS, ORDER_KEY, SCOPE, SOURCE_SHA, Book, Issue, Order, book, read
from r98_sol4_math import CONTROL_BP, Costs, aggregate, cost, fields
from r98_sol4_report import section

KEYS = {
    "orders": ORDER_KEY, "packets": ("year", "model", "month"), "years": ("year", "model"),
    "controls": ("year", "model", "month", "bp"), "domain": ("year", "model"),
}
LIMIT_HEADER = ("year", "model", "signal", "security_id", "status", "last_bp", "first_bad_cents")
COST_HEADER = ("year", "model", "bp", "exact_price_micro", "tick_extra_micro", "fee_delta_micro",
               "total_extra_micro", "conflicts", "first_fail_date")


def _bad(issue: Issue) -> dict:
    return {"status": issue.status, "reason": issue.reason}


def _stop_cost(key, b, issue):
    return {"year": key[0], "model": key[1], "bp": b, **_bad(issue), "scope": "UNAVAILABLE"}


def _book_results(source, issues, limits, orders_by_book):
    costs, annual, witnesses, price_events, groups = [], [], [], [], []
    complete, groups_by_book = {}, {}
    for key in BOOKS:
        y, m = key
        label = {"year": y, "model": m}
        try:
            errors = issues.get(key, [])
            if errors:
                raise next((e for e in errors if e.status == "STOP"), errors[0])
            book_input = book(key, orders_by_book[key], source["years"], source["packets"], source["controls"], source["domain"])
        except Issue as issue:
            annual.append({**label, **_bad(issue)})
            costs.extend(_stop_cost(key, b, issue) for b in CONTROL_BP)
            continue
        try:
            result, ties = price_boundary(key, book_input)
        except Issue as issue:
            annual.append({**label, **_bad(issue)})
            book_input = replace(book_input, joint_status="UNKNOWN", joint_last=None)
        else:
            annual.append(result)
            witnesses.extend(ties)
        complete[key] = book_input
        for rate in CONTROL_BP:
            try:
                result, events = costs_at(key, book_input, rate)
            except Issue as issue:
                result, events = _stop_cost(key, rate, issue), []
            costs.append(result)
            price_events.extend(events)
            if rate == 10:
                scope = result["scope"] if result["status"] == "OK" else "MECHANICAL"
                groups_by_book[key] = scope
                groups.extend(groups_10({**label, "scope": scope}, book_input.orders))
    available_orders = [r for value in complete.values() for r in value.orders]
    pooled_scope = "CONDITIONAL" if len(complete) == len(BOOKS) and all(v == "CONDITIONAL" for v in groups_by_book.values()) else "MECHANICAL"
    groups.extend(groups_10({"year": "POOLED", "model": "ALL", "scope": pooled_scope, "books": len(complete)}, available_orders))
    examples = illustrative_pair(complete)
    for row in examples:
        row["scope"] = groups_by_book[row["year"], row["model"]]
    return complete, {
        "limits": limits, "costs": costs, "annual_limits": annual, "binding_orders": witnesses,
        "price_groups_10bp": groups, "first_price_conflicts": price_events, "example_pair": examples,
    }


def calculate(root: Path) -> tuple[dict[str, list[dict]], dict]:
    source, source_errors = {}, {}
    for name, keys in KEYS.items():
        try:
            source[name] = read(root, name, keys)
        except Issue as issue:
            source[name], source_errors[name] = {}, issue
    issues, orders_by_book, limits = defaultdict(list), defaultdict(list), []
    for key in BOOKS:
        issues[key].extend(source_errors[name] for name in ("orders", "packets", "years") if name in source_errors)
    for key, raw in sorted(source["orders"].items(), key=lambda item: (BOOKS.index(item[0][:2]), item[0][2], item[0][3])):
        try:
            o = Order.read(raw)
        except Issue as issue:
            issues[key[:2]].append(issue)
            limits.append(dict(zip(ORDER_KEY, key, strict=True)) | _bad(issue))
        else:
            orders_by_book[key[:2]].append(o)
            limits.append(limit_row(key[:2], o))

    complete, tables = _book_results(source, issues, limits, orders_by_book)
    good_ten = [r for r in tables["costs"] if r["bp"] == 10 and r["status"] == "OK"]
    pooled = aggregate(cost(o.execution.close, o.execution.quantity, 10)
                       for value in complete.values() for o in value.orders if o.execution is not None)
    if len(good_ten) == len(complete) and good_ten:
        once_total = sum(r["one_sum_price_micro"] for r in good_ten)
        once_gap = pooled.rounded - once_total
    else:
        once_total = once_gap = None
    status = "OK" if (not source_errors and len(complete) == len(BOOKS) and
                      all(r["status"] == "OK" for t in ("annual_limits", "costs") for r in tables[t]) and
                      all(r.get("joint_status") != "UNKNOWN" for r in tables["annual_limits"])) else "PARTIAL" if limits else "STOP"
    manifest = root / SCOPE / "sol_4.sha256"
    stats = {
        "role": "sol_4", "status": status, "base_sha": SOURCE_SHA,
        "manifest_sha256": hashlib.sha256(manifest.read_bytes()).hexdigest() if manifest.is_file() else "UNKNOWN",
        "scope": "US_FIXED_ARCHIVE_RECORDS", "sources": {name: _bad(issue) for name, issue in source_errors.items()},
        "submissions": len(limits), "limit_statuses": dict(Counter(r["status"] for r in limits)),
        "books_available": len(complete), "bounds": tables["annual_limits"],
        "ten_bp_mechanical": {**fields(pooled), "one_sum_price_per_book_micro": once_total,
                              "one_sum_gap_per_book_micro": once_gap,
                              "buy_fee_delta_micro": sum(r["buy_fee_delta_micro"] for r in good_ten),
                              "sell_fee_delta_micro": sum(r["sell_fee_delta_micro"] for r in good_ten),
                              "conditional_books": [f"{r['year']}/{r['model']}" for r in good_ten if r["scope"] == "CONDITIONAL"]},
        "example": tables["example_pair"], "controls": CONTROL_BP, "actual_execution": "UNKNOWN",
        "actual_cash_spendability": "UNKNOWN", "market_admission": "STOP",
    }
    return tables, stats


def run(root: Path, out: Path) -> None:
    tables, stats = calculate(root)
    out.mkdir()
    required = {"limits": LIMIT_HEADER, "costs": COST_HEADER}
    for name, rows in tables.items():
        columns = list(dict.fromkeys([*required.get(name, ()), *(k for row in rows for k in row)])) or ["year", "model"]
        with (out / f"{name}.csv").open("w", newline="", encoding="utf-8") as file:
            writer = csv.DictWriter(file, fieldnames=columns, lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    (out / "summary.json").write_text(json.dumps(stats, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (out / "section.md").write_text(section(stats, tables), encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Использование: run.py КОРЕНЬ НОВЫЙ_КАТАЛОГ")
    run(Path(sys.argv[1]), Path(sys.argv[2]))
