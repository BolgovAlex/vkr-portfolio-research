"""Проверка 36 фиксированных пакетов A25 из Git."""
import argparse
import csv
from decimal import Decimal, localcontext
from fractions import Fraction
import io
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from cash_a25 import ZERO, ledger_evidence
from inputs_a25 import (
    MODELS, ROOT, archived_packets, calendar, csv_rows, digest, market_scope, match_observed,
    need, read_inputs, unique,
)
from market_inputs import load_market
from math_a25 import NAME, PATH, STAGES, STAGE_FIELDS, evaluate, observed_metrics, replay_transitions, stamp


def csv_bytes(rows, columns=None):
    if columns is None:
        need(bool(rows), "Отсутствуют строки таблицы")
        columns = list(rows[0])
    with io.StringIO(newline="") as output:
        writer = csv.DictWriter(output, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows({k: format(v, "f") if isinstance(v, Decimal) else v for k, v in row.items()}
                         for row in rows)
        return output.getvalue().encode()


def verify_hq(packet, result, observed, controls):
    key = packet.model, packet.signal
    match_observed(packet, observed_metrics(result), observed[key])
    start = result["start"]
    base = controls[(*key, "start")]
    for field, measured in (("nav_usd", start["nav_usd"]), ("risky_slack_usd", start["risk_slack_usd"]),
                            ("name_slack_usd", start["name_slack_usd"])):
        need(Fraction(base[field]) == Fraction(measured), f"{key}: исходный контроль HQ {field}")
    hq = result["hq_marks_fee"]
    for field, value in (("risky_slack_usd", hq["risk_slack_usd"]), ("name_slack_usd", hq["name_slack_usd"])):
        need(Fraction(value) >= Fraction(controls[(*key, "box_mark")][field]), f"{key}: граница HQ {field}")
        if all(t.submitted == t.qty for t in packet.trades):
            need(Fraction(value) == Fraction(controls[(*key, "full_mark")][field]), f"{key}: полный пакет HQ {field}")


def order_rows(packet):
    return [
        {**stamp(packet), "security_id": t.sid, "held_at_signal": t.held, "signed_order": t.submitted,
         "status": t.status, "archived_fill": t.qty, "signal_mark_usd": t.mark, "order_limit_usd": t.limit,
         "fill_price_usd": t.price, "commission_usd": t.fee,
         "status_source": "A22 and original book",
         "refusal_reason": "not_recorded_per_order" if not t.qty else ""}
        for t in packet.trades if t.submitted
    ]


def stage_rows(packet, result):
    return [
        {
            **stamp(packet), "stage": key, "status": row["status"], "reason": row["reason"],
            "signal_decision_at_utc": packet.signal_at, "execution_close_at_utc": packet.close_at,
            "execution_quote_available_at_utc": packet.close_available_at,
            "mark_reference": "execution_close" if key == "close" else "signal",
            **{name: row[name] for name in STAGE_FIELDS},
        }
        for key in STAGES for row in (result[key],)
    ]


def issue_rows(packet, result, opening, closing, positions):
    rows = []
    for t in packet.trades:
        source = opening[t.sid]
        end_mark = closing.get(t.sid, {})
        end_units = positions.get(t.sid, 0) if positions is not None else None
        row = {
            **stamp(packet), "security_id": t.sid, "held_at_signal": t.held, "archived_fill": t.qty,
            "units_fixed_quantities": t.held + t.qty, "verified_close_units": end_units,
            "signal_mark_usd": t.mark, "signal_mark_source": source["source"],
            "signal_mark_anchor": source["anchor"], "signal_mark_reason": source["reason"],
            "close_mark_usd": end_mark.get("price"), "close_mark_source": end_mark.get("source"),
            "close_mark_anchor": end_mark.get("anchor"),
        }
        old_slack = None
        for key in PATH:
            value = result[key]
            if value["status"] == "exact":
                slack = value["name_slacks"].get(t.sid, NAME * value["nav_usd"])
                mark = value["values"].get(t.sid, ZERO)
            else:
                slack, mark = None, None
            row[f"{key}_equity_usd"] = mark
            row[f"{key}_10pct_slack_usd"] = slack
            if key != "start":
                row[f"{key}_change_in_slack_usd"] = (
                    slack - old_slack if slack is not None and old_slack is not None else None
                )
            old_slack = slack
        rows.append(row)
    for sid in set(positions or {}) - {t.sid for t in packet.trades}:
        need(False, f"{packet.model} {packet.signal}: выпуск после события требует отдельной привязки {sid}")
    return rows


def summary_rows(stages, transitions):
    rows = []
    for model in (*MODELS, "all_models"):
        for key in STAGES:
            scoped = [x for x in stages if x["stage"] == key and (model == "all_models" or x["model"] == model)]
            exact = [x for x in scoped if x["status"] == "exact"]
            changed = [x for x in transitions if x["stage"] == key
                       and (model == "all_models" or x["model"] == model)]
            row = {
                "model": model, "stage": key, "packets": len(scoped), "packets_exact": len(exact),
                "packets_unknown": len(scoped) - len(exact),
                "stock_excess_packets": sum(x["risk_slack_usd"] < 0 for x in exact),
                "name_excess_packets": sum(x["name_slack_usd"] < 0 for x in exact),
                "issue_packet_excesses": sum(x["issue_exceedances"] for x in exact),
            }
            for label, constraint in (("stock", "stocks_80pct"), ("name", "any_issue_10pct")):
                for kind in ("initial_excess", "new_excess", "cured"):
                    row[f"{label}_{kind}"] = (
                        sum(x["constraint"] == constraint and x["transition"] == kind for x in changed)
                        if key != "hq_marks_fee" else None
                    )
            row["worst_issue_switches"] = None
            if key in PATH[1:]:
                earlier = PATH[PATH.index(key) - 1]
                prior = {(x["model"], x["signal"]): x for x in stages if x["stage"] == earlier}
                row["worst_issue_switches"] = sum(
                    x["worst_issue"] != prior[(x["model"], x["signal"])]["worst_issue"]
                    for x in exact if prior[(x["model"], x["signal"])]["status"] == "exact"
                )
            rows.append(row)
    return rows


def calculate(repo, priority_only=False):
    with localcontext() as context:
        context.prec = 60
        return _calculate(repo, priority_only)


def _calculate(repo, priority_only):
    raw, revisions = read_inputs(repo)
    sessions, executions, clearing = calendar(raw)
    packets, books, observed = archived_packets(raw, sessions, executions)
    signal_keys, daily_keys, held_by_day = market_scope(packets, books, sessions)
    admitted, daily, events = load_market(raw, signal_keys, daily_keys, held_by_day)
    snapshot_days = set(executions) | set(executions.values())
    evidence = {k: ledger_evidence(book, events, sessions, clearing, snapshot_days) for k, book in books.items()}
    controls = unique((r for r in csv_rows(raw["limits"]) if r["rule"] == "archive"),
                      lambda x: (x["model"], x["signal"], x["scenario"]), "Пределы HQ")
    stages, orders, issues, transitions, cash_events, decomposition, stops = [], [], [], [], [], [], []
    for packet in packets[:4] if priority_only else packets:
        result, opening, marks, positions, changes, components = evaluate(
            packet, admitted, daily, evidence[packet.model],
        )
        verify_hq(packet, result, observed, controls)
        decomposition.append(components)
        stages.extend(stage_rows(packet, result))
        orders.extend(order_rows(packet))
        issues.extend(issue_rows(packet, result, opening, marks, positions))
        transitions.extend(replay_transitions(packet, result, components))
        cash_events.extend(changes)
        for name in STAGES:
            if result[name]["status"] != "exact":
                stops.append({**stamp(packet), "stage": name, "status": "UNKNOWN",
                              "reason": result[name]["reason"]})
    if priority_only:
        return {"stages.csv": csv_bytes(stages), "decomposition.csv": csv_bytes(decomposition)}
    need(len(stages) == 36 * len(STAGES) and len(orders) == 465
         and sum(bool(r["archived_fill"]) for r in orders) == 442, "Полнота A25")
    summary = summary_rows(stages, transitions)
    output = {
        "orders.csv": csv_bytes(orders), "stages.csv": csv_bytes(stages),
        "issues.csv": csv_bytes(issues), "transitions.csv": csv_bytes(transitions),
        "decomposition.csv": csv_bytes(decomposition), "summary.csv": csv_bytes(summary),
        "cash_events.csv": csv_bytes(cash_events, (
            "model", "signal", "execution", "type", "effective_date", "security_id", "units_before_ex",
            "usd_per_share", "amount_usd", "original_date", "payable_or_release", "source",
        )),
        "stops.csv": csv_bytes(stops, ("model", "signal", "execution", "stage", "status", "reason")),
    }
    receipt = {
        "task": "R17 / Sol 2 / A25",
        "source_revisions": revisions, "input_manifest_sha256": digest((ROOT / "inputs.json").read_bytes()),
        "outputs_sha256": {name: digest(raw) for name, raw in output.items()},
        "submitted": 465, "filled": 442, "unfilled": 23, "hq_observed_matches": 36,
        "signal_mark_keys": len(admitted), "daily_mark_keys": len(daily),
        "closing_stop_rows": sum(x["stage"] == "close" for x in stops), "all_stop_rows": len(stops),
        "scope": "Fixed archived model fills and first session close. No new trading or strategy results.",
        "actual_execution_and_cash": "UNKNOWN",
        "summary": [x for x in summary if x["model"] == "all_models"],
    }
    output["receipt.json"] = (json.dumps(receipt, sort_keys=True, indent=2) + "\n").encode()
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=ROOT)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--check", action="store_true")
    modes.add_argument("--priority", action="store_true")
    modes.add_argument("--out", type=Path)
    opt = parser.parse_args()
    outputs = calculate(opt.repo.resolve(), opt.priority)
    if opt.priority:
        sys.stdout.write(outputs["decomposition.csv"].decode())
        return
    if opt.check:
        destination = ROOT / "output"
        need({x.name for x in destination.iterdir()} == set(outputs), "Состав выпуска")
        for name, blob in outputs.items():
            need((destination / name).read_bytes() == blob, f"Разошелся файл выпуска {name}")
    else:
        opt.out.mkdir()
        for name, blob in outputs.items():
            (opt.out / name).write_bytes(blob)
    for name, blob in sorted(outputs.items()):
        print(digest(blob), name)
    receipt = json.loads(outputs["receipt.json"])
    print(f"PASS A25: 36 фиксированных пакетов, 465 подач, 442 исполнения, 23 отказа, "
          f"STOP закрывающих оценок {receipt['closing_stop_rows']}")


if __name__ == "__main__":
    main()
