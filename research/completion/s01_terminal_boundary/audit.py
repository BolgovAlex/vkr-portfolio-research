"""Проверь календарь терминальной оценки по закрепленным входам S01."""

import csv
import hashlib
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]


def checked_path(receipt):
    path = ROOT / receipt["path"]
    if hashlib.sha256(path.read_bytes()).hexdigest() != receipt["sha256"]:
        raise ValueError(f"Изменился вход {receipt['path']}")
    return path


def rows(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def audit():
    plan = json.loads((HERE / "protocol.json").read_text(encoding="utf-8"))
    paths = {key: checked_path(receipt) for key, receipt in plan["inputs"].items()}
    freeze = json.loads(paths["freeze"].read_text(encoding="utf-8"))["reserved"]
    calendar = rows(paths["calendar"])
    release = rows(paths["release"])
    settlement = rows(paths["settlement"])

    for key in ("scheduled_signals", "minimum_primary_width",
                "minimum_common_completed_months", "execution_fee_bps_per_side"):
        assert plan[key] == freeze[key], key
    assert freeze["admission"] is False and freeze["selected_candidate"] is None
    assert freeze["hypothesis_status"] == "not_evaluated"
    assert plan["status"] == "prepared_for_future_freeze"
    assert plan["reserved_outcomes_read"] is False

    signals = [row["signal"] for row in calendar]
    assert signals == sorted(set(signals)) and len(signals) == plan["scheduled_signals"]
    assert signals[0] == freeze["first_scheduled_signal"]
    assert signals[-1] == freeze["last_scheduled_signal"]
    assert [(row["signal"], row["opening"]) for row in calendar] == [
        (row["signal_date"], row["scheduled_trade_date"]) for row in release
    ]
    marks = [row["opening"] for row in calendar] + [calendar[-1]["ending_mark"]]
    assert marks == sorted(set(marks)) and len(marks) == plan["scheduled_boundaries"]
    assert marks[1:] == [row["ending_mark"] for row in calendar]
    assert [row["ending_rule"] for row in calendar] == (
        ["next_scheduled_close"] * (len(calendar) - 1) + ["proposed_terminal"]
    )
    assert all(int(row["published_strict_paths"]) == 0 for row in calendar)
    assert all(int(row["strict_execution_cash_paths"]) == 0 for row in release)
    assert plan["strict_admitted_intervals"] == 0

    last = plan["last_interval"]
    assert (signals[-1], *marks[-2:]) == (last["signal"], last["first_mark"], last["terminal_mark"])
    assert last["terminal_mark_kind"] == "closing_nav"
    assert last["additional_signal"] is False and last["forced_liquidation"] is False
    assert release[-1]["standard_lag"] == "1"
    trading = [row["date"] for row in settlement if row["xnys_trading_session"] == "1"]
    eligible = [row["date"] for row in settlement if row["candidate_standard_equity_settlement_day"] == "1"]
    start, end = marks[-2:]
    assert trading == sorted(set(trading)) and eligible == sorted(set(eligible))
    assert min(day for day in trading if day.startswith(end[:7])) == end
    assert sum(start <= day <= end for day in trading) == last["trading_sessions_including_both_marks"]
    assert end in eligible
    standard_settlement = min(day for day in eligible if day > end)
    assert last["standard_settlement_if_trade_at_terminal"] == standard_settlement
    first_open = min(day for day in trading if day > standard_settlement)
    assert last["first_open_with_standard_sale_proceeds_if_trade_at_terminal"] == first_open
    observations = {row["date"]: int(row["observed_cns_rows"]) for row in settlement}
    assert all(observations[day] > 0 for day in (end, standard_settlement, first_open))
    print(f"{len(signals)} интервалов, {len(marks)} границ, строгий допуск 0 из {len(signals)}")


if __name__ == "__main__":
    audit()
