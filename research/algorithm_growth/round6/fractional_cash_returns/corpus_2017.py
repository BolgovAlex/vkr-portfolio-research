"""Reproduce the 2017 DXC and BHF cash-in-lieu search in IRS Form 990-PF XML."""

from argparse import ArgumentParser
from datetime import date
from fractions import Fraction
from functools import partial
import json
from pathlib import Path
import re

from .corpus import CASH_IN_LIEU, scan_archive
from .corpus_2019 import ARCHIVES, WINDOW_DAYS, matching_rows, summarize, verify
from .supplement_2018 import SUPPLEMENT, filing_index, read_deflate64


HERE = Path(__file__).resolve().parent
EVENTS = {
    "DXC": (date(2017, 3, 31), None, re.compile(r"\b(?:DXC|EVERETT[ -]+SPIN[ -]*CO)\b")),
    "BHF": (date(2017, 8, 4), 11, re.compile(r"\b(?:BRIGHTHOUSE|BHF)\b")),
}
CASH_LABEL_2017 = re.compile(rf"{CASH_IN_LIEU.pattern}|\bCASH\s*/\s*LIE[UY]\b")
ROW_MARKER_2017 = re.compile(rf"{CASH_LABEL_2017.pattern}|\bFRAC(?:T(?:ION(?:AL|S)?)?)?\b")
QUANTITY_PREFIX_2017 = re.compile(r"^\s*(\d*\.\d+)(?:\s+|(?=SH(?:S|ARES?)?\b))", re.I)
ARCHIVES_2017 = ["2017_TEOS_XML_CT1.zip", *(f"download990xml_2017_{part}.zip" for part in range(1, 8))]
SOURCE_RECIPES = (
    (2019, "corpus_2019_sources.json", ARCHIVES),
    (2018, "supplement_2018_sources.json", SUPPLEMENT),
    (2017, "corpus_2017_sources.json", ARCHIVES_2017),
)


def compare_bhf_occ(events):
    witness = json.loads((HERE.parent / "met_bhf_terms" / "bhf_cash_witness.json").read_bytes())
    benchmark = Fraction(witness["occ_price_per_share_usd"])
    dates = {}
    for sold, comparison in events["BHF"]["reported_sale_dates"].items():
        bounds = comparison.get("common_rate_also_respecting_rounded_written_quantities")
        if bounds is not None:
            dates[sold] = any(
                Fraction(bound["lower_inclusive"]) <= benchmark < Fraction(bound["upper_exclusive"])
                for bound in bounds
            )
    return {
        "occ_options_memo": witness["occ_memo"],
        "occ_options_unit_price_usd": witness["occ_price_per_share_usd"],
        "compatible_with_conditional_bhf_intervals_by_reported_sale_date": dates,
    }


def scan(directory):
    inputs = {
        year: json.loads((HERE / source).read_bytes())
        for year, source, _ in SOURCE_RECIPES
    }
    indexes = {
        year: filing_index(directory, f"index_{year}.csv", receipt["index"])
        for year, receipt in inputs.items()
    }
    filings = {}
    for index in indexes.values():
        for object_id, filing in index.items():
            other = filings.setdefault(object_id, filing)
            if (filing["EIN"], filing["TAX_PERIOD"]) != (other["EIN"], other["TAX_PERIOD"]):
                raise ValueError(f"Conflicting filing metadata for {object_id}")

    rows, evidence, parts = [], {}, {}
    seen, seen_before_2017_archives, repeat_checks = set(), set(), {}
    selector = partial(
        matching_rows, sold_year="2017", events=EVENTS,
        row_marker=ROW_MARKER_2017, cash_label=CASH_LABEL_2017, quantity_prefix=QUANTITY_PREFIX_2017,
    )
    for year, _, archives in SOURCE_RECIPES:
        if year == 2017:
            seen_before_2017_archives = seen.copy()
        for name in archives:
            path = directory / name
            verify(path, inputs[year]["parts"][name])
            if name == "2018_TEOS_XML_CT1.zip":
                with path.open("rb") as raw:
                    found, members, counts = scan_archive(
                        path, filings, seen, selector,
                        read_member=partial(read_deflate64, raw), repeat_checks=repeat_checks,
                    )
            else:
                found, members, counts = scan_archive(path, filings, seen, selector, repeat_checks=repeat_checks)
            rows.extend(found)
            parts[name] = dict(counts)
            for object_id, member in members.items():
                evidence.setdefault(object_id, []).append({"zip": name, **member})

    for row in rows:
        row["filing_tax_period"] = filings[row["object_id"]]["TAX_PERIOD"]
    rows.sort(key=lambda row: (row["symbol"], row["date_sold"], row["object_id"], row["description"]))
    near = [row for row in rows if 0 <= row["days_from_distribution"] <= WINDOW_DAYS]
    indexed_2017_period = {obj for obj, row in filings.items() if row["TAX_PERIOD"].startswith("2017")}
    events = summarize(near, filings, events=EVENTS, rounded_quantities=True)
    return {
        "eligible_sale_date_year": 2017,
        "max_days_after_distribution_inclusive": WINDOW_DAYS,
        "parts": parts,
        "coverage": {
            "indexed_990pf": len(filings),
            "scanned_indexed_990pf": len(seen),
            "indexed_990pf_2017_tax_period": len(indexed_2017_period),
            "scanned_990pf_2017_tax_period": len(indexed_2017_period & seen),
            "scanned_990pf_2017_tax_period_in_2018_or_2019_zip": len(indexed_2017_period & seen_before_2017_archives),
            "by_index": {
                str(year): {"indexed": len(index), "scanned": len(seen & index.keys())}
                for year, index in indexes.items()
            },
        },
        "events": events,
        "bhf_occ_options_benchmark": compare_bhf_occ(events),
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
        if output != (HERE / "corpus_2017_result.json").read_bytes():
            raise SystemExit("corpus_2017_result.json differs")
        print("corpus_2017_result.json: byte-for-byte match")
    else:
        print(output.decode(), end="")


if __name__ == "__main__":
    main()
