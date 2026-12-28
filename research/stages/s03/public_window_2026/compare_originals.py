"""Сверь CFO и активы в исходном iXBRL для отчетов вне таблиц SEC."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from decimal import Decimal
from gzip import open as gzip_open
from hashlib import sha256
import json
from pathlib import Path
import re

from lxml import html
import pandas as pd

from .fundamentals import ASSETS, CFO, SIGNAL


def number(node):
    format_code = node.get("format")
    written = node.text_content().strip()
    if format_code is not None:
        assert format_code.split(":")[-1] in {"num-dot-decimal", "numdotdecimal"}
        written = "".join(written.split()).replace(",", "")
    assert re.fullmatch(r"\d+(?:\.\d+)?", written)
    sign = -1 if node.get("sign") == "-" else 1
    assert node.get("sign") in {None, "-"}
    return sign * Decimal(written).scaleb(int(node.get("scale", "0")))


def exact_amounts(document, cik, start, end):
    root = html.fromstring(document)
    periods = {}
    for context in root.iter("xbrli:context"):
        if next(context.iter("xbrli:segment", "xbrli:scenario"), None) is not None:
            continue
        subject = context.findtext(".//xbrli:identifier") or ""
        if not subject.isdigit() or subject.zfill(10) != cik:
            continue
        value = tuple(context.findtext(f".//xbrli:{part}") for part in ("startdate", "enddate", "instant"))
        context_id = context.get("id")
        assert context_id not in periods
        periods[context_id] = value

    usd = {node.get("id") for node in root.iter("xbrli:unit")
           if [child.text for child in node.iter("xbrli:measure")] == ["iso4217:USD"]}
    expected_periods = {CFO: (start, end, None), ASSETS: (None, None, end)}
    observed = defaultdict(set)
    for fact in root.iter("ix:nonfraction"):
        name = fact.get("name", "")
        if not name.startswith("us-gaap:") or fact.get("unitref") not in usd or fact.get("xsi:nil") == "true":
            continue
        concept = name.removeprefix("us-gaap:")
        period = periods.get(fact.get("contextref"))
        if concept in expected_periods and period == expected_periods[concept]:
            observed[concept].add(number(fact))
    return observed


def verify(root, selected, tabular):
    missing = {accession for accession, row in tabular["filings"].items()
               if row["status"] == "accession_outside_saved_tabular_archives"}
    reports = {}
    for row in selected["rows"].values():
        value = row["nominal_cfo_assets"]
        if value is not None and value["accession"] in missing:
            reports[value["accession"]] = {**value, "issuer_cik": row["issuer_cik"]}
    assert reports.keys() == missing

    receipts_data = (root / "receipts.jsonl").read_bytes()
    receipts = [json.loads(line) for line in receipts_data.splitlines()]
    assert len(receipts) == len(missing) and {row["accession"] for row in receipts} == missing
    comparisons = {}
    for receipt in receipts:
        accession = receipt["accession"]
        report = reports[accession]
        assert receipt["status"] == 200 and receipt["url"] == report["original_filing_url"]
        assert pd.Timestamp(report["accepted_at_utc"]) <= pd.Timestamp(receipt["observed_at_utc"]) < SIGNAL
        original = (root / f"{accession}.htm").read_bytes()
        assert len(original) == receipt["bytes"] and sha256(original).hexdigest() == receipt["sha256"]
        result = exact_amounts(original, report["issuer_cik"], report["period_start"], report["period_end"])
        cfo, assets = result[CFO], result[ASSETS]
        expected = {CFO: {Decimal(report["numerator"])}, ASSETS: {Decimal(report["denominator"])}}
        if cfo == expected[CFO] and assets == expected[ASSETS]:
            status = "both_amounts_match"
        elif not cfo or not assets:
            status = "missing_exact_context_in_original"
        else:
            status = "original_amount_or_context_disagreement"
        comparisons[accession] = {"status": status, "cfo_values": sorted(map(str, cfo)),
                                   "assets_values": sorted(map(str, assets)), "issuer_cik": report["issuer_cik"],
                                   "period_start": report["period_start"], "period_end": report["period_end"],
                                   "source": receipt}
    return {"receipt_sha256": sha256(receipts_data).hexdigest(), "filings": comparisons,
            "status_counts": dict(Counter(row["status"] for row in comparisons.values()))}


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("originals", type=Path)
    cli.add_argument("fundamentals", type=Path)
    cli.add_argument("tabular_comparison", type=Path)
    args = cli.parse_args()
    with gzip_open(args.fundamentals, "rt", encoding="utf-8") as data:
        selected = json.load(data)
    saved = json.loads(args.tabular_comparison.read_bytes())
    print(json.dumps(verify(args.originals, selected, saved), sort_keys=True, indent=2))
