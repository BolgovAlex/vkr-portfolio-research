"""Bound cash release dates over the four unresolved clearing sessions."""

import argparse
from datetime import date
import json
from pathlib import Path

from tools.s04_calendar_addendum.build import OLD, OUT, ROOT, digest, read
from tools.s04_next.build import LAST_TRADE
from tools.s04_next.calendar import calendar_releases


def compute():
    evidence = json.loads((OUT / "verification.json").read_bytes())
    for name, expected in evidence["input_sha256"].items():
        if digest(ROOT / name) != expected:
            raise ValueError(f"Unexpected frozen input: {name}")
    sources = json.loads((OUT / "sources.json").read_bytes())
    unresolved = {date.fromisoformat(day) for day in sources["remaining_inferred_dates"]}
    rows = read(OLD / "daily_calendar.csv")
    market = tuple(date.fromisoformat(row["date"]) for row in rows if row["xnys_trading_session"] == "1")
    closed = tuple(date.fromisoformat(row["date"]) for row in rows
                   if row["candidate_standard_equity_settlement_day"] == "1")
    assert unresolved <= set(market) and not unresolved.intersection(closed)
    late = calendar_releases(market, closed, LAST_TRADE)
    early = calendar_releases(market, tuple(sorted(unresolved.union(closed))), LAST_TRADE)
    assert early.keys() == late.keys()
    assert all(early[day].settlement_date <= late[day].settlement_date
               and early[day].session_distance <= late[day].session_distance for day in late)
    original = read(OLD / "trade_dates.csv")
    assert len(original) == len(late)
    for row in original:
        release = late[date.fromisoformat(row["trade_date"])]
        assert str(release.settlement_date) == row["candidate_settlement_date"]
        assert str(release.first_open_with_proceeds) == row["candidate_first_open_with_proceeds"]

    monthly = {date.fromisoformat(row["trade_date"]) for row in read(OLD / "month_end_application.csv")}
    changed = [day for day in late if early[day] != late[day]]
    return {
        "unknown_clearing_sessions": sorted(map(str, unresolved)),
        "compared_trade_dates": len(late),
        "changed_trade_dates": len(changed),
        "monthly_trade_dates": len(monthly),
        "changed_monthly_trade_dates": len(monthly.intersection(changed)),
        "max_market_sessions_earlier": max(late[day].session_distance - early[day].session_distance for day in late),
        "affected": [{"trade_date": str(day),
                      "settlement_earliest": str(early[day].settlement_date),
                      "settlement_latest": str(late[day].settlement_date),
                      "proceeds_first_open_earliest": str(early[day].first_open_with_proceeds),
                      "proceeds_first_open_latest": str(late[day].first_open_with_proceeds)}
                     for day in changed],
        "frozen_inputs": evidence["input_sha256"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    payload = json.dumps(compute(), indent=2) + "\n"
    with args.output.open("x", encoding="utf-8") as stream:
        stream.write(payload)


if __name__ == "__main__":
    main()
