"""Повтор независимой сверки фиксированных закрытий A27."""
import argparse
import csv
from decimal import Decimal, localcontext
import io
import json
from pathlib import Path
import subprocess
import sys

MODULE = Path(__file__).resolve().parent
sys.path.insert(0, str(MODULE))

from audit_a27 import audit_day, flows_for_day, quote_scope
from episodes import union_status
from inputs_a27 import MODELS, books, calendar, digest, event_scope, read_inputs
from ledger_a27 import audit_account
from market_a27 import events_at_dates, quotes_at_dates
from references_a27 import check_references, witnesses
from report_a27 import boundary_rows, episode_report


def calculate(repo):
    raw, revisions = read_inputs(repo)
    dates, sessions, executions, clearing = calendar(raw)
    by_model = books(raw, dates, executions)
    events = events_at_dates(raw, event_scope(by_model, dates))
    accounts, movements = {}, []
    for model in MODELS:
        accounts[model], model_moves = audit_account(by_model[model], dates, clearing, events)
        movements.extend(model_moves)
    held = quote_scope(accounts, dates)
    quotes = quotes_at_dates(raw, held)
    days, per_issue, flows, individual_flows = {}, {}, {}, {}
    closing_days = set(executions.values())
    for model in MODELS:
        book = by_model[model]
        prev = None
        for date in dates:
            account = accounts[model][date]
            prev_account = accounts[model][prev] if prev else None
            day, issues = audit_day(book, date, sessions[date], account, prev_account,
                                    quotes, date in executions, date in closing_days)
            key = model, date
            days[key], per_issue[key] = day, issues
            if prev:
                prior = model, prev
                flows[key], individual_flows[key] = flows_for_day(
                    book, days[prior], day, per_issue[prior], issues, account
                )
            prev = date
    matches, frozen, positions = check_references(raw, by_model, days, per_issue, accounts, executions, movements)
    evidence = witnesses(raw, days, per_issue, accounts, frozen, positions, movements)
    intervals, transitions, issue_days, summary = episode_report(dates, days, per_issue, executions)
    boundaries = boundary_rows(intervals, days, per_issue, flows, individual_flows)
    union = []
    for date in dates[1:]:
        union.append({"date": date, **{
            status: union_status(days[model, date][status] for model in MODELS)
            for status in ("stock_status", "name_status", "either_status")
        }})
    stops = []
    inspections = (
        ("account", days.values(), "proof", "proof_reasons"),
        ("daily_flow", flows.values(), "status", None),
        ("episode_boundary", boundaries, "proof", None),
        ("a25", matches, "status", "reasons"),
        ("witness", evidence, "status", None),
    )
    for source, entries, status, reason in inspections:
        for item in entries:
            if item[status] == "exact":
                continue
            stops.append({
                "stage": source, "status": item[status], "book": item["book"],
                "date": item.get("date", item.get("execution")), "security_id": item.get("security_id", ""),
                "reason": item.get(reason) or "|".join(f"{key}={value}" for key, value in item.items()
                                                     if key.endswith("_diff_usd") and value) or item[status],
            })
    tables = {
        "initial": [days[model, dates[0]] for model in MODELS],
        "daily": [days[model, date] for model in MODELS for date in dates[1:]],
        "positions": [row for children in per_issue.values() for row in children.values()],
        "daily_flow": list(flows.values()),
        "issue_flow": [row for children in individual_flows.values() for row in children.values()],
        "episodes": intervals, "episode_boundaries": boundaries, "new_excess": transitions, "issue_days": issue_days,
        "union_days": union, "summary": summary, "cash_events": movements, "a25_checks": matches,
        "witnesses": evidence, "stops": stops,
    }
    receipt = {
        "revisions": revisions, "pinned_inputs": len(raw), "calendar_sessions": len(dates) - 1,
        "positive_position_rows": sum(bool(r["quantity"]) for r in tables["positions"]),
        "held_dated_close_keys": len(quotes), "a25_position_pairs": sum(r["positions_a25"] for r in matches),
        "a25_stage_rows": len(matches) * 2, "submissions": 465,
        "archived_fills": sum(len(fills) for book in by_model.values() for fills in book.fills.values()),
        "new_engine_or_optimizer_calls": 0,
    }
    return tables, receipt


def decimal_text(number):
    if not number:
        return "0"
    text = format(number, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


def cell(value):
    if isinstance(value, Decimal):
        return decimal_text(value)
    if isinstance(value, bool):
        return int(value)
    return value


def encode_csv(rows, default_fields=()):
    fields = rows[0].keys() if rows else default_fields
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({key: cell(value) for key, value in row.items()})
    return out.getvalue().encode()


def calculate_files(repo):
    with localcontext() as context:
        context.prec = 100
        tables, receipt = calculate(repo)
    encoded = {f"{name}.csv": encode_csv(rows, ("stage", "status", "book", "date", "security_id", "reason"))
               for name, rows in tables.items()}
    receipt["files"] = {name: {"sha256": digest(encoded[f"{name}.csv"]), "rows": len(rows)}
                        for name, rows in tables.items()}
    receipt["result"] = ("STOP" if any(r["status"] == "STOP" for r in tables["stops"])
                         else "UNKNOWN" if tables["stops"] else "PASS")
    encoded["receipt.json"] = (json.dumps(receipt, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()
    return encoded, receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    operation = parser.add_mutually_exclusive_group(required=True)
    operation.add_argument("--out", type=Path)
    operation.add_argument("--check", action="store_true")
    args = parser.parse_args()
    repo = subprocess.check_output(["git", "-C", str(MODULE), "rev-parse", "--show-toplevel"], text=True).strip()
    files, receipt = calculate_files(repo)
    if args.check:
        results = MODULE / "output"
        mismatches = [name for name, data in files.items() if not (results / name).is_file()
                      or (results / name).read_bytes() != data]
        if mismatches or set(files) != {p.name for p in results.iterdir()}:
            raise SystemExit(f"STOP: опубликованный набор отличается: {', '.join(mismatches)}")
    else:
        results = args.out
        results.mkdir(parents=True, exist_ok=True)
        for name, data in files.items():
            (results / name).write_bytes(data)
    print(f"{receipt['result']} вычисление A27, {len(files)} файлов, "
          f"{receipt['files']['daily']['rows']} закрытий, {receipt['files']['initial']['rows']} начальные строки, "
          f"{receipt['files']['stops']['rows']} STOP/UNKNOWN")


if __name__ == "__main__":
    main()
