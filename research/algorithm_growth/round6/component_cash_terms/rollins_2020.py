"""Check external-holder Rollins split amounts against the development mark."""

from argparse import ArgumentParser
import csv
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
SOURCES = HERE / "rollins_2020_sources.json"
MARKS = HERE.parent / "dated_basis_marks" / "valuation_marks.csv"
RESULT = HERE / "rollins_2020_result.json"
HALF_DOLLAR = Fraction(1, 2)


def split_checkpoint(holder, ratio):
    acquired = Fraction(holder["acquisition_shares"])
    basis = Fraction(holder["acquisition_cost_usd"])
    prior_year = holder.get("prior_year")
    if prior_year is not None:
        acquired += Fraction(prior_year["shares"])
        basis += Fraction(prior_year["actual_cost_usd"])

    whole, residual = divmod(acquired * ratio, 1)
    if whole != Fraction(holder["year_end_shares"]) or residual != Fraction(holder["disposed_shares"]):
        raise ValueError("The conditional split quantity does not match the two reported quantities")
    predicted_basis = basis - Fraction(holder["actual_cost_at_disposal_usd"])
    reported_basis = Fraction(holder["year_end_actual_cost_usd"])
    difference = reported_basis - predicted_basis
    half_width = HALF_DOLLAR * (3 + (prior_year is not None))
    return {
        "conditional_old_shares": str(acquired),
        "whole_shares_after_split": whole,
        "residual_shares": str(residual),
        "conditional_remaining_basis_from_reported_rows_usd": str(predicted_basis),
        "reported_year_end_minus_conditional_remaining_basis_usd": str(difference),
        "compatible_with_independent_nearest_dollar_rounding": abs(difference) < half_width,
    }


def audit():
    sources = json.loads(SOURCES.read_bytes())
    issuer = sources["issuer"]
    iowa = sources["iowa_mutual"]
    holders = (iowa, sources["vshp"])
    key = issuer["ex_distribution_date"], f"CUSIP.{issuer['cusip']}"
    with MARKS.open(newline="") as stream:
        mark, = (row for row in csv.DictReader(stream) if (row["date"], row["security_id"]) == key)
    if mark["scope"] != "valuation_only" or mark["execution_allowed"] != "False":
        raise ValueError("The closing mark is required to remain valuation only")

    ratio = Fraction(issuer["new_shares_per_old_share"])
    intervals = []
    for holder in holders:
        residual = Fraction(holder["disposed_shares"])
        if holder["disposal_date_as_reported"] != key[0]:
            raise ValueError("The external holder row does not match the observed date")
        amount = Fraction(holder["consideration_usd"])
        basis = Fraction(holder["actual_cost_at_disposal_usd"])
        if amount - basis != Fraction(holder["realized_gain_usd"]):
            raise ValueError("The proceeds and basis do not reproduce the reported gain")
        intervals.append(((amount - HALF_DOLLAR) / residual, (amount + HALF_DOLLAR) / residual))

    common_lower = max(lower for lower, _ in intervals)
    common_upper = min(upper for _, upper in intervals)
    close = Fraction(mark["nominal_close_usd"])
    amount_at_close = close * Fraction(iowa["disposed_shares"])
    return {
        "sha256": {path.name: sha256(path.read_bytes()).hexdigest() for path in (SOURCES, MARKS)},
        "conditional_split_checkpoints_if_reported_lots_kept_their_rights": {
            key: split_checkpoint(sources[key], ratio) for key in ("iowa_mutual", "vshp")
        },
        "same_reported_date_holders": [holder["legal_holder"] for holder in holders],
        "conditional_common_rate_if_reports_rounded_to_nearest_dollar": {
            "lower_inclusive": str(common_lower),
            "upper_exclusive": str(common_upper),
        },
        "development_nominal_close_usd": str(close),
        "nominal_valuation_of_half_share_usd": str(amount_at_close),
        "nominal_value_nearest_whole_dollar_usd": int(amount_at_close + HALF_DOLLAR),
        "nominal_close_can_explain_both_reported_amounts_under_nearest_dollar_rounding": (
            common_lower <= close < common_upper
        ),
        "reported_amount_minus_nominal_value_usd": str(Fraction(iowa["consideration_usd"]) - amount_at_close),
        "strategy_settled_cash_availability_date": None,
        "model_execution_keys_added": 0,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    payload = (json.dumps(audit(), indent=2) + "\n").encode()
    if args.check:
        if payload != RESULT.read_bytes():
            raise SystemExit(f"{RESULT.name} differs")
        print(f"{RESULT.name}: byte-for-byte match")
    else:
        print(payload.decode(), end="")


if __name__ == "__main__":
    main()
