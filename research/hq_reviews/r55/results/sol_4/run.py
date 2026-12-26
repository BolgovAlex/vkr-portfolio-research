"""R55 Sol 4, точная арифметика издержек на закрепленных количествах."""

import argparse
import csv
import json
import sys
from collections import defaultdict
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from chart import write_chart
from concessions import concession_tables
from pair_costs import analyze_pairs
from source import (
    BASE, DIGESTS, FEES, MICRO_PER_CENT, MODELS, SCOPE, InputStop, load_funding, load_trades,
)
from steps import analyze_steps

COST_FIELDS = ("turnover_micro", "movement_micro", "fee_micro", "total_micro")


def trade_cost(trade, fee_bp):
    qty = trade["signed_qty"]
    units = abs(qty) * trade["price_cents"]
    movement = qty * (trade["price_cents"] - trade["mark_cents"]) * MICRO_PER_CENT
    fee = fee_bp * units
    return {
        "turnover_micro": MICRO_PER_CENT * units, "movement_micro": movement,
        "fee_micro": fee, "total_micro": movement + fee,
    }


def cost_tables(trades, funding):
    totals = defaultdict(list)
    date_side = defaultdict(list)
    lines = []
    for fee in FEES:
        for trade in trades:
            model, signal, date = trade["model"], trade["signal"], trade["execution"]
            qty = trade["signed_qty"]
            side = "BUY" if qty > 0 else "SELL"
            amounts = trade_cost(trade, fee)
            totals[model, fee].append(amounts)
            date_side[model, fee, signal, date, side].append(amounts)
            lines.append({
                "model": model, "fee_bp": fee, "signal": signal, "execution": date,
                "security_id": trade["security_id"], "symbol": trade["symbol"],
                "side": side, "shares": abs(qty), "mark_cents": trade["mark_cents"],
                "price_cents": trade["price_cents"], **amounts,
                "status": funding.at(model, fee, signal), "scope": SCOPE,
            })

    def sum_columns(rows):
        return {name: sum(row[name] for row in rows) for name in COST_FIELDS}

    summary = [
        {"model": model, "fee_bp": fee, **sum_columns(totals[model, fee]),
         "status": funding[model, fee], "scope": SCOPE}
        for model in MODELS for fee in FEES
    ]
    date_rows = [
        {"model": model, "fee_bp": fee, "signal": signal, "execution": date, "side": side,
         "orders": len(rows), **sum_columns(rows),
         "status": funding.at(model, fee, signal), "scope": SCOPE}
        for (model, fee, signal, date, side), rows in sorted(date_side.items())
    ]
    return {"costs.csv": summary, "cost_by_side.csv": date_rows, "cost_by_trade.csv": lines}


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def write_status(output, **options):
    source_state = {
        "base_sha": BASE, "scope": SCOPE, "input_sha256": DIGESTS,
        "real_execution": "UNKNOWN", "real_cash_availability": "UNKNOWN",
        "order_book_depth": "UNKNOWN", "s09_m2": "STOP",
        "third_packet": "PREPARATION_ONLY", "submission": "STOP", "s01_slots": "NOT_GRANTED",
        **options,
    }
    (output / "status.json").write_text(
        json.dumps(source_state, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


def build(root, output):
    output.mkdir(parents=True, exist_ok=True)
    try:
        trades = load_trades(root)
        funding = load_funding(root, trades)
    except (OSError, ValueError, KeyError) as error:
        write_status(output, analysis="STOP", reason=str(error))
        return 2

    step_tables, curves, targets, minimax_k, crossings = analyze_steps(trades)
    tables = {
        **cost_tables(trades, funding),
        **analyze_pairs(trades, funding),
        **concession_tables(trades),
        **step_tables,
        "funding_grid.csv": list(funding.grid()),
        "funding_limits.csv": list(funding.limits()),
    }
    for name, rows in tables.items():
        write_csv(output / name, rows)

    write_chart(output / "cent_steps.svg", curves, targets, minimax_k, crossings)
    write_status(output, analysis="PASS", saved_orders=len(trades), market_runs=0, new_decisions=0)
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    return build(args.repo, args.out)


if __name__ == "__main__":
    raise SystemExit(main())
