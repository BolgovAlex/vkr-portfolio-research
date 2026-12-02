"""Reconcile issuer and holder evidence with the nominal Pentair/nVent marks."""

from argparse import ArgumentParser
import csv
from decimal import Decimal, ROUND_HALF_UP
from hashlib import sha256
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
MARKS = HERE.parents[2] / "completion/m03_quote_bridge/valuation_marks.csv"
EVIDENCE = HERE / "issuer_evidence.json"
LEDGER = HERE / "result.json"
RESULT = HERE / "issuer_checkpoint_result.json"


def load_marks(selected):
    marks = {}
    with MARKS.open(newline="") as stream:
        for row in csv.DictReader(stream):
            key = row["date"], row["security_id"]
            if key not in selected:
                continue
            if key in marks or row["scope"] != "valuation_only" or row["execution_allowed"] != "False":
                raise ValueError(f"Unexpected mark scope or repeated key: {key}")
            marks[key] = Decimal(row["nominal_close_usd"])
    if set(marks) != selected:
        raise ValueError("An expected valuation mark is missing")
    return marks


def percent(ratio):
    return str((ratio * 100).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP))


def audit():
    evidence = json.loads(EVIDENCE.read_bytes())
    book = json.loads(LEDGER.read_bytes())
    issuer = evidence["pentair_form_8937"]
    fund = evidence["cgw_fund_statement"]
    holder = evidence["paramount_insurance_statement"]
    ids = {leg: f"CUSIP.{issuer[f'{leg}_cusip']}" for leg in ("parent", "child")}
    first_day, fund_date, disposal_date = (issuer["first_regular_close_date"], fund["as_of"], holder["disposed_date"])
    marks = load_marks({(day, key) for day in (first_day, fund_date) for key in ids.values()}
                       | {(disposal_date, ids["child"])})
    first = {leg: marks[first_day, key] for leg, key in ids.items()}
    total = sum(first.values())
    initial = Decimal(book["pre_distribution_close_pnr_usd"])
    ledger_first = book["first_post_distribution_valuation"]
    if (Decimal(issuer["child_shares_per_parent_share"]) != 1 or
            any(first[leg] != Decimal(issuer[f"{leg}_close_usd"]) or
                first[leg] != Decimal(ledger_first[f"{leg}_close"]) for leg in ids) or
            total != Decimal(ledger_first["economic_value_usd"])):
        raise ValueError("Issuer marks and the one-share development ledger must agree")
    basis = {leg: percent(value / total) for leg, value in first.items()}
    if any(basis[leg] != issuer[f"{leg}_basis_percent_in_example"] for leg in ids):
        raise ValueError("The formula does not reproduce the issuer's illustrative cost allocation")

    fund_marks = {}
    for leg, key in ids.items():
        value = marks[fund_date, key] * fund[f"{leg}_shares"]
        reported = Decimal(fund[f"{leg}_reported_value_usd"])
        if value.quantize(Decimal(1), rounding=ROUND_HALF_UP) != reported:
            raise ValueError(f"The fund valuation and nominal {leg} mark differ")
        fund_marks[leg] = {"mark_usd": str(marks[fund_date, key]), "product_before_rounding_usd": str(value)}

    quantity = holder["disposed_shares"]
    consideration, cost = Decimal(holder["consideration_usd"]), Decimal(holder["actual_cost_usd"])
    if (holder["cusip"] != issuer["child_cusip"] or holder["acquired_shares"] != quantity or
            consideration - cost != Decimal(holder["reported_realized_gain_usd"])):
        raise ValueError("The holder's acquisition and disposal do not reconcile")
    closing_mark = marks[disposal_date, ids["child"]]
    half_dollar = Decimal("0.5")
    return {
        "sha256": {path.name: sha256(path.read_bytes()).hexdigest() for path in (EVIDENCE, LEDGER, MARKS)},
        "first_regular_close": {
            "date": first_day, "marks_usd": {leg: str(value) for leg, value in first.items()},
            "combined_value_usd": str(total), "illustrative_tax_basis_percent": basis,
            "change_from_conditional_pre_distribution_mark_percent": percent(total / initial - 1),
            "parent_only_change_from_same_mark_percent": percent(first["parent"] / initial - 1),
        },
        "fund_month_end_marks": {"date": fund_date, "products": fund_marks},
        "external_disposal": {
            "date": disposal_date, "shares": quantity,
            "reported_consideration_per_share_usd": str(consideration / quantity),
            "closing_mark_per_share_usd": str(closing_mark),
            "consideration_minus_closing_mark_times_shares_usd": str(consideration - closing_mark * quantity),
            "closing_mark_consistent_with_report_rounding_to_dollar": (
                consideration - half_dollar <= closing_mark * quantity < consideration + half_dollar
            ),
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
