"""Reconcile reported Vontier holdings and compare Vontier and Viatris amounts."""

from argparse import ArgumentParser
from fractions import Fraction
from hashlib import sha256
import json
from math import ceil, floor
from pathlib import Path

from .audit import interval


HERE = Path(__file__).resolve().parent
SOURCES = HERE / "vshp_2020_sources.json"
CORPUS = HERE / "corpus_result.json"
ISSUER = HERE / "sources.json"
RESULT = HERE / "vshp_2020_result.json"
HALF_DOLLAR = Fraction(1, 2)
HALF_SHARE_REPORT_STEP = Fraction(1, 2000)
HALF_RATIO_REPORT_STEP = Fraction(1, 2000000)


def consideration_rate(amount, shares):
    return (amount - HALF_DOLLAR) / shares, (amount + HALF_DOLLAR) / shares


def viatris_position_checkpoint(pfe, vtrs):
    reported_child = Fraction(vtrs["upjohn_acquired_shares"])
    remaining_child = reported_child - Fraction(vtrs["disposed_shares_part_4"])
    if remaining_child != Fraction(vtrs["year_end_shares"]):
        raise ValueError("The Upjohn quantity less the Viatris fraction differs from the year-end holding")

    ratio = Fraction(pfe["approximate_child_ratio"])
    lower = (reported_child - HALF_SHARE_REPORT_STEP) / (ratio + HALF_RATIO_REPORT_STEP)
    upper = (reported_child + HALF_SHARE_REPORT_STEP) / (ratio - HALF_RATIO_REPORT_STEP)
    eligible_counts = list(range(floor(lower) + 1, ceil(upper)))

    opening, interim = pfe["year_end_2019"], pfe["q3_acquisition_row"]
    conditional_parent = opening["shares"] + interim["shares"]
    conditional_cost = opening["actual_cost_usd"] + interim["actual_cost_usd"]
    exact_form_quantity = conditional_parent * ratio
    if eligible_counts != [conditional_parent] or not (
            reported_child - HALF_SHARE_REPORT_STEP <= exact_form_quantity < reported_child + HALF_SHARE_REPORT_STEP):
        raise ValueError("The selected two Pfizer rows do not reproduce the rounded Upjohn amount")

    pfe_price = Fraction(pfe["illustrative_pfizer_ex_right_price_usd"])
    vtrs_value_per_pfe = ratio * Fraction(pfe["illustrative_viatris_when_issued_price_usd"])
    illustrative_allocation = conditional_cost * vtrs_value_per_pfe / (pfe_price + vtrs_value_per_pfe)
    cost_difference_from_reported_rows = vtrs["upjohn_acquisition_cost_usd"] - int(vtrs["actual_cost_part_4_usd"])
    reported_cost = vtrs["year_end_actual_cost_usd"]
    cost_rounded_overlap = (max(cost_difference_from_reported_rows - 1, reported_cost - HALF_DOLLAR),
                            min(cost_difference_from_reported_rows + 1, reported_cost + HALF_DOLLAR))
    return {
        "upjohn_less_reported_viatris_fraction_shares": str(remaining_child),
        "eligible_parent_if_ratio_and_child_quantity_were_rounded_nearest": eligible_counts,
        "year_end_2019_plus_q3_acquisition_as_reported_shares": conditional_parent,
        "year_end_2019_plus_q3_acquisition_as_reported_actual_cost_usd": conditional_cost,
        "conditional_child_quantity_at_displayed_ratio": str(exact_form_quantity),
        "illustrative_form_8937_child_basis_from_reported_parent_cost_usd": str(illustrative_allocation),
        "reported_year_end_actual_cost_minus_upjohn_cost_less_disposed_cost_usd": reported_cost - cost_difference_from_reported_rows,
        "year_end_actual_cost_compatible_with_separate_nearest_dollar_rounding": cost_rounded_overlap[0] < cost_rounded_overlap[1],
        "record_date_pfe_shares": None,
        "eligible_pfe_shares_at_distribution_independently_verified": None,
    }


def audit():
    sources = json.loads(SOURCES.read_bytes())
    prior = json.loads(CORPUS.read_bytes())["vontier_same_date_common_rate_test"]
    occ = json.loads(ISSUER.read_bytes())["viatris_occ"]
    vnt, vtrs = sources["vontier"], sources["viatris"]
    acquired_shares = Fraction(vnt["acquired_shares_part_3"])
    disposed_shares = Fraction(vnt["disposed_shares_part_4"])
    acquired_cost = Fraction(vnt["acquisition_cost_part_3_usd"])
    disposed_cost = Fraction(vnt["actual_cost_part_4_usd"])
    shares_after = acquired_shares - disposed_shares
    cost_after = acquired_cost - disposed_cost
    if shares_after != Fraction(vnt["year_end_shares"]) or cost_after != Fraction(vnt["year_end_actual_cost_usd"]):
        raise ValueError("The Vontier Part 3 and Part 4 quantities or costs do not match year-end")
    implied_parent_shares = acquired_shares / Fraction(vnt["parent_ratio"])
    if implied_parent_shares.denominator != 1 or acquired_shares % 1 != disposed_shares:
        raise ValueError("The implied Vontier distribution and the reported fraction differ")
    for row in (vnt, vtrs):
        gain = Fraction(row["consideration_part_4_usd"]) - Fraction(row["actual_cost_part_4_usd"])
        if gain != Fraction(row["realized_gain_part_4_usd"]):
            raise ValueError(f"Consideration and cost do not reproduce the reported gain for {row['cusip']}")
    rate4 = consideration_rate(Fraction(vnt["consideration_part_4_usd"]), disposed_shares)
    earlier_rate, = prior["scenarios"]["direct"]["common_rate_usd_per_share"]
    occ_value = Fraction(occ["cash_in_lieu_unit_price_usd"]) * Fraction(vtrs["disposed_shares_part_4"])
    vtrs_amount = Fraction(vtrs["consideration_part_4_usd"])
    fortive = sources["fortive"]
    annual_ftv = fortive["annual_acquisition_row"]["shares"]
    if annual_ftv != implied_parent_shares or annual_ftv != fortive["year_end_2020"]["shares"]:
        raise ValueError("The annual Fortive rows do not reproduce the Vontier ratio")
    return {
        "sha256": {path.name: sha256(path.read_bytes()).hexdigest() for path in (SOURCES, CORPUS, ISSUER)},
        "vontier": {
            "part_3_less_part_4_shares": str(shares_after),
            "part_3_less_part_4_actual_cost_usd": str(cost_after),
            "conditional_parent_shares_if_part_3_is_one_entitlement": str(implied_parent_shares),
            "annual_fortive_acquisition_equals_implied_parent_and_year_end_shares": True,
            "record_date_ftv_shares": None,
            "nearest_dollar_part_4_rate_interval_usd": interval(*rate4),
            "part_4_rate_above_earlier_irs_common_rate_interval": rate4[0] >= Fraction(earlier_rate["upper_exclusive"]),
        },
        "viatris": {
            **viatris_position_checkpoint(sources["pfizer"], vtrs),
            "occ_option_reference_times_reported_fraction_usd": str(occ_value),
            "occ_option_reference_reproduces_consideration_if_rounded_to_nearest_dollar": (
                vtrs_amount - HALF_DOLLAR <= occ_value < vtrs_amount + HALF_DOLLAR
            ),
        },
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
