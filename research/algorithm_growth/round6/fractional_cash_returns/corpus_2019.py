"""Find 2018 cash-in-lieu entries in indexed IRS Form 990-PF XML."""

from argparse import ArgumentParser
from collections import Counter
import csv
from datetime import date
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import re
from xml.etree import ElementTree

from .audit import interval
from .corpus import CASH_IN_LIEU, IRS_NAMESPACE, ROW_MARKER, TRANSACTION, bounded_rate_set, scan_archive


HERE = Path(__file__).resolve().parent
EVENTS = {
    "APY": (date(2018, 5, 9), 2, re.compile(r"\b(?:APERGY|APY)\b")),
    "GTX": (date(2018, 10, 1), 10, re.compile(r"\b(?:GARRETT[ -]+MOTION|GTX)\b")),
    "REZI": (date(2018, 10, 29), 6, re.compile(r"\b(?:RESIDEO|REZI)\b")),
}
ARCHIVES = [f"download990xml_2019_{part}.zip" for part in range(1, 9)]
WINDOW_DAYS = 45
DECIMAL_PREFIX = re.compile(r"^\s*(\d*\.\d+)\s+")
EXTENDED_CASH_LABEL = re.compile(rf"{CASH_IN_LIEU.pattern}|\bCASH\s*/\s*LIE[UY]\b")
EXTENDED_ROW_MARKER = re.compile(rf"{EXTENDED_CASH_LABEL.pattern}|\bFRAC(?:T(?:ION(?:AL|S)?)?)?\b")
EXTENDED_QUANTITY_PREFIX = re.compile(r"^\s*(\d*\.\d+)(?:\s+|(?=SH(?:S|ARES?)?\b))", re.I)


def matching_rows(data, object_id, **options):
    return matching_xml_rows(ElementTree.fromstring(data), object_id, **options)


def matching_xml_rows(
    root, object_id, *, sold_year="2018", events=EVENTS,
    row_marker=ROW_MARKER, cash_label=CASH_IN_LIEU, quantity_prefix=DECIMAL_PREFIX,
    quantity_near_share_label=None,
    include_unlabelled_fractional_quantities=False,
):
    for row in root.findall(TRANSACTION, IRS_NAMESPACE):
        def read(name):
            return row.findtext(f"irs:{name}", namespaces=IRS_NAMESPACE)

        sold = read("SoldDt")
        description = read("PropertyDesc")
        if not sold or not sold.startswith(f"{sold_year}-") or not description:
            continue
        upper = description.upper()
        labelled = bool(row_marker.search(upper))
        if not labelled and not include_unlabelled_fractional_quantities:
            continue
        prefix = quantity_prefix.match(description)
        written = prefix.group(1) if prefix else None
        if written is None and quantity_near_share_label is not None:
            stated = quantity_near_share_label.findall(description)
            if len(stated) == 1:
                written = stated[0]
        if not labelled and not (written and 0 < Fraction(written) < 1):
            continue
        sale_date = date.fromisoformat(sold)
        for symbol, (distribution, _, pattern) in events.items():
            if not pattern.search(upper):
                continue
            result = {
                "object_id": object_id, "symbol": symbol, "description": description,
                "date_acquired": read("AcquiredDt"), "date_sold": sold,
                "gross_sales_price_usd": read("GrossSalesPriceAmt"),
                "basis_usd": read("CostOrOtherBasisAmt"),
                "days_from_distribution": (sale_date - distribution).days,
                "cash_in_lieu_label": bool(cash_label.search(upper)),
                "decimal_quantity_as_written": written,
            }
            if include_unlabelled_fractional_quantities:
                result["matched_by_fractional_quantity_only"] = not labelled
            yield result


def verify(path, receipt):
    if path.stat().st_size != receipt["bytes"]:
        raise ValueError(f"{path.name}: size differs")
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != receipt["sha256"]:
            raise ValueError(f"{path.name}: SHA-256 differs")


def bounds_using_written_quantities(comparable, residuals, *, rounded_quantities=False):
    overlap = None
    for row, amount in comparable:
        written = row["decimal_quantity_as_written"]
        allowed = residuals
        if written is not None:
            stated = Fraction(written)
            if rounded_quantities:
                precision = len(written.split(".")[1])
                half_step = Fraction(1, 2 * 10**precision)
                allowed = [q for q in residuals if stated - half_step <= q < stated + half_step]
            else:
                allowed = [q for q in residuals if q == stated]
        if not allowed:
            return []
        current = bounded_rate_set([amount], allowed, Fraction(0))
        if overlap is None:
            overlap = current
        else:
            overlap = sorted({
                (max(lo, other_lo), min(hi, other_hi))
                for lo, hi in overlap for other_lo, other_hi in current
                if max(lo, other_lo) < min(hi, other_hi)
            })
    return [interval(low, high) for low, high in overlap]


def summarize(rows, filings, *, events=EVENTS, rounded_quantities=False):
    summary = {}
    for symbol, (distribution, denominator, _) in events.items():
        event_rows = [row for row in rows if row["symbol"] == symbol]
        dates = {}
        for sold in sorted({row["date_sold"] for row in event_rows}):
            on_date = [row for row in event_rows if row["date_sold"] == sold]
            counts_by_ein = Counter(filings[row["object_id"]]["EIN"] for row in on_date)
            comparable = []
            for row in on_date:
                gross = row["gross_sales_price_usd"]
                ein = filings[row["object_id"]]["EIN"]
                if gross and row["cash_in_lieu_label"] and counts_by_ein[ein] == 1:
                    amount = Fraction(gross)
                    if amount > 0 and amount.denominator == 1:
                        comparable.append((row, amount))
            entry = {
                "rows": len(on_date),
                "distinct_reporting_eins": len(counts_by_ein),
                "comparison_object_ids": [row["object_id"] for row, _ in comparable],
                "common_rate_usd_per_share_if_one_residual_and_nearest_dollar": None,
                "common_rate_also_respecting_exact_written_quantities": None,
            }
            if denominator is not None and len(comparable) >= 2:
                residuals = [Fraction(k, denominator) for k in range(1, denominator)]
                bounds = bounded_rate_set([amount for _, amount in comparable], residuals, Fraction(0))
                entry["common_rate_usd_per_share_if_one_residual_and_nearest_dollar"] = [
                    interval(low, high) for low, high in bounds
                ]
                entry["common_rate_also_respecting_exact_written_quantities"] = bounds_using_written_quantities(
                    comparable, residuals,
                )
                if rounded_quantities:
                    entry["common_rate_also_respecting_rounded_written_quantities"] = (
                        bounds_using_written_quantities(comparable, residuals, rounded_quantities=True)
                    )
            dates[sold] = entry
        summary[symbol] = {
            "distribution_date": distribution.isoformat(),
            "fraction_denominator": denominator,
            "rows": len(event_rows),
            "rows_with_explicit_cash_in_lieu": sum(row["cash_in_lieu_label"] for row in event_rows),
            "distinct_reporting_eins": len({filings[row["object_id"]]["EIN"] for row in event_rows}),
            "reported_sale_dates": dates,
        }
    return summary


def scan(directory):
    receipt = json.loads((HERE / "corpus_2019_sources.json").read_bytes())
    index = directory / "index_2019.csv"
    verify(index, receipt["index"])
    with index.open(encoding="utf-8-sig", newline="") as stream:
        filings = {
            row["OBJECT_ID"]: row for row in csv.DictReader(stream)
            if row["RETURN_TYPE"] in ("990PF", "990-PF")
        }

    records, members, parts = [], {}, {}
    seen = set()
    for file in ARCHIVES:
        path = directory / file
        verify(path, receipt["parts"][file])
        rows, evidence, counts = scan_archive(path, filings, seen, matching_rows)
        parts[file] = dict(counts)
        records.extend(rows)
        for object_id, details in evidence.items():
            members[object_id] = {"zip": file, **details}
    for row in records:
        row["filing_tax_period"] = filings[row["object_id"]]["TAX_PERIOD"]
    records.sort(key=lambda row: (row["symbol"], row["date_sold"], row["object_id"], row["description"]))
    near = [row for row in records if 0 <= row["days_from_distribution"] <= WINDOW_DAYS]
    indexed_2018 = {obj for obj, row in filings.items() if row["TAX_PERIOD"].startswith("2018")}
    return {
        "filing_index_year": 2019, "eligibility_sold_date_year": 2018,
        "max_days_after_distribution_inclusive": WINDOW_DAYS,
        "parts": parts,
        "coverage": {
            "indexed_990pf": len(filings), "scanned_indexed_990pf": len(seen),
            "index_990pf_2018_tax_period": len(indexed_2018),
            "scanned_index_990pf_2018_tax_period": len(indexed_2018 & seen),
        },
        "events": summarize(near, filings), "rows_outside_event_window": len(records) - len(near),
        "primary_xml_members": members, "rows": records,
        "model_cash_credit_inferred": False,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--sources", required=True, type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    output = (json.dumps(scan(args.sources), indent=2, ensure_ascii=False) + "\n").encode()
    if args.check:
        if output != (HERE / "corpus_2019_result.json").read_bytes():
            raise SystemExit("corpus_2019_result.json differs")
        print("corpus_2019_result.json: byte-for-byte match")
    else:
        print(output.decode(), end="")


if __name__ == "__main__":
    main()
