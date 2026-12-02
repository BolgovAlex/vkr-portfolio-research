"""Check the reported Livent and Kontoor lots against their distribution ratios."""

from argparse import ArgumentParser
import csv
from decimal import Decimal, ROUND_HALF_UP
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
SOURCES = HERE / "vshp_2019_sources.json"
PREVIOUS = HERE / "corpus_2020_result.json"
MARKS = HERE.parents[2] / "completion/m03_quote_bridge/valuation_marks.csv"
RESULT = HERE / "vshp_2019_result.json"
HALF_THOUSANDTH = Fraction(1, 2000)


def reconcile_quantity(case):
    ratio = Fraction(case["child_per_parent"])
    acquired = Fraction(case["acquired_shares"])
    predicted = case["parent_shares_reported"] * ratio
    lower = (acquired - HALF_THOUSANDTH) / ratio
    upper = (acquired + HALF_THOUSANDTH) / ratio
    if not lower <= case["parent_shares_reported"] < upper or upper - lower >= 1:
        raise ValueError("The parent holding does not uniquely explain the rounded acquisition")
    whole, residual = divmod(predicted, 1)
    return {"predicted_child_shares_exact": str(predicted), "whole_child_shares": whole,
            "fractional_remainder_exact": str(residual)}


def audit():
    sources = json.loads(SOURCES.read_bytes())
    prior = json.loads(PREVIOUS.read_bytes())
    livent = sources["livent"]
    kontoor = sources["kontoor"]
    key = livent["disposal_date"], f"CUSIP.{livent['child_cusip']}"
    with MARKS.open(newline="") as stream:
        row, = (mark for mark in csv.DictReader(stream) if (mark["date"], mark["security_id"]) == key)
    if row["scope"] != "valuation_only" or row["execution_allowed"] != "False":
        raise ValueError("Unexpected scope for the Livent valuation")
    livent_close = Decimal(row["nominal_close_usd"])
    livent_marks = livent_close * Decimal(livent["disposed_shares"])
    livent_consideration = Decimal(livent["disposal_consideration_usd"])
    if (livent["acquired_shares"] != livent["disposed_shares"] or
            livent["acquisition_cost_usd"] != livent["disposal_cost_usd"] or
            livent_consideration - Decimal(livent["disposal_cost_usd"]) != Decimal(livent["realized_gain_usd"])):
        raise ValueError("Livent rows do not reconcile as one aggregate reported position")
    fund = livent["march_fund_valuation"]
    fund_value = livent_close * fund["shares"]
    if fund_value.quantize(Decimal(1), rounding=ROUND_HALF_UP) != Decimal(fund["reported_value_usd"]):
        raise ValueError("The month-end fund valuation and the development mark differ")
    annual = livent["annual_reconciliation"]
    if (annual["acquisition_date"] != livent["acquisition_date"] or annual["disposal_date"] != livent["disposal_date"] or
            annual["actual_cost_usd"] != livent["disposal_cost_usd"] or
            annual["consideration_usd"] != livent["disposal_consideration_usd"]):
        raise ValueError("Annual and quarterly Livent transaction dates or amounts differ")
    annual_shares, quarterly_shares = Decimal(annual["shares"]), Decimal(livent["disposed_shares"])
    two_decimal_shares = Decimal("0.01")

    kontoor_quantity = reconcile_quantity(kontoor)
    residual = Fraction(kontoor_quantity["fractional_remainder_exact"])
    disposed = Fraction(kontoor["disposed_shares"])
    if not disposed - HALF_THOUSANDTH <= residual < disposed + HALF_THOUSANDTH:
        raise ValueError("Kontoor disposal is inconsistent with the implied residual")
    consideration = Fraction(kontoor["disposal_consideration_usd"])
    lower, upper = ((consideration - Fraction(1, 2)) / residual, (consideration + Fraction(1, 2)) / residual)
    comparison, = (row for row in prior["ktb_house_vs_irs"]["comparisons"]
                   if row["object_id"] == "201923179349100447")
    pair, = comparison["pairs_ignoring_reported_quantities_if_cross_date_rate_is_common"]
    old_rate = pair["usd_per_share"]
    prior_lower = Fraction(old_rate["lower_inclusive"])
    prior_upper = Fraction(old_rate["upper_exclusive"])

    return {
        "sha256": {path.name: sha256(path.read_bytes()).hexdigest() for path in (SOURCES, PREVIOUS, MARKS)},
        "livent": {
            **reconcile_quantity(livent),
            "quarterly_minus_annual_shares": str(quarterly_shares - annual_shares),
            "reported_share_counts_equal_at_two_decimals": (
                quarterly_shares.quantize(two_decimal_shares, rounding=ROUND_HALF_UP)
                == annual_shares.quantize(two_decimal_shares, rounding=ROUND_HALF_UP)
            ),
            "fund_valuation_at_development_close_before_rounding_usd": str(fund_value),
            "position_valuation_at_disposal_close_usd": str(livent_marks),
            "reported_consideration_minus_position_valuation_usd": str(livent_consideration - livent_marks),
        },
        "kontoor": {
            **kontoor_quantity,
            "acquired_minus_disposed_as_reported_shares": str(Fraction(kontoor["acquired_shares"]) - disposed),
            "conditional_disposal_rate_usd": {"lower_inclusive": str(lower), "upper_exclusive": str(upper)},
            "contains_conditional_house_irs_cross_date_rate_interval": lower <= prior_lower < prior_upper <= upper,
        },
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
