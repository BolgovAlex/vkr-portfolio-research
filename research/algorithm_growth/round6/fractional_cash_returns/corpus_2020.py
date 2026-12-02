"""Find 2019 Livent and Kontoor fractional proceeds in official 990-PF archives."""

from argparse import ArgumentParser
from collections import Counter
from datetime import date
from fractions import Fraction
from functools import partial
from itertools import product
import json
from pathlib import Path
import re
from xml.etree import ElementTree

from .audit import IRS_NAMESPACE, interval
from .corpus import scan_archive
from .corpus_2019 import (
    EXTENDED_CASH_LABEL, EXTENDED_QUANTITY_PREFIX, EXTENDED_ROW_MARKER,
    WINDOW_DAYS, bounds_using_written_quantities, matching_xml_rows, summarize, verify,
)
from .supplement_2018 import filing_index, read_deflate64


HERE = Path(__file__).resolve().parent
EVENTS = {
    "LTHM": (date(2019, 3, 1), None, re.compile(r"\b(?:LTHM|LIVENT)\b")),
    "KTB": (date(2019, 5, 22), 7, re.compile(r"\b(?:KTB|KONTOOR)\b")),
}
DEF64_ARCHIVE = "2020_TEOS_XML_CT1.zip"
INDEX_TYPES = ("990PF", "990-PF", "990PR")
QUANTITY_NEAR_SHARES = re.compile(r"(?<![\w.$])(\d*\.\d+)\s*SH(?:S|ARES?)?\b", re.I)


def input_receipts():
    receipts_2019 = json.loads((HERE / "corpus_2019_sources.json").read_bytes())
    receipts_2020 = json.loads((HERE / "corpus_2020_sources.json").read_bytes())
    prior_2021 = json.loads((HERE / "corpus_result.json").read_bytes())
    return {
        2021: {"index": prior_2021["index"], "parts": {"2021_TEOS_XML_01A.zip": prior_2021["archive"]}},
        2020: receipts_2020,
        2019: receipts_2019,
    }


def compare_ktb_witness(rows):
    report = json.loads((HERE.parent / "vfc_holder_distribution" / "result.json").read_bytes())
    witness = report["house_holder_records"]
    reported_cents = Fraction(witness["fractional_cash_usd"])
    half_cent, half_dollar = Fraction(1, 200), Fraction(1, 2)
    divisor = EVENTS["KTB"][1]
    residuals = [Fraction(n, divisor) for n in range(1, divisor)]
    comparisons = []
    for row in rows:
        if row["symbol"] != "KTB" or not row["cash_in_lieu_label"] or not row["gross_sales_price_usd"]:
            continue
        reported_dollars = Fraction(row["gross_sales_price_usd"])
        if reported_dollars <= 0 or reported_dollars.denominator != 1:
            continue
        compatible = []
        for house_fraction, irs_fraction in product(residuals, repeat=2):
            lower = max((reported_cents - half_cent) / house_fraction, (reported_dollars - half_dollar) / irs_fraction)
            upper = min((reported_cents + half_cent) / house_fraction, (reported_dollars + half_dollar) / irs_fraction)
            if lower < upper:
                compatible.append({
                    "house_fraction": str(house_fraction), "irs_fraction": str(irs_fraction),
                    "usd_per_share": interval(lower, upper),
                })
        comparisons.append({
            "object_id": row["object_id"], "irs_reported_sale_date": row["date_sold"],
            "irs_gross_sales_price_usd": row["gross_sales_price_usd"],
            "pairs_ignoring_reported_quantities_if_cross_date_rate_is_common": compatible,
        })
    return {
        "house_filing_id": witness["filing_id"], "house_reported_cash_date": witness["cash_transaction_date"],
        "house_cash_usd": witness["fractional_cash_usd"], "comparisons": comparisons,
    }


def compare_ktb_quantity_only_sales(rows, filings):
    candidates = [row for row in rows if row["symbol"] == "KTB" and row["matched_by_fractional_quantity_only"]]
    divisor = EVENTS["KTB"][1]
    residuals = [Fraction(n, divisor) for n in range(1, divisor)]
    dates = {}
    for day in sorted({row["date_sold"] for row in candidates}):
        dated = [row for row in candidates if row["date_sold"] == day]
        ein_counts = Counter(filings[row["object_id"]]["EIN"] for row in dated)
        comparable = []
        for row in dated:
            if ein_counts[filings[row["object_id"]]["EIN"]] != 1 or not row["gross_sales_price_usd"]:
                continue
            amount = Fraction(row["gross_sales_price_usd"])
            if amount > 0 and amount.denominator == 1:
                comparable.append((row, amount))
        if len(comparable) >= 2:
            dates[day] = {
                "object_ids": [row["object_id"] for row, _ in comparable],
                "possible_common_rates_if_residuals_rounded_to_written_precision": bounds_using_written_quantities(
                    comparable, residuals, rounded_quantities=True,
                ),
            }
    return dates


def check_alias(root, object_id, indexed):
    header = root.find("irs:ReturnHeader", IRS_NAMESPACE)
    form = root.find("irs:ReturnData/irs:IRS990PF", IRS_NAMESPACE)
    if header is None or form is None or header.findtext("irs:ReturnTypeCd", namespaces=IRS_NAMESPACE) != "990PF":
        raise ValueError(f"990PR member is not a Form 990-PF: {object_id}")
    ein = header.findtext("irs:Filer/irs:EIN", namespaces=IRS_NAMESPACE)
    end = header.findtext("irs:TaxPeriodEndDt", namespaces=IRS_NAMESPACE)
    if ein != indexed["EIN"] or end is None or date.fromisoformat(end).strftime("%Y%m") != indexed["TAX_PERIOD"]:
        raise ValueError(f"990PR member disagrees with the filing index: {object_id}")


def scan(directory):
    receipts = input_receipts()
    indexes = {
        year: filing_index(directory, f"index_{year}.csv", receipt["index"], return_types=INDEX_TYPES)
        for year, receipt in receipts.items()
    }
    filings = {}
    for index in indexes.values():
        for object_id, candidate in index.items():
            prior = filings.setdefault(object_id, candidate)
            if (prior["EIN"], prior["TAX_PERIOD"]) != (candidate["EIN"], candidate["TAX_PERIOD"]):
                raise ValueError(f"Conflicting filing metadata for {object_id}")

    alias_ids = {obj for index in indexes.values() for obj, row in index.items() if row["RETURN_TYPE"] == "990PR"}
    selector = partial(
        matching_xml_rows, sold_year="2019", events=EVENTS,
        row_marker=EXTENDED_ROW_MARKER, cash_label=EXTENDED_CASH_LABEL, quantity_prefix=EXTENDED_QUANTITY_PREFIX,
        quantity_near_share_label=QUANTITY_NEAR_SHARES,
        include_unlabelled_fractional_quantities=True,
    )

    def select(data, object_id):
        root = ElementTree.fromstring(data)
        if object_id in alias_ids:
            check_alias(root, object_id, filings[object_id])
        return selector(root, object_id)

    seen, repeats = set(), {}
    rows, evidence, parts = [], {}, {}
    for receipt in receipts.values():
        for name, metadata in receipt["parts"].items():
            path = directory / name
            verify(path, metadata)
            if name == DEF64_ARCHIVE:
                with path.open("rb") as raw:
                    found, members, counts = scan_archive(
                        path, filings, seen, select,
                        read_member=partial(read_deflate64, raw), repeat_checks=repeats,
                    )
            else:
                found, members, counts = scan_archive(path, filings, seen, select, repeat_checks=repeats)
            rows.extend(found)
            parts[name] = dict(counts)
            for object_id, member in members.items():
                evidence.setdefault(object_id, []).append({"zip": name, **member})

    for row in rows:
        row["filing_tax_period"] = filings[row["object_id"]]["TAX_PERIOD"]
    rows.sort(key=lambda row: (row["symbol"], row["date_sold"], row["object_id"], row["description"]))
    near = [row for row in rows if 0 <= row["days_from_distribution"] <= WINDOW_DAYS]
    period_2019 = {obj for obj, row in filings.items() if row["TAX_PERIOD"].startswith("2019")}
    return {
        "target_year_sold_date": 2019,
        "max_days_after_distribution_inclusive": WINDOW_DAYS,
        "parts": parts,
        "coverage": {
            "indexed_990pf_or_990pr": len(filings), "scanned_990pf": len(seen),
            "indexed_990pf_or_990pr_2019_tax_period": len(period_2019),
            "scanned_990pf_2019_tax_period": len(period_2019 & seen),
            "index_990pr": len(alias_ids), "xml_verified_990pf_under_index_code_990pr": len(alias_ids & seen),
            "by_index": {
                str(year): {"indexed": len(index), "scanned": len(seen & index.keys())}
                for year, index in indexes.items()
            },
        },
        "events": summarize(near, filings, events=EVENTS, rounded_quantities=True),
        "ktb_house_vs_irs": compare_ktb_witness(near),
        "ktb_quantity_only_sales": compare_ktb_quantity_only_sales(near, filings),
        "rows_outside_event_window": len(rows) - len(near),
        "primary_xml_members": evidence,
        "rows": rows,
        "model_cash_credit_inferred": False,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--sources", required=True, type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    output = (json.dumps(scan(args.sources), indent=2, ensure_ascii=False) + "\n").encode()
    if args.check:
        if output != (HERE / "corpus_2020_result.json").read_bytes():
            raise SystemExit("corpus_2020_result.json differs")
        print("corpus_2020_result.json: byte-for-byte match")
    else:
        print(output.decode(), end="")


if __name__ == "__main__":
    main()
