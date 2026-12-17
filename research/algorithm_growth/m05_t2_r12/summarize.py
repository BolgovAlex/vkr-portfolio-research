"""Свести 87 повторов и три принятые книги T1 для штаба."""

import argparse
import csv
import os
from collections import Counter
from fractions import Fraction
from pathlib import Path

from research.algorithm_growth.m05_t2_r11b.primary_table import laws

from replay_selected import T1, assert_file, digest_file, load_json, load_targets, require, save, validate_attempt


SOL_TABLE = Path("research/algorithm_growth/m05_t2_r11b/evidence/t2_status.csv")
SOL_TABLE_SHA = "823bf36073dfb645316ada302f1efa03f1d7f5439c0e06897ea7cdfc334a0258"
T1_SHA = "9f5a0951c23c00cc56c655fea00a7db703aa1c21c010cf13e3a7e6fdbc96ef58"


def t1_evidence(sol, books):
    results = sol / T1 / "evidence/results.json"
    assert_file(results, T1_SHA)
    evidence = {}
    for book in load_json(results)["results"]:
        tag = book["book"]
        method, mask = tag.split("-", 1)
        key = f"2018-04-30/0/{method}/{mask}"
        assert_file(books / f"{tag}.trace.json", book["trace_sha256"])
        assert_file(books / f"{tag}.witness.json", book["witness_sha256"])
        evidence[key] = book
    require(len(evidence) == 3, "Ожидаются три разные книги T1")
    return evidence


def update_actual(row, metrics, status, trace_sha, witness_sha, adapter):
    parts = {
        "nav_usd": "nav_usd", "equity_usd": "marked_positions_usd",
        "R_usd": "dividend_receivables_usd", "settled_cash_usd": "settled_cash_usd",
        "unsettled_sales_usd": "unsettled_sales_usd", "fees_usd": "fees_usd",
        "turnover_from_fees_usd": "turnover_usd", "loss_after_writeoff_usd": "loss_after_writeoff_usd",
    }
    row.update({name: metrics[column] for name, column in parts.items()})
    row.update(
        status=status, trace_seen_sha256=trace_sha, witness_sha256=witness_sha, adapter_commit=adapter,
        paid_claims=metrics["paid_claims"], open_claims=metrics["open_claims"],
        orders=metrics.get("orders", ""), fills=metrics.get("fills", ""),
    )
    require(
        Fraction(row["nav_usd"]) == sum(Fraction(row[name]) for name in
                                      ("equity_usd", "R_usd", "settled_cash_usd", "unsettled_sales_usd"))
        and (Fraction(row["loss_after_writeoff_usd"]) <= 10000) == (status == "PASS"),
        f"Неверные компоненты {row['key']}",
    )


def scan(run, target, adapter):
    attempts = sorted((run / target.dirname).glob("attempt-[0-9][0-9][0-9]"))
    calls = confirmed_calls = 0
    latest = None
    for attempt in attempts:
        called = (attempt / "call.json").exists()
        calls += called
        if not (attempt / "result.json").exists():
            latest = None
            continue
        latest = validate_attempt(attempt, target, adapter)
        require(latest["engine_calls"] == called, f"Несогласованный счетчик {target.key}")
        confirmed_calls += latest["engine_calls"]
    return latest, len(attempts), calls, confirmed_calls


def summarize(args):
    inputs = load_json(args.run / "inputs.json")
    adapter = inputs["adapter_commit"]
    queue = {target.key: target for target in load_targets(args.base, args.hq, args.sol)}
    accepted = t1_evidence(args.sol, args.t1_books)
    assert_file(args.sol / SOL_TABLE, SOL_TABLE_SHA)
    with (args.sol / SOL_TABLE).open(encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file))
    require({row["key"] for row in rows} == set(accepted) | queue.keys() and len(rows) == 90, "Состав 90 ключей")
    counts = Counter()
    attempts_total = call_markers = confirmed_calls = 0
    for row in rows:
        key = row["key"]
        row.update(
            trace_seen_sha256="", witness_sha256="", adapter_commit="", protocol_sha256="",
            paid_claims="", open_claims="", orders="", fills="", attempt_count=0, engine_calls=0,
            first_failed_step="", error_type="", command="", archive_nav_usd=row["nav_usd"],
            archive_equity_usd=row["equity_usd"],
        )
        if key in accepted:
            data = accepted[key]
            require(row["trace_sha256"] == data["trace_sha256"], key)
            update_actual(row, data, "PASS", data["trace_sha256"], data["witness_sha256"],
                          load_json(args.sol / T1 / "evidence/inputs.json")["adapter_revision"])
            row["basis"] = "Принятая выписка и независимая денежная сверка T1"
            continue
        target = queue[key]
        row["protocol_sha256"] = target.report["protocol_sha256"]
        latest, attempts, calls, confirmed = scan(args.run, target, adapter)
        row.update(attempt_count=attempts, engine_calls=calls)
        attempts_total += attempts
        call_markers += calls
        confirmed_calls += confirmed
        if latest and latest["status"] in {"PASS", "FAIL"}:
            update_actual(row, latest["metrics"], latest["status"], latest["trace_sha256"],
                          latest["witness_sha256"], adapter)
            row["basis"] = "Штатная трасса и связанная выписка T2"
        else:
            row.update(
                nav_usd="", equity_usd="", fees_usd="", turnover_from_fees_usd="",
                first_failed_step=latest["step"] if latest else "interrupted" if attempts else "not_started",
                error_type=latest.get("error_type", "") if latest else "",
                command=f"replay_selected.py --through {target.ordinal}",
                trace_seen_sha256=latest.get("trace_sha256", "") if latest else "",
                basis=f"Квитанции попыток {target.dirname} в приватном журнале",
            )
        counts[row["status"]] += 1
    require(sum(counts.values()) == 87, "Состав T2")
    overall = dict(Counter(row["status"] for row in rows))
    summary = {
        "counts": {label: overall.get(label, 0) for label in ("PASS", "FAIL", "UNKNOWN")},
        "t2_counts": {label: counts[label] for label in ("PASS", "FAIL", "UNKNOWN")},
        "attempts": attempts_total,
        "confirmed_engine_calls": confirmed_calls, "call_markers": call_markers,
        "calls_without_result": call_markers - confirmed_calls,
        "accepted_t1": len(accepted),
        "distinct_trace_sha256": len({row["trace_sha256"] for row in rows}),
        "universal_cap_20": "FAIL" if overall.get("FAIL") else "UNKNOWN" if overall.get("UNKNOWN") else "PASS",
        "highest_verified_loss_usd": str(max(Fraction(row["loss_after_writeoff_usd"])
                                             for row in rows if row["status"] != "UNKNOWN")),
    }
    bounds = laws(rows)
    args.out.mkdir(mode=0o700)
    table = args.out / "t2_status.csv"
    with table.open("x", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    save(args.out / "law_bounds.json", bounds)
    summary["t2_status_sha256"] = digest_file(table)
    summary["law_bounds_sha256"] = digest_file(args.out / "law_bounds.json")
    save(args.out / "summary.json", summary)
    print(summary)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("base", "hq", "sol", "t1-books", "run", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    os.umask(0o077)
    summarize(parser.parse_args())
