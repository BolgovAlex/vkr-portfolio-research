#!/usr/bin/env python3
"""Reconcile a frozen Dec 2 quote snapshot with documented corporate actions."""

import argparse
import csv
from decimal import Decimal
import hashlib
import html
from io import StringIO
import json
from pathlib import Path
import re
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parent
SNAPSHOT = ROOT.parent / "quote_snapshot" / "results.csv"


def verify_hash(data, expected):
    observed = hashlib.sha256(data).hexdigest()
    if observed != expected:
        raise ValueError(f"Expected {expected}, found {observed}")


def money(text):
    return Decimal(text.replace("$", "").replace(",", ""))


def verify_raw_archive(path, document):
    verify_hash(path.read_bytes(), document["archive_sha256"])
    with ZipFile(path) as source:
        previous = document["merger"]["previous_nocp"]
        previous_body = source.read(previous["archive_member"])
        verify_hash(previous_body, previous["body_sha256"])
        if json.loads(previous_body)["data"]["nocp"]["nocpTable"][0] != previous["last_row"]:
            raise ValueError("Archived TECH price before Dec 1 differs")
        for symbol, entry in document["dividend_responses"].items():
            data = source.read(f"nasdaq/{symbol}.body")
            verify_hash(data, entry["body_sha256"])
            parsed = json.loads(data)
            if parsed["status"]["rCode"] != 200:
                raise ValueError(f"Unexpected dividend response for {symbol}")
            rows = parsed["data"]["dividends"]["rows"]
            dated = [row for row in rows if row["exOrEffDate"] == "12/02/2026"]
            if dated != entry["current_date_rows"]:
                raise ValueError(f"Dividend extraction differs for {symbol}")
        for entry in document["merger_documents"]:
            data = source.read(entry["archive_member"])
            verify_hash(data, entry["body_sha256"])
            text = " ".join(html.unescape(re.sub(r"<[^>]*>", " ", data.decode("utf-8"))).split()).lower()
            if any(fragment not in text for fragment in entry["expected_text_fragments"]):
                raise ValueError(f"Missing evidence in {entry['archive_member']}")


def compare_quotes(document):
    data = SNAPSHOT.read_bytes()
    verify_hash(data, document["quote_csv_sha256"])
    quotes = list(csv.DictReader(StringIO(data.decode("utf-8"), newline="")))
    if len(quotes) != 150 or len({row["symbol"] for row in quotes}) != 150:
        raise ValueError("Unexpected quote roster")
    if any(row["is_valid"] != "True" or row["reference_date"] != "2026-12-01" for row in quotes):
        raise ValueError("Unexpected quote status or reference date")
    return quotes


def compare_actions(quotes, document):
    classified = []
    explained = []
    mismatch = []
    sign_changes = []
    merger = document["merger"]
    rights = Decimal(merger["gross_cash_right_usd"])
    rights_record = None
    for row in quotes:
        symbol = row["symbol"]
        previous = money(row["official_previous_close_usd"])
        close = money(row["secondary_close_usd"])
        net_change = money(row["secondary_net_change_usd"])
        if symbol == merger["symbol"]:
            preceding = money(merger["previous_nocp"]["last_row"]["price"])
            classified.append((symbol, "merger_cash_right", "", str(rights)))
            rights_record = {
                "symbol": symbol,
                "preceding_market_close_usd": str(preceding),
                "previous_market_close_usd": str(previous),
                "repeated_quote_usd": str(close),
                "ui_net_change_usd": str(net_change),
                "reproduces_prior_sessions_price_and_net_change": close == previous and net_change == previous - preceding,
                "cash_right_usd_per_eligible_share": str(rights),
                "pre_tax_difference_vs_prior_close_usd": str(rights - previous),
                "actual_account_credit_status": "unknown",
            }
            continue
        classified.append((symbol, "provisional_regular_close", str(close), ""))
        raw_change = close - previous
        if raw_change != net_change:
            dated_dividends = document["dividend_responses"].get(symbol, {}).get("current_date_rows", [])
            cash = sum(
                (money(item["amount"]) for item in dated_dividends
                 if item["type"] == "Cash" and item["currency"] == "USD"),
                Decimal(0),
            )
            residual = net_change - raw_change - cash
            entry = {
                "symbol": symbol, "raw_close_difference_usd": str(raw_change),
                "quote_net_change_usd": str(net_change), "announced_ex_dividend_usd": str(cash),
                "residual_usd": str(residual),
            }
            (explained if residual == 0 else mismatch).append(entry)
        if row["direction_changed_by_primary_substitution"] == "True":
            sign_changes.append(symbol)
    if rights_record is None:
        raise ValueError("The acquired issue is missing from the frozen quote roster")

    return classified, {
        "snapshot_schema_rows": len(quotes),
        "retained_provisional_market_marks": len(quotes) - 1,
        "merger_record": rights_record,
        "mismatch_equal_to_documented_dividend": explained,
        "unexplained_remaining_reference_differences": mismatch,
        "after_hours_substitution_sign_flips_excluding_known_halt": sign_changes,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--source-archive", type=Path)
    args = parser.parse_args()
    evidence = json.loads((ROOT / "evidence.json").read_text())
    if args.source_archive:
        verify_raw_archive(args.source_archive, evidence)
    classified, result = compare_actions(compare_quotes(evidence), evidence)
    output = StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(["session", "symbol", "observation_type", "provisional_regular_close_usd", "merger_cash_right_usd_per_share"])
    writer.writerows((evidence["session"], *row) for row in classified)
    artifacts = {
        ROOT / "classified_marks.csv": output.getvalue(),
        ROOT / "result.json": json.dumps(result, indent=2) + "\n",
    }
    for path, content in artifacts.items():
        if args.check:
            if path.read_text() != content:
                raise ValueError(f"{path.name} differs")
        else:
            path.write_text(content)
    print(f"{result['retained_provisional_market_marks']} provisional marks, "
          f"{len(result['mismatch_equal_to_documented_dividend'])} dividend matches, "
          f"{len(result['after_hours_substitution_sign_flips_excluding_known_halt'])} sign flips")


if __name__ == "__main__":
    main()
