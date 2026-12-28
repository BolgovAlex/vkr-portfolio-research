"""Проверить использование выручки в следующей заявке штатного учета."""

import csv
import json
from argparse import ArgumentParser
from datetime import date
from decimal import Decimal as D
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

import pandas as pd

from integration import corporate_events_i1 as ledger
from tools.data_foundation import s04_close_replay as engine

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
PROTOCOL_SHA256 = "140e4cabd34db9516a903e926ed8edc099436e36b402a931bf414a2b822b325a"
SESSION_DATES = (
    "2021-01-28",
    "2021-01-29",
    "2021-02-01",
    "2021-02-02",
    "2021-02-03",
    "2021-02-04",
    "2021-02-05",
)
POLICY = "one_position"


def check_hash(path, expected):
    data = path.read_bytes()
    assert sha256(data).hexdigest() == expected, path
    return data


def calendar(protocol):
    path = ROOT / "research/stages/s04/next/trade_dates.csv"
    data = check_hash(path, protocol["calendar_sha256"])
    matches = [
        row
        for row in csv.DictReader(data.decode().splitlines())
        if row["trade_date"] == protocol["sale_execution"]
    ]
    (row,) = matches
    assert row["candidate_settlement_date"] == protocol["candidate_settlement"]
    assert (
        row["candidate_first_open_with_proceeds"]
        == protocol["candidate_first_open_with_proceeds"]
    )
    return row


def run_case(protocol, release):
    days = tuple(map(date.fromisoformat, SESSION_DATES))
    prices = {key: D(value) for key, value in protocol["prices_usd"].items()}
    clocks = {day: pd.Timestamp(f"{day}T21:00:00Z") for day in days}
    marks = pd.DataFrame(
        [
            (pd.Timestamp(day), key, value)
            for day in days
            for key, value in prices.items()
        ],
        columns=["date", "security_id", "nominal_close_candidate_usd"],
    ).set_index(["date", "security_id"])
    decisions = {}
    for index, day in enumerate(days[:-1]):
        target = "A" if index == 0 else "B"
        signal_at = clocks[day] + pd.Timedelta(minutes=5)
        assert clocks[day] < signal_at < clocks[days[index + 1]]
        decisions[day] = pd.DataFrame(
            {
                "security_id": [target],
                "close_nominal_candidate_usd": [prices[target]],
                "signal_at_utc": [signal_at],
                "next_scheduled_session": [pd.Timestamp(days[index + 1])],
            }
        )
    instruments = [ledger.Instrument(key, key) for key in prices]
    sale_execution = date.fromisoformat(protocol["sale_execution"])
    inputs = (
        marks,
        {},
        decisions,
        clocks,
        {sale_execution: release},
        {},
        set(),
        {(day, key) for day in days for key in prices},
        instruments,
        (),
    )
    plan = {
        "initial_capital_usd": protocol["initial_usd"],
        "risky_weight": protocol["target_risky_weight"],
        "limit_band": protocol["limit_band"],
        "last_signal": str(days[-2]),
        "last_session": protocol["end"],
        "controls": {POLICY: 1},
    }
    original = engine.order_batch
    observed = {}

    def record_order(
        snapshot, signal, nav, available, policy, plan, fee, *, round_limits
    ):
        day = signal["signal_at_utc"].iloc[0].date()
        orders = original(
            snapshot,
            signal,
            nav,
            available,
            policy,
            plan,
            fee,
            round_limits=round_limits,
        )
        observed[str(day)] = {
            "settled_usd": str(available),
            "sale_receivable_usd": str(snapshot.cash - available),
            "nav_usd": str(nav),
            "target": signal["security_id"].iloc[0],
            "orders": [[key, str(qty), str(limit)] for key, qty, limit in orders],
        }
        return orders

    with patch.object(engine, "order_batch", record_order):
        summary, _, fills, daily = engine.replay(
            plan,
            inputs,
            start=days[0],
            policy=POLICY,
            bps=protocol["commission_bps"],
        )
    assert not summary["unknown"] and not summary["refusals"]
    assert len(fills) == 3 and len(daily) == len(SESSION_DATES)
    a_buy, a_sell, b_buy = fills
    assert (a_buy[0], a_buy[1], a_buy[2]) == (days[1], "A", D(1))
    assert (a_sell[0], a_sell[1], a_sell[2]) == (sale_execution, "A", D(-1))
    assert b_buy[:3] == (days[days.index(release) + 1], "B", D(1))

    a_cost = prices["A"] * (1 + D(protocol["commission_bps"]) / 10000)
    proceeds = -a_sell[2] * a_sell[3] - a_sell[4]
    settled_before = D(protocol["initial_usd"]) - a_cost
    assert settled_before == D("4.9715") and proceeds == D("94.9715")
    for day in days[1 : days.index(release)]:
        report = observed[str(day)]
        assert report["target"] == "B"
        assert D(report["settled_usd"]) == settled_before
        assert not any(key == "B" for key, _, _ in report["orders"])
    assert D(observed[str(sale_execution)]["sale_receivable_usd"]) == proceeds
    release_order = observed[str(release)]
    assert D(release_order["settled_usd"]) == settled_before + proceeds
    assert (
        D(release_order["sale_receivable_usd"]) == 0
        and len(release_order["orders"]) == 1
    )

    final_cash = settled_before + proceeds - b_buy[2] * b_buy[3] - b_buy[4]
    assert daily[-1][1] == final_cash + prices["B"]
    assert daily[-1][2:] == (1, 0)
    return {
        "release": str(release),
        "decisions": observed,
        "fills": [list(map(str, row)) for row in fills],
        "daily_nav_usd": {str(day): str(nav) for day, nav, _, _ in daily},
        "proceeds_usd": str(proceeds),
        "ending_settled_cash_usd": str(final_cash),
        "ending_nav_usd": str(daily[-1][1]),
        "ending_positions": {"B": 1},
        "fee_usd": summary["total_fees_usd"],
        "nav_checks": summary["independent_nav_checks"],
    }


def run():
    protocol = json.loads(check_hash(HERE / "protocol.json", PROTOCOL_SHA256))
    check_hash(Path(engine.__file__), protocol["s04_replay_sha256"])
    check_hash(Path(ledger.__file__), protocol["ledger_sha256"])
    row = calendar(protocol)
    candidate = run_case(
        protocol, date.fromisoformat(row["candidate_first_open_with_proceeds"])
    )
    early = run_case(
        protocol, date.fromisoformat(protocol["diagnostic_earlier_release"])
    )
    assert candidate["fills"][:2] == early["fills"][:2]
    assert (
        candidate["fills"][-1][0] == "2021-02-05"
        and early["fills"][-1][0] == "2021-02-04"
    )
    for field in (
        "ending_settled_cash_usd",
        "ending_nav_usd",
        "ending_positions",
        "fee_usd",
    ):
        assert candidate[field] == early[field], field
    return {
        "status": "complete",
        "protocol_sha256": PROTOCOL_SHA256,
        "calendar": row,
        "frozen_calendar": candidate,
        "diagnostic_earlier_release": early,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    payload = (json.dumps(run(), ensure_ascii=False, indent=2) + "\n").encode()
    path = HERE / "result.json"
    if args.check:
        assert path.read_bytes() == payload
    else:
        path.write_bytes(payload)
    print(sha256(payload).hexdigest())


if __name__ == "__main__":
    main()
