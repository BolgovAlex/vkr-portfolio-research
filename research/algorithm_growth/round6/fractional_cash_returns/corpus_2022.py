"""Find nearby cash-in-lieu entries in the IRS 2022 Form 990-PF archive."""

from argparse import ArgumentParser
from decimal import Decimal
from fractions import Fraction
from html import unescape
import json
from pathlib import Path
import re

from .audit import checked_bytes, interval
from .corpus import CASH_IN_LIEU, rows_near_distribution, scan_rows, summarize_events


ARCHIVE_SHA256 = "3f25f51e79719e27ba20127f2141e04ba0a2e7a1bb13e843da7dbf0cd83927e3"
INDEX_SHA256 = "5493bf8850e25dbd3d44acf53faa92faed4f50931600aadc5e4e425379b74631"
RESULT = Path(__file__).with_name("corpus_2022_result.json")
INDEX_IDS_MISSING_FROM_ARCHIVE = 37237
SYLVAMO_COPY_SHA256 = "f756e78b9afd254637271bb0aec7397fd7ec7445bc5b7af58adad0d7b39b6b30"
SYLVAMO_COPY_URL = (
    "https://www.foundationsearch.com/990/ARCHIVE/4H/"
    "MICHAEL%20E%20PORTER%20FAMILY%20FOUNDATION%202021%20476693100.HTML"
)
SYLVAMO_COPY_ID = "202233069349100008"
SYLVAMO_COPY_EIN = "476693100"
SYLVAMO_ARCHIVE_CASE_ID = "202210699349100111"
PART_IV_FIRST_GROUP = re.compile(
    r'id="[^"]*/CapGainsLossTxInvstIncmGrp\[1\]/([A-Za-z]+)\[1\]">([^<]+)'
)
QUANTITY = re.compile(r"^(\d+(?:\.\d+)?|\.\d+)\s+SH(?:ARE)?S?\b", re.I)
RESIDUAL_DENOMINATORS = {
    "VNT": 5,
    "ROL": 2,
    "OGN": 10,
    "DTM": 2,
    "RJF": 2,
    "SLVM": 11,
    "KD": 5,
    "ONL": 10,
}


def quantity_cases(near):
    cases = []
    half_dollar = Fraction(1, 2)
    for row in near:
        match = QUANTITY.match(row["description"])
        if match is None or row["gross_sales_price_usd"] is None:
            continue
        printed = match.group(1)
        shares = Fraction(printed)
        amount = Fraction(row["gross_sales_price_usd"])
        if not 0 < shares < 1 or amount <= 0 or amount.denominator != 1:
            continue
        precision = -Decimal(printed).as_tuple().exponent
        half_unit = Fraction(1, 2 * 10**precision)
        denominator = RESIDUAL_DENOMINATORS.get(row["symbol"])
        residual_bounds = None
        if denominator is not None:
            feasible_shares = [
                Fraction(numerator, denominator)
                for numerator in range(1, denominator)
                if shares - half_unit <= Fraction(numerator, denominator) < shares + half_unit
            ]
            residual_bounds = {
                str(quantity): interval(
                    (amount - half_dollar) / quantity, (amount + half_dollar) / quantity
                ) for quantity in feasible_shares
            }
        cases.append({
            "symbol": row["symbol"],
            "object_id": row["object_id"],
            "date_sold": row["date_sold"],
            "quantity_as_described": printed,
            "gross_sales_price_usd": int(amount),
            "rate_bounds_using_printed_quantity_usd_per_share": interval(
                (amount - half_dollar) / shares, (amount + half_dollar) / shares
            ),
            "rate_bounds_by_residual_if_quantity_rounded_to_printed_precision": residual_bounds,
        })
    return cases


def sylvamo_comparison(source, near, by_id):
    body = checked_bytes(source, SYLVAMO_COPY_SHA256).decode("latin-1")
    if "<title>TY 2021 Form 990PF</title>" not in body or "47-6693100" not in body:
        raise ValueError("Unexpected identity in the Sylvamo visual return copy")
    if by_id[SYLVAMO_COPY_ID] != SYLVAMO_COPY_EIN:
        raise ValueError("IRS index and the visual return copy identify different filers")
    matches = PART_IV_FIRST_GROUP.findall(body)
    fields = {key: unescape(value.strip()) for key, value in matches}
    if len(matches) != len(fields):
        raise ValueError("Duplicate Part IV fields in the visual return copy")
    description = fields["PropertyDesc"]
    sold = fields["SoldDt"]
    if description != "0.636 SHS SYLVAMO CORP (CASH IN LIEU)" or sold != "2021-10-05":
        raise ValueError("Unexpected Sylvamo transaction in the visual return copy")
    original, = [
        row for row in near if row["object_id"] == SYLVAMO_ARCHIVE_CASE_ID
        and row["symbol"] == "SLVM" and row["date_sold"] == sold
    ]
    if by_id[SYLVAMO_ARCHIVE_CASE_ID] == SYLVAMO_COPY_EIN:
        raise ValueError("The two Sylvamo records have a common reporting EIN")
    if not original["description"].startswith("1 SH SYLVAMO CORP"):
        raise ValueError("Unexpected quantity in the archived Sylvamo record")

    printed = Fraction(QUANTITY.match(description).group(1))
    ratio_quantity = Fraction(7, 11)
    half_thousandth = Fraction(1, 2000)
    if not printed - half_thousandth <= ratio_quantity < printed + half_thousandth:
        raise ValueError("Published entitlement grid and the described fraction differ")
    archived_amount = Fraction(original["gross_sales_price_usd"])
    copy_amount = Fraction(fields["GrossSalesPriceAmt"])
    half_dollar = Fraction(1, 2)
    copy_bounds = ((copy_amount - half_dollar) / ratio_quantity,
                   (copy_amount + half_dollar) / ratio_quantity)
    archived_bounds = (archived_amount - half_dollar, archived_amount + half_dollar)
    return {
        "visual_return_copy": {
            "url": SYLVAMO_COPY_URL,
            "sha256": SYLVAMO_COPY_SHA256,
            "object_id_from_irs_index": SYLVAMO_COPY_ID,
            "description": description,
            "date_acquired": fields["AcquiredDt"],
            "date_sold": sold,
            "gross_sales_price_usd": int(copy_amount),
            "basis_usd": int(fields["CostOrOtherBasisAmt"]),
        },
        "archived_return": original,
        "distinct_reporting_eins": True,
        "rounding_assumption": "Nearest dollar",
        "quantity_for_visual_copy_under_single_residual_assumption": str(ratio_quantity),
        "visual_copy_rate_bounds_usd_per_share": interval(*copy_bounds),
        "archived_return_rate_bounds_if_one_share_usd_per_share": interval(*archived_bounds),
        "common_rate_exists_using_these_quantities": (
            max(copy_bounds[0], archived_bounds[0]) < min(copy_bounds[1], archived_bounds[1])
        ),
    }


def scan(path, index, sylvamo_render):
    rows, by_id, files, counts = scan_rows(
        path, index, archive_sha256=ARCHIVE_SHA256, index_sha256=INDEX_SHA256,
        expected_missing_index_ids=INDEX_IDS_MISSING_FROM_ARCHIVE,
    )
    near = sorted(
        rows_near_distribution(rows), key=lambda row: (row["symbol"], row["date_sold"], row["object_id"])
    )
    selected_ids = {row["object_id"] for row in near}
    explicit = sum(bool(CASH_IN_LIEU.search(row["description"].upper())) for row in near)
    return {
        "archive": {
            "url": "https://apps.irs.gov/pub/epostcard/990/xml/2022/2022_TEOS_XML_01A.zip",
            "bytes": path.stat().st_size,
            "sha256": ARCHIVE_SHA256,
        },
        "index": {
            "url": "https://apps.irs.gov/pub/epostcard/990/xml/2022/index_2022.csv",
            "bytes": index.stat().st_size,
            "sha256": INDEX_SHA256,
        },
        "counts": {
            **counts,
            "indexed_990pf_missing_from_archive": INDEX_IDS_MISSING_FROM_ARCHIVE,
            "all_matching_rows": len(rows),
            "matching_rows_in_window": len(near),
            "matching_filings_in_window": len(selected_ids),
            "explicit_cash_in_lieu_labels_in_window": explicit,
            "fraction_only_labels_in_window": len(near) - explicit,
        },
        "counts_in_first_45_calendar_days_after_distribution_inclusive": summarize_events(near, by_id),
        "rows_with_explicit_fractional_quantity": quantity_cases(near),
        "sylvamo_same_date_comparison": sylvamo_comparison(sylvamo_render, near, by_id),
        "primary_xml_members": {object_id: files[object_id] for object_id in sorted(selected_ids)},
        "rows": near,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--index", required=True, type=Path)
    parser.add_argument("--sylvamo-render", required=True, type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    body = json.dumps(scan(args.archive, args.index, args.sylvamo_render), indent=2, ensure_ascii=False) + "\n"
    if args.check:
        if RESULT.read_bytes() != body.encode():
            raise SystemExit("Stored 2022 Form 990-PF corpus audit differs")
        print("Exact 2022 Form 990-PF corpus replay passed")
    else:
        print(body, end="")


if __name__ == "__main__":
    main()
