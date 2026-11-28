"""Enumerate the paired circular bootstrap for the archived M04 cash comparison."""

import argparse
from decimal import Decimal, localcontext
from hashlib import sha256
from itertools import product
import json
from pathlib import Path

from tools.repro.m04_forecast_uncertainty import quantile


ROOT = Path(__file__).resolve().parents[2]
SOURCE = "research/completion/m07_development/summary.json"
SOURCE_SHA256 = "d838238edeca82f50d25447d67aab7a465cd3941fdc5be9d3fdcc6bcb4b0cd34"
BLOCK_LENGTHS = (6, 3)
TAIL_PROBABILITIES = (Decimal("0.025"), Decimal("0.975"))
TOLERANCE = Decimal("1e-38")


def exact_bootstrap(deltas, span):
    n = len(deltas)
    doubled = deltas + deltas
    lengths = [min(span, n - used) for used in range(0, n, span)]
    supports = [[sum(doubled[i:i + length]) for i in range(n)] for length in lengths]
    distribution = sorted(sum(selected) for selected in product(*supports))
    interval = [quantile(distribution, p) for p in TAIL_PROBABILITIES]
    return {
        "drawn_block_lengths": lengths,
        "equally_weighted_start_tuples": len(distribution),
        "complete_interval_sum_percentile_interval_95": [str(x) for x in interval],
        "includes_zero": interval[0] <= 0 <= interval[1],
    }


def omit_contiguous(deltas, count):
    sums = [sum(deltas[:start] + deltas[start + count:]) for start in range(len(deltas) - count + 1)]
    return {
        "omitted_intervals": count,
        "locations": len(sums),
        "minimum_remaining_log_growth": str(min(sums)),
        "maximum_remaining_log_growth": str(max(sums)),
        "locations_with_remaining_positive_sum": sum(value > 0 for value in sums),
    }


def run():
    raw = (ROOT / SOURCE).read_bytes()
    assert sha256(raw).hexdigest() == SOURCE_SHA256
    m07 = json.loads(raw)
    assert m07["net_commission_bps_per_trade_side"] == 3
    assert not m07["reserved_outcome_files_read"]
    cash = m07["separate_ml_attribution"]["net_kelly_pair"]
    assert (cash["control"], cash["candidate"]) == ("relative_fixed_blend", "relative_ml_joint")
    periods = cash["complete_post_execution_periods"]
    assert len(periods) == 11
    assert all(left["end_after_execution"] == right["start_after_execution"]
               for left, right in zip(periods, periods[1:]))
    assert periods[0]["start_after_execution"] == cash["first_scheduled_execution"]
    assert periods[-1]["end_after_execution"] == cash["last_scheduled_execution"]

    with localcontext() as context:
        context.prec = 64
        deltas = [Decimal(row["candidate_minus_control_log"]) for row in periods]
        assert all(abs(Decimal(row["candidate_log"]) - Decimal(row["control_log"]) - delta) <= TOLERANCE
                   for row, delta in zip(periods, deltas, strict=True))
        total = sum(deltas)
        opening = Decimal(cash["initial_cash_to_first_execution_log_difference"])
        tail = Decimal(cash["last_execution_to_terminal_log_difference"])
        full = Decimal(cash["full_log_wealth_difference"])
        assert abs(total - Decimal(cash["post_execution_period_log_difference_sum"])) <= TOLERANCE
        assert abs(opening + total + tail - full) <= TOLERANCE
        resamples = {str(span): exact_bootstrap(deltas, span) for span in BLOCK_LENGTHS}
        omissions = {str(count): omit_contiguous(deltas, count) for count in (1, 3)}

    return {
        "comparison": "ml_joint_minus_fixed_blend_inside_kelly",
        "analysis": "descriptive_paired_circular_block_bootstrap_after_original_evaluation",
        "units": "natural_log_growth_difference_sum",
        "reference_commit": "5e211161906b6e4c252d3063886aaef4f2421311",
        "inputs_sha256": {SOURCE: SOURCE_SHA256},
        "reserved_outcomes_read": False,
        "net_commission_bps_per_side": 3,
        "complete_intervals": len(periods),
        "intervals_with_ml_higher_growth": sum(delta > 0 for delta in deltas),
        "complete_interval_log_growth": str(total),
        "opening_log_contribution": str(opening),
        "terminal_log_contribution": str(tail),
        "full_log_growth": str(full),
        "full_terminal_nav_delta_usd": cash["candidate_minus_control_terminal_nav_usd"],
        "blocks": resamples,
        "omissions": omissions,
        "paired_intervals": periods,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = run()
    with args.output.open("x", encoding="utf-8") as output:
        json.dump(result, output, indent=2, allow_nan=False)
        output.write("\n")


if __name__ == "__main__":
    main()
