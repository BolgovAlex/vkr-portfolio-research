"""Attribute the published M07 paired log growth to signal-time SPY regimes."""

import argparse
import csv
import hashlib
import json
from datetime import datetime
from decimal import Decimal, localcontext
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
CALENDAR = "data/long_history/market/sessions.csv"
BENCHMARK = "data/release_v1/market_inputs/benchmark_daily.csv"
M07 = "research/completion/m07_development/summary.json"
INPUTS = {
    CALENDAR: "d3e827134a0ea25309a5406c259a0d95a63160e7384d037ecaaa77659da8d838",
    BENCHMARK: "907c321eccb99865784779d3776e6e69718456b877464d7933b1c858a5bf2f01",
    M07: "d838238edeca82f50d25447d67aab7a465cd3941fdc5be9d3fdcc6bcb4b0cd34",
}
LAST_DATE = "2020-12-31"
HISTORY = 252
THRESHOLDS = (Decimal("0.05"), Decimal("0.10"), Decimal("0.15"))
OMISSION = 3
TOLERANCE = Decimal("1e-38")


def rows_through(path, end):
    with path.open(newline="", encoding="utf-8") as source:
        previous = ""
        for row in csv.DictReader(source):
            day = row["date"]
            assert previous < day, (path, day)
            if day > end:
                break
            yield row
            previous = day


def market():
    calendar = list(rows_through(ROOT / CALENDAR, LAST_DATE))
    prices = {
        row["date"]: Decimal(row["adjusted_close"])
        for row in rows_through(ROOT / BENCHMARK, LAST_DATE)
    }
    assert all(value.is_finite() and value > 0 for value in prices.values())
    return calendar, prices


def signals_for_execution(calendar):
    executions = {}
    for index, (signal, next_session) in enumerate(zip(calendar, calendar[1:])):
        if signal["is_month_end"] == "True" and signal["signal_at_utc"]:
            executions[next_session["date"]] = index
    return executions


def assign_regimes(periods, calendar, prices, executions):
    assigned = []
    for period in periods:
        index = executions[period["start_after_execution"]]
        signal = calendar[index]
        signal_time = datetime.fromisoformat(signal["signal_at_utc"])
        history = calendar[index + 1 - HISTORY:index + 1]
        assert len(history) == HISTORY and history[-1] == signal
        assert all(datetime.fromisoformat(bar["daily_bar_available_at_utc"]) <= signal_time
                   for bar in history)
        prior = [prices[bar["date"]] for bar in history]
        peak = max(prior)
        drawdown = (peak - prior[-1]) / peak
        assert signal["date"] < period["start_after_execution"]
        assigned.append({
            **period,
            "signal_date": signal["date"], "signal_at_utc": signal_time.isoformat(),
            "first_benchmark_session": history[0]["date"],
            "last_benchmark_session": history[-1]["date"],
            "spy_drawdown_fraction": str(drawdown),
        })
    return assigned


def group(deltas):
    total = sum(deltas, Decimal(0))
    return {
        "complete_intervals": len(deltas),
        "kelly_higher_intervals": sum(value > 0 for value in deltas),
        "log_difference_sum": str(total) if deltas else None,
        "mean_log_difference": str(total / len(deltas)) if deltas else None,
    }


def compare(case, calendar, prices, executions):
    periods = assign_regimes(case["complete_post_execution_periods"], calendar, prices, executions)
    deltas = [Decimal(period["candidate_minus_control_log"]) for period in periods]
    assert all(abs(Decimal(p["candidate_log"]) - Decimal(p["control_log"]) - d) <= TOLERANCE
               for p, d in zip(periods, deltas, strict=True))
    complete = sum(deltas)
    opening = Decimal(case["initial_cash_to_first_execution_log_difference"])
    terminal = Decimal(case["last_execution_to_terminal_log_difference"])
    full = Decimal(case["full_log_wealth_difference"])
    assert abs(complete - Decimal(case["post_execution_period_log_difference_sum"])) <= TOLERANCE
    assert abs(opening + complete + terminal - full) <= TOLERANCE

    by_threshold = {}
    for threshold in THRESHOLDS:
        stressed, remaining = [], []
        for period, delta in zip(periods, deltas, strict=True):
            values = stressed if Decimal(period["spy_drawdown_fraction"]) >= threshold else remaining
            values.append(delta)
        assert abs(sum(stressed) + sum(remaining) - complete) <= TOLERANCE
        by_threshold[str(threshold)] = {"at_or_above": group(stressed), "below": group(remaining)}

    kept_sums = [complete - sum(deltas[start:start + OMISSION])
                 for start in range(len(deltas) + 1 - OMISSION)]
    return {
        "periods": periods, "by_spy_drawdown_threshold": by_threshold,
        "initial_log_contribution": str(opening), "complete_log_contribution": str(complete),
        "terminal_log_contribution": str(terminal), "full_log_difference": str(full),
        "omit_contiguous": {
            "omitted_intervals": OMISSION, "locations": len(kept_sums),
            "minimum_remaining_log_sum": str(min(kept_sums)),
            "maximum_remaining_log_sum": str(max(kept_sums)),
            "locations_with_remaining_positive_sum": sum(value > 0 for value in kept_sums),
        },
    }


def run():
    for path, digest in INPUTS.items():
        assert hashlib.sha256((ROOT / path).read_bytes()).hexdigest() == digest, path
    prior = json.loads((ROOT / M07).read_bytes())
    assert prior["net_commission_bps_per_trade_side"] == 3
    assert not prior["reserved_outcome_files_read"]
    calendar, prices = market()
    executions = signals_for_execution(calendar)
    with localcontext() as context:
        context.prec = 64
        main = compare(prior["development_kelly_vs_markowitz"], calendar, prices, executions)
        technical = {
            day: compare(case, calendar, prices, executions)
            for day, case in prior["separate_technical_2020_by_pvh_date"].items()
        }
    assert len(main["periods"]) == 24
    assert set(technical) == {"2020-03-03", "2020-03-19"}
    assert technical["2020-03-03"] == technical["2020-03-19"]
    assert len(technical["2020-03-03"]["periods"]) == 11
    return {
        "reference_commit": "ad4dccfb5a7ddda1f81d7483075dedca274099bc",
        "inputs_sha256": INPUTS, "last_market_session_consumed": calendar[-1]["date"],
        "benchmark_history_sessions": HISTORY, "base_drawdown_threshold": "0.10",
        "fee_bps_per_side": prior["net_commission_bps_per_trade_side"],
        "reserved_policy_outcomes_read": False, "development": main,
        "technical_2020": technical["2020-03-03"], "identical_pvh_branches": sorted(technical),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = run()
    with args.output.open("x", encoding="utf-8") as output:
        json.dump(result, output, indent=2, ensure_ascii=False, allow_nan=False)
        output.write("\n")


if __name__ == "__main__":
    main()
