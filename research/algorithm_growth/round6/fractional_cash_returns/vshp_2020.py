"""Reconcile reported Vontier holdings and compare Vontier and Viatris amounts."""

from argparse import ArgumentParser
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path

from .audit import interval


HERE = Path(__file__).resolve().parent
SOURCES = HERE / "vshp_2020_sources.json"
CORPUS = HERE / "corpus_result.json"
ISSUER = HERE / "sources.json"
RESULT = HERE / "vshp_2020_result.json"
HALF_DOLLAR = Fraction(1, 2)


def consideration_rate(amount, shares):
    return (amount - HALF_DOLLAR) / shares, (amount + HALF_DOLLAR) / shares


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
    return {
        "sha256": {path.name: sha256(path.read_bytes()).hexdigest() for path in (SOURCES, CORPUS, ISSUER)},
        "vontier": {
            "part_3_less_part_4_shares": str(shares_after),
            "part_3_less_part_4_actual_cost_usd": str(cost_after),
            "conditional_parent_shares_if_part_3_is_one_entitlement": str(implied_parent_shares),
            "nearest_dollar_part_4_rate_interval_usd": interval(*rate4),
            "part_4_rate_above_earlier_irs_common_rate_interval": rate4[0] >= Fraction(earlier_rate["upper_exclusive"]),
        },
        "viatris": {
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
