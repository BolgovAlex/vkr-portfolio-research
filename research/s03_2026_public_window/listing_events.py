"""Различи смену площадки, прекращение торгов и снятие другого класса."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from gzip import open as gzip_open
from hashlib import sha256
import json
from pathlib import Path
import re

from lxml import html
import pandas as pd

from .identity import SIGNAL


FORMS = {"25", "25-NSE", "25/A", "25-NSE/A", "15-12B", "15-12B/A", "15-12G", "15-12G/A", "8-K12B", "8-K12B/A"}
COMMON_TEXT = {
    "0001193125-26-423513": "Series A Common Stock, par value $0.01 per share",
    "0001193125-26-463484": "Common Stock, $0.01 par value per share",
    "0001585689-26-000067": "Common Stock, $0.01 par value per share",
    "0001104659-26-126244": "Common Stock, Par Value $0.01",
}
WBD_NOTES = ("4.302% Senior Notes due 2030", "4.693% Senior Notes due 2033")
TRANSFERS = {"DTN2026-27": ("GM", "37045V100", "2026-11-17"), "DTN2026-24": ("HLT", "43300A203", "2026-11-05")}


def checked_file(directory, receipt, name):
    data = (directory / name).read_bytes()
    assert receipt["status"] == 200 and len(data) == receipt["bytes"] and sha256(data).hexdigest() == receipt["sha256"]
    return data


def classify(raw, row):
    doc = raw.decode("utf-8", errors="replace")
    matches = re.findall(r"<descriptionClassSecurity>([^<]+)</descriptionClassSecurity>", doc, flags=re.I)
    if matches:
        title, = matches
        return [" ".join(title.split())]
    body, = [part for part in doc.split("<DOCUMENT>") if part.lstrip().startswith(f'<TYPE>{row["form"]}\n')]
    content = body.split("<TEXT>", 1)[1].split("</TEXT>", 1)[0]
    text = " ".join(html.fromstring(content).text_content().split())
    if row["accession"] == "0001193125-26-415091":
        assert all(title in text for title in WBD_NOTES)
        return list(WBD_NOTES)
    title = COMMON_TEXT[row["accession"]]
    assert title in text
    return [title]


def audit(source, identity_path):
    with gzip_open(identity_path, "rt", encoding="utf-8") as data:
        identity = json.load(data)
    by_cik = defaultdict(set)
    for cusip, history in identity["observations"].items():
        by_cik[history[-1]["issuer_cik"]].add(cusip)
    index_receipt = json.loads((source / "operational_filings_q4_receipt.json").read_bytes())
    assert pd.Timestamp(index_receipt["captured_at_utc"]) < SIGNAL
    raw_index = checked_file(source, index_receipt, "master.2026QTR4.idx")
    selected, days = {}, set()
    for line in raw_index.decode("latin-1").splitlines():
        row = line.split("|")
        if len(row) != 5 or not row[0].isdigit():
            continue
        cik, _, form, day, archive = row
        days.add(day)
        normalized = cik.zfill(10)
        if normalized in by_cik and form in FORMS:
            selected[Path(archive).stem] = (normalized, form, day, archive)
    assert min(days) == index_receipt["first_date"] and max(days) == index_receipt["last_date"]

    directory = source / "q4_listing_sources"
    receipts = json.loads((directory / "receipts.json").read_bytes())
    assert len(receipts) == len(selected) and {row["accession"] for row in receipts} == selected.keys()
    results = []
    for row in receipts:
        cik, form, day, archive = selected[row["accession"]]
        assert (cik, form, day, archive) == (row["issuer_cik"], row["form"], row["day"], row["archive"])
        assert pd.Timestamp(row["observed_at_utc"]) < SIGNAL
        original = checked_file(directory, row, row["file"])
        titles = classify(original, row)
        relevant = any("common stock" in title.lower() for title in titles)
        results.append({"portfolio_issuer_cik": cik, "portfolio_cusips": sorted(by_cik[cik]), "form": form, "filed": day,
                        "titles_used_for_classification": titles, "references_common_stock": relevant,
                        "url": row["url"], "sha256": row["sha256"]})

    notices = json.loads((directory / "nasdaq_receipts.json").read_bytes())
    assert len(notices) == len(TRANSFERS) and {row["article"] for row in notices} == TRANSFERS.keys()
    moves = []
    for row in notices:
        ticker, cusip, effective = TRANSFERS[row["article"]]
        original = checked_file(directory, row, row["file"])
        text = " ".join(html.fromstring(original).text_content().split())
        assert ticker in text and cusip in text and pd.Timestamp(effective).strftime("%B %-d, %Y") in text
        assert "NYSE" in text and "Nasdaq" in text and pd.Timestamp(row["observed_at_utc"]) < SIGNAL
        assert any(record["references_common_stock"] and cusip in record["portfolio_cusips"] for record in results)
        moves.append({"ticker": ticker, "cusip": cusip, "effective_date": effective, "old_primary": "NYSE",
                      "new_primary": "Nasdaq", "url": row["url"], "sha256": row["sha256"]})

    return {"scope_first_filing_date": min(days), "scope_last_filing_date": max(days),
            "index_sha256": index_receipt["sha256"], "issuer_ciks_considered": len(by_cik),
            "issuer_ciks_with_selected_filings": len({row["portfolio_issuer_cik"] for row in results}),
            "form_counts": dict(Counter(row["form"] for row in results)),
            "filings_referencing_common_stock": sum(row["references_common_stock"] for row in results),
            "observations": results, "confirmed_listing_transfer_notices": moves,
            "other_post_report_events_exhaustively_checked": False, "trade_admission_evaluated": False}


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("sources", type=Path)
    cli.add_argument("identity", type=Path)
    args = cli.parse_args()
    print(json.dumps(audit(args.sources, args.identity), sort_keys=True, indent=2))
