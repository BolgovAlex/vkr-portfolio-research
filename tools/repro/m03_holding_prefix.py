"""Replay the M03 holding edition and test a late price shock on live book state."""

import argparse
import gzip
import hashlib
import json
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import pandas as pd

from tools.s09 import m03_long_common as common
from tools.s09 import m03_long_holding_edition as holding
from tools.s09 import wide_2020_risk_gate as gate


METHODS = ("markowitz", "kelly")
SIGNAL = date(2018, 3, 29)
SHOCK = date(2018, 4, 2)
CHECK_THROUGH = date(2018, 4, 5)
ISSUE = "CUSIP.00287Y109"
EXPECTED_PRICE = Decimal("91.46")
SHOCKED_PRICE = Decimal("109.752")
ARCHIVE_SHA256 = "cda3ab071d8091688673f5c8bcde7f13824492dc5e4c1a221445f121890e7fcd"


def check_price_shock(
    method, normal, inputs, settings, design_at, evaluation_seed, grid, config,
    profile, raw_chooser, run_ledger,
):
    altered, plan = gate.through(inputs, settings, CHECK_THROUGH)
    marks = altered[0].copy()
    row = pd.Timestamp(SHOCK), ISSUE
    field = gate.replay.joint.MARK
    assert Decimal(str(marks.at[row, field])) == EXPECTED_PRICE
    marks.at[row, field] = float(SHOCKED_PRICE)
    assert Decimal(str(marks.at[row, field])) == SHOCKED_PRICE
    altered = (marks, *altered[1:])
    seed_days = {evaluation_seed(day): day for day in altered[2]}
    with patch.object(gate, "choose_orders", raw_chooser):
        fresh_chooser = common.development.schedule_hook(profile, config, seed_days, {})
    with patch.object(gate, "choose_orders", fresh_chooser):
        changed = run_ledger(method, altered, plan, design_at, evaluation_seed, grid, config, profile)

    normal_trace, _, normal_days, normal_decisions = normal
    changed_trace, changed_check, changed_days, changed_decisions = changed
    assert normal_trace[0]["unknown"] is None and changed_trace[0]["unknown"] is None
    assert changed_days[-1]["date"] == CHECK_THROUGH
    prefix_counts = {}
    for index, name in ((1, "order_batches"), (2, "fills"), (3, "ledger_marks")):
        expected = [entry for entry in normal_trace[index] if entry[0] <= SIGNAL]
        assert expected == [entry for entry in changed_trace[index] if entry[0] <= SIGNAL], name
        prefix_counts[name] = len(expected)
    days_before = [entry for entry in normal_days if entry["date"] <= SIGNAL]
    assert days_before == [entry for entry in changed_days if entry["date"] <= SIGNAL]
    # Post-trade fields on the signal belong to the next session.
    decisions_before = {}
    for day, (weights, record) in normal_decisions.items():
        if day <= SIGNAL:
            newer_weights, newer_record = changed_decisions[day]
            earlier = {k: v for k, v in record.items() if k != "after_trade" or day < SIGNAL}
            newer = {k: v for k, v in newer_record.items() if k != "after_trade" or day < SIGNAL}
            assert earlier == newer and weights == newer_weights, day
            decisions_before[day] = earlier
    assert set(changed_decisions) == set(decisions_before)
    assert Decimal(changed_check["maximum_nav_error_usd"]) == 0

    before = [entry for entry in normal_trace[2] if entry[:2] == (SHOCK, ISSUE)]
    assert len(before) == 1 and before[0][2] > 0 and before[0][3] == EXPECTED_PRICE
    assert all(entry[:2] != (SHOCK, ISSUE) for entry in changed_trace[2])
    submitted = next(orders for day, _, orders in changed_trace[1] if day == SIGNAL)
    purchase = next(order for order in submitted if order[0] == ISSUE)
    assert purchase[1] == before[0][2] and SHOCKED_PRICE > purchase[2]
    base_after = next(row for row in normal_days if row["date"] == SHOCK)
    new_after = next(row for row in changed_days if row["date"] == SHOCK)
    assert base_after["nav_usd"] != new_after["nav_usd"]
    return {
        **prefix_counts, "decisions": len(decisions_before),
        "reconciled_marks": len(days_before),
        "signal_positions": decisions_before[SIGNAL]["signal_positions"],
        "signal_settled_cash_usd": str(days_before[-1]["settled_cash_usd"]),
        "signal_dividend_receivables_usd": str(days_before[-1]["dividend_receivables_usd"]),
        "signal_nav_usd": str(days_before[-1]["nav_usd"]),
        "original_filled_shares": str(before[0][2]),
        "buy_limit_usd": str(purchase[2]),
        "stressed_filled_shares": "0",
        "baseline_nav_on_shock_usd": str(base_after["nav_usd"]),
        "stressed_nav_on_shock_usd": str(new_after["nav_usd"]),
        "stressed_reconciled_through": CHECK_THROUGH.isoformat(),
        "stressed_maximum_nav_error_usd": changed_check["maximum_nav_error_usd"],
    }


def run():
    archive_bytes = (common.OUT / "holding_edition.json.gz").read_bytes()
    assert hashlib.sha256(archive_bytes).hexdigest() == ARCHIVE_SHA256
    archive = json.loads(gzip.decompress(archive_bytes))
    run_ledger, raw_chooser = gate.ledger_case, gate.choose_orders
    shocks = {}

    def inspect(method, inputs, settings, design_at, seed, grid, config, profile):
        normal = run_ledger(method, inputs, settings, design_at, seed, grid, config, profile)
        if method in METHODS and date.fromisoformat(settings["last_session"]) >= CHECK_THROUGH:
            assert method not in shocks
            shocks[method] = check_price_shock(
                method, normal, inputs, settings, design_at, seed, grid, config,
                profile, raw_chooser, run_ledger,
            )
        return normal

    with patch.object(gate, "ledger_case", inspect):
        baseline = holding.run()
    assert set(shocks) == set(METHODS)
    assert baseline["completed_common_months"] == archive["completed_common_months"] == 24
    assert baseline["coverage"] == archive["coverage"]
    for method, expected in archive["methods"].items():
        actual = baseline["methods"][method]
        for key in ("daily_common", "orders_common", "fills_common"):
            assert actual[key] == expected[key], (method, key)
    return {
        "reference_archive_sha256": ARCHIVE_SHA256,
        "baselines_exact": sorted(archive["methods"]),
        "common_months": baseline["completed_common_months"],
        "common_marks": baseline["common_marks"],
        "cutoff_signal": SIGNAL.isoformat(),
        "price_shock": {
            "date": SHOCK.isoformat(), "security_id": ISSUE, "changed_rows": 1,
            "original_usd": str(EXPECTED_PRICE), "stressed_usd": str(SHOCKED_PRICE),
        },
        "checks": shocks,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    result = run()
    with args.output.open("x") as output:
        json.dump(result, output, indent=2, ensure_ascii=False, allow_nan=False)
        output.write("\n")


if __name__ == "__main__":
    main()
