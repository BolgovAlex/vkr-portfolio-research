"""Добавить две официальные дневные сводки к календарю М05."""

import csv
import json
from argparse import ArgumentParser
from collections import Counter
from decimal import Decimal
from hashlib import sha256
from io import StringIO
from pathlib import Path

import exchange_calendars as xcals

from research.algorithm_growth.annual_market_marks.cta import day_marks

HERE = Path(__file__).resolve().parent
BASE = {
    "cta_result.json": "f1654b228ce95a56804425b1a558de192dad6ffee363bb8e9163e2370469ffe8",
    "dec03_annual_cohort/result.json": "19f3b62c5262a43702ae29f0e884feb2d7e9561873b7d303f1d7abbb141e520a",
}
RECEIPTS = {
    "2026-12-03": "311b34812f158fecd16cb1f2b6f17c6228671d3b98a207d4225bd85b1290cafa",
    "2026-12-04": "2bdfd748ef306e1f149da015ba73727071412ab3eaa02e451d698a4f70ede3d9",
}


def checked(path, checksum):
    data = path.read_bytes()
    assert sha256(data).hexdigest() == checksum, path
    return json.loads(data)


def coverage(day, raw, symbols):
    receipt, rows = day_marks(raw, day, symbols)
    assert receipt["status"] == "verified" and receipt["schema"] == "pillar"
    by_symbol = {row["symbol"]: row for row in rows}
    assert len(by_symbol) == len(rows) and by_symbol.keys() <= symbols
    primary = {
        key for key, row in by_symbol.items() if row["primary_close_usd"] is not None
    }
    markets = Counter(
        row["cta_primary_market"] for key, row in by_symbol.items() if key in primary
    )
    assert len(primary) == receipt["primary"] and sum(markets.values()) == len(primary)
    spy_receipt, spy_rows = day_marks(raw, day, {"SPY"})
    (spy,) = spy_rows
    assert (
        spy["cta_primary_market"] == "ARCA"
        and spy_receipt["body_sha256"] == receipt["body_sha256"]
    )
    return receipt, primary, by_symbol, markets, spy


def run():
    original, accepted = (
        checked(HERE.parent / path, digest) for path, digest in BASE.items()
    )
    previous = accepted["cta_extension"]
    symbols = set(original["target_symbols"])
    assert len(symbols) == accepted["target_symbol_count"] == 478
    last = previous["added_session"]
    calendar = xcals.get_calendar(
        "XNYS", start=original["opening_mark_session"], end="2027-01-04"
    )
    opening = original["opening_mark_session"]
    through_last = calendar.sessions_in_range(opening, last)
    through_new = calendar.sessions_in_range(opening, max(RECEIPTS))
    assert previous["sessions_including_opening_mark"] == len(through_last)
    assert [str(stamp.date()) for stamp in through_new[len(through_last) :]] == list(
        RECEIPTS
    )

    proof, old_names, _, previous_markets, previous_spy = coverage(
        last,
        HERE.parent / "dec03_cta_reconciliation" / "raw",
        symbols,
    )
    assert proof == accepted["daily_coverage"][last]["cta"]
    assert (
        dict(previous_markets)
        == accepted["daily_coverage"][last]["cta_primary_by_market"]
    )
    old_spy = Decimal(str(previous_spy["primary_close_usd"]))
    markets = Counter(previous["primary_rows_by_market"])
    days = {}
    all_rows = []
    for day, receipt_digest in RECEIPTS.items():
        name = f"CTA.Summary.EODSUM.{day.replace('-', '')}.csv.json"
        input_receipt = checked(HERE / "raw" / name, receipt_digest)
        proof, names, rows, daily_markets, spy = coverage(day, HERE / "raw", symbols)
        assert proof["body_sha256"] == input_receipt["body_sha256"]
        spy_primary = Decimal(str(spy["primary_close_usd"]))
        spy_consolidated = Decimal(str(spy["cta_consolidated_close_usd"]))
        markets.update(daily_markets)
        days[day] = {
            "source": proof,
            "primary_by_market": dict(sorted(daily_markets.items())),
            "primary_symbols_added": sorted(names - old_names),
            "primary_symbols_missing_vs_previous": sorted(old_names - names),
            "consolidated_only_symbols": sorted(rows.keys() - names),
            "spy_arca_close_usd": str(spy_primary),
            "spy_consolidated_close_usd": str(spy_consolidated),
            "spy_close_difference_usd": str(spy_primary - spy_consolidated),
            "spy_arca_close_change_usd": str(spy_primary - old_spy),
        }
        all_rows.extend(rows[key] for key in sorted(rows))
        old_names, old_spy = names, spy_primary

    out = StringIO()
    writer = csv.DictWriter(out, fieldnames=list(all_rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(all_rows)
    table = out.getvalue().encode()
    return {
        "before": last,
        "through": max(RECEIPTS),
        "symbols": len(symbols),
        "new_sessions": days,
        "baseline_primary_rows": previous["primary_rows"],
        "new_primary_rows": sum(item["source"]["primary"] for item in days.values()),
        "primary_rows_total": sum(markets.values()),
        "primary_rows_by_market": dict(sorted(markets.items())),
        "sessions_with_opening_mark": len(through_new),
        "completed_transitions": len(through_new) - 1,
        "target_transitions": previous["target_transitions"],
        "marks_csv_sha256": sha256(table).hexdigest(),
    }, table


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    result, table = run()
    payload = (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode()
    for name, data in (("result.json", payload), ("marks.csv", table)):
        path = HERE / name
        if args.check:
            assert path.read_bytes() == data, name
        else:
            path.write_bytes(data)
    print(sha256(payload).hexdigest())


if __name__ == "__main__":
    main()
