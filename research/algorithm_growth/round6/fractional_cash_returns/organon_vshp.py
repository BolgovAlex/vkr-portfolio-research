"""Compare dated Organon reports under explicit quantity and rounding assumptions."""

from argparse import ArgumentParser
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path

from .audit import interval, rates_that_match


HERE = Path(__file__).resolve().parent
SOURCES = HERE / "organon_vshp_sources.json"
PRIOR = HERE / "result.json"
ISSUER = HERE / "sources.json"
RESULT = HERE / "organon_vshp_result.json"
MODES = ("nearest_dollar", "truncate_at_dollar")
HALF_DOLLAR = Fraction(1, 2)
HALF_CENT = Fraction(1, 200)


def rate_bounds(amount, quantity, mode, shift):
    if mode == "nearest_dollar":
        return (amount - HALF_DOLLAR - shift) / quantity, (amount + HALF_DOLLAR - shift) / quantity
    return (amount - shift) / quantity, (amount + 1 - shift) / quantity


def scenarios(vshp, farmer, irs, fractions, shift):
    irs_amount = Fraction(irs["gross_sales_price_usd"])
    irs_bounds = irs_amount - HALF_DOLLAR - shift, irs_amount + HALF_DOLLAR - shift
    vshp_amount = Fraction(vshp["disposal_consideration_usd"])
    vshp_quantity = Fraction(vshp["disposed_shares"])
    farmer_amount = Fraction(farmer["consideration_usd_whole_dollars"])
    farmer_quantity = Fraction(farmer["quantity_shares"])
    result = {}
    for mode in MODES:
        bounds = rate_bounds(vshp_amount, vshp_quantity, mode, shift)
        with_farmer = {}
        for farmer_mode in MODES:
            farmer_bounds = rate_bounds(farmer_amount, farmer_quantity, farmer_mode, shift)
            overlap = max(bounds[0], farmer_bounds[0]), min(bounds[1], farmer_bounds[1])
            with_farmer[farmer_mode] = rates_that_match(fractions, overlap, irs_bounds)
        result[mode] = {
            "vshp_rate_interval_usd": interval(*bounds),
            "same_reported_date_vshp_and_irs": rates_that_match(fractions, bounds, irs_bounds),
            "with_farmers_report_from_later_date": with_farmer,
        }
    return result


def audit():
    source = json.loads(SOURCES.read_bytes())
    prior = json.loads(PRIOR.read_bytes())["organon_common_rate_test"]
    terms = json.loads(ISSUER.read_bytes())["organon_issuer"]
    merck, organon = source["merck"], source["organon"]
    farmer, irs = prior["farmers"], prior["irs"]
    ratio = Fraction(terms["organon_shares_per_merck_share"])
    origin_quantity = Fraction(merck["acquired_shares"])
    acquired = Fraction(organon["acquired_shares"])
    disposed = Fraction(organon["disposed_shares"])
    if ratio * origin_quantity != acquired or acquired % 1 != disposed:
        raise ValueError("The reported acquisition quantities and fractional disposal do not reconcile")
    if (organon["disposal_date"] != irs["sold_date_as_reported"] or
            Fraction(organon["disposal_consideration_usd"]) - Fraction(organon["disposal_cost_usd"])
            != Fraction(organon["realized_gain_usd"])):
        raise ValueError("The compared disposal date or the reported gain differs")
    fractions = sorted({(count * ratio) % 1 for count in range(1, ratio.denominator)})
    return {
        "sha256": {path.name: sha256(path.read_bytes()).hexdigest() for path in (SOURCES, PRIOR, ISSUER)},
        "reported_acquisition_quantities_reproduce_issuer_ratio": True,
        "organon_acquired_minus_disposed_as_reported_shares": str(acquired - disposed),
        "possible_irs_fractions_from_whole_merck_shares": [str(fraction) for fraction in fractions],
        "cases_irs_nearest_dollar": {
            "direct_report_rounding": scenarios(organon, farmer, irs, fractions, Fraction(0)),
            "payment_rounded_to_cent_first": scenarios(organon, farmer, irs, fractions, HALF_CENT),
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
