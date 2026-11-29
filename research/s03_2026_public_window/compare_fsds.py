"""Сверь суммы годового CFO/Assets с отдельными таблицами SEC."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
import csv
from decimal import Decimal
from gzip import open as gzip_open
from hashlib import file_digest
from io import TextIOWrapper
import json
from pathlib import Path
from zipfile import ZipFile

import pandas as pd

from .fundamentals import ASSETS, CFO, SIGNAL


ARCHIVES = {"2025q4.zip", "2026q1.zip", "2026q2.zip", "2026q3.zip", "2026_10_notes.zip"}


def month_boundary(value):
    day = pd.Timestamp(value)
    last = pd.offsets.MonthEnd(0).rollforward(day)
    previous = last - pd.offsets.MonthEnd(1)
    return min((previous, last), key=lambda end: abs(day - end)).strftime("%Y%m%d")


def source_amounts(path, requested):
    with ZipFile(path) as archive:
        suffix = "tsv" if path.name.endswith("_notes.zip") else "txt"
        with archive.open(f"sub.{suffix}") as stream:
            filings = {row["adsh"]: row for row in csv.DictReader(TextIOWrapper(stream, encoding="utf-8"), delimiter="\t")
                       if row["adsh"] in requested}
        amounts = defaultdict(set)
        if not filings:
            return filings, amounts
        with archive.open(f"num.{suffix}") as stream:
            rows = csv.reader(TextIOWrapper(stream, encoding="utf-8"), delimiter="\t")
            columns = next(rows)
            accession, tag, version, day, quarters, unit, coreg, value = map(columns.index, (
                "adsh", "tag", "version", "ddate", "qtrs", "uom", "coreg", "value",
            ))
            dimensions = columns.index("dimn" if suffix == "tsv" else "segments")
            clean_dimension = "0" if suffix == "tsv" else ""
            for row in rows:
                if row[accession] not in filings or row[unit] != "USD" or row[coreg] or row[dimensions] != clean_dimension:
                    continue
                if (row[tag], row[quarters]) not in {(ASSETS, "0"), (CFO, "4")} or not row[version].startswith("us-gaap/"):
                    continue
                if row[value]:
                    amounts[row[accession], row[tag], row[day]].add(Decimal(row[value]))
    return filings, amounts


def verify(root, selection):
    by_accession = {}
    for row in selection["rows"].values():
        selected = row["nominal_cfo_assets"]
        if selected is not None:
            condition = {**selected, "issuer_cik": row["issuer_cik"]}
            accession = selected["accession"]
            assert accession not in by_accession or by_accession[accession] == condition
            by_accession[accession] = condition

    receipts = json.loads((root / "receipts.json").read_bytes())
    assert len(receipts) == len(ARCHIVES) and {row["name"] for row in receipts} == ARCHIVES
    statuses = {}
    seen = set()
    for receipt in receipts:
        path = root / receipt["name"]
        assert receipt["status"] == 200 and path.stat().st_size == receipt["bytes"]
        assert pd.Timestamp(receipt["captured_at_utc"]) < SIGNAL
        with path.open("rb") as stream:
            assert file_digest(stream, "sha256").hexdigest() == receipt["sha256"]
        documents, amounts = source_amounts(path, by_accession)
        assert not (seen & documents.keys())
        seen.update(documents)
        for accession, document in documents.items():
            ratio = by_accession[accession]
            assert document["cik"].zfill(10) == ratio["issuer_cik"]
            assert document["filed"] == ratio["source_filed"].replace("-", "") and document["form"] == ratio["form"]
            day = month_boundary(ratio["period_end"])
            found = [amounts.get((accession, tag, day), set()) for tag in (CFO, ASSETS)]
            expected = [Decimal(ratio["numerator"]), Decimal(ratio["denominator"])]
            if not all(found):
                status = "annual_pair_missing_in_tabular_context"
            elif any(len(values) != 1 for values in found):
                status = "ambiguous_pair_in_tabular_context"
            elif all(values == {amount} for values, amount in zip(found, expected, strict=True)):
                status = "both_amounts_match"
            else:
                status = "amount_disagreement"
            statuses[accession] = {"status": status, "source": receipt["name"], "rounded_period_end": day,
                                   "cfo_candidates": sorted(map(str, found[0])), "assets_candidates": sorted(map(str, found[1]))}
    for accession in sorted(by_accession.keys() - statuses.keys()):
        statuses[accession] = {"status": "accession_outside_saved_tabular_archives"}
    return {"archives": receipts, "filing_count": len(by_accession),
            "status_counts": dict(Counter(item["status"] for item in statuses.values())), "filings": statuses}


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("archive_dir", type=Path)
    cli.add_argument("selected_fundamentals", type=Path)
    args = cli.parse_args()
    with gzip_open(args.selected_fundamentals, "rt", encoding="utf-8") as source:
        selection = json.load(source)
    print(json.dumps(verify(args.archive_dir, selection), sort_keys=True, indent=2))
