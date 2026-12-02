"""Compare IRS filing identities and Vontier rate bounds across publication years."""

from argparse import ArgumentParser
import csv
from fractions import Fraction
from hashlib import file_digest, sha256
import json
from pathlib import Path

from .audit import interval
from .corpus import INDEX_SHA256 as INDEX_2021_SHA256, bounded_rate_set, rows_near_distribution
from .corpus_2022 import INDEX_SHA256 as INDEX_2022_SHA256


HERE = Path(__file__).resolve().parent
RESULT = HERE / "cross_archive_result.json"


def load_rows(receipt, path, index_sha256):
    receipt_bytes = receipt.read_bytes()
    rows = rows_near_distribution(json.loads(receipt_bytes)["rows"])
    wanted = {row["object_id"] for row in rows}
    with path.open("rb") as stream:
        if file_digest(stream, "sha256").hexdigest() != index_sha256:
            raise ValueError(f"Different source SHA-256 for {path.name}")
    with path.open(encoding="utf-8-sig", newline="") as stream:
        index = {
            row["OBJECT_ID"]: (row["EIN"], row["TAX_PERIOD"])
            for row in csv.DictReader(stream)
            if row["OBJECT_ID"] in wanted
        }
    if index.keys() != wanted:
        raise ValueError(f"Missing indexed claims in {path.name}")
    groups = {}
    for row in rows:
        key = (row["symbol"], row["date_sold"], *index[row["object_id"]])
        groups.setdefault(key, []).append(row)
    return groups, {
        "rows": len(rows), "receipt": receipt.name,
        "receipt_sha256": sha256(receipt_bytes).hexdigest(), "index_sha256": index_sha256,
    }


def visible_fields(row):
    return {key: row[key] for key in ("object_id", "description", "date_acquired",
                                     "gross_sales_price_usd", "basis_usd")}


def compare(index_2021, index_2022):
    earlier, prior_source = load_rows(HERE / "corpus_result.json", index_2021, INDEX_2021_SHA256)
    later, new_source = load_rows(HERE / "corpus_2022_result.json", index_2022, INDEX_2022_SHA256)
    overlap = []
    for key in sorted(earlier.keys() & later.keys()):
        symbol, sold, _, tax_period = key
        overlap.append({
            "symbol": symbol,
            "reported_date_sold": sold,
            "tax_period": tax_period,
            "rows_in_2021_archive": [visible_fields(row) for row in earlier[key]],
            "rows_in_2022_archive": [visible_fields(row) for row in later[key]],
        })

    prior_cohort, later_cohort = (
        [(key[2], row) for key, rows in groups.items()
         if key[:2] == ("VNT", "2020-10-16") for row in rows]
        for groups in (earlier, later)
    )
    cohort = prior_cohort + later_cohort
    if len(prior_cohort) != 5 or len(later_cohort) != 1 or len({ein for ein, _ in cohort}) != 6:
        raise ValueError("Unexpected count of Vontier reports or holders")
    amounts = [Fraction(row["gross_sales_price_usd"]) for _, row in cohort]
    fractions = [Fraction(i, 5) for i in range(1, 5)]
    scenarios = {
        label: {
            "five_reports": [interval(*limits) for limits in bounded_rate_set(amounts[:5], fractions, rounding)],
            "six_reports": [interval(*limits) for limits in bounded_rate_set(amounts, fractions, rounding)],
        }
        for label, rounding in (
            ("nearest_dollar", Fraction(0)),
            ("cent_before_nearest_dollar", Fraction(1, 200)),
        )
    }
    return {
        "sources": {"2021_archive": prior_source, "2022_archive": new_source},
        "overlap_by_symbol_reported_sale_date_ein_and_tax_period": overlap,
        "vontier": {
            "reported_date_sold": "2020-10-16",
            "different_reporting_eins": len({ein for ein, _ in cohort}),
            "filings": [visible_fields(row) for _, row in cohort],
            "scenarios": scenarios,
        },
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--index-2021", required=True, type=Path)
    parser.add_argument("--index-2022", required=True, type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    body = json.dumps(compare(args.index_2021, args.index_2022), indent=2, ensure_ascii=False) + "\n"
    if args.check:
        if RESULT.read_bytes() != body.encode():
            raise SystemExit("Stored cross-archive cash-in-lieu comparison differs")
        print("Exact IRS cross-archive comparison passed")
    else:
        print(body, end="")


if __name__ == "__main__":
    main()
