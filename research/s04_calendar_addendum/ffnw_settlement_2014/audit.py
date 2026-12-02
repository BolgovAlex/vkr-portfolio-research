#!/usr/bin/env python3
"""Verify daily-price compatibility for the two FFNW settlement calendars."""

import argparse
from bisect import bisect_right
import csv
from datetime import datetime
from decimal import Decimal
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parent
CALENDAR = ROOT.parents[1] / "s04_next" / "daily_calendar.csv"
FIELDS = ("open", "high", "low", "close", "volume")
CALENDARS = {
    "s04": "candidate_standard_equity_settlement_day",
    "xnys": "xnys_trading_session",
}


def verify_hash(path, expected):
    with path.open("rb") as file:
        if hashlib.file_digest(file, "sha256").hexdigest() != expected:
            raise ValueError(f"{path.name}: source digest differs")


def read_csv(path):
    with path.open(newline="") as file:
        return list(csv.DictReader(file))


def source_bars(rows):
    bars = {}
    for row in rows:
        day = row["date"]
        if day in bars:
            raise ValueError(f"Duplicate bar on {day}")
        values = {field: Decimal(row[field]) for field in FIELDS}
        if not (0 < values["low"] <= min(values["open"], values["close"])
                <= max(values["open"], values["close"]) <= values["high"] and values["volume"] > 0):
            raise ValueError(f"Invalid OHLCV on {day}")
        bars[day] = values
    return bars


def wiki_from_archive(path, spec, ticker, first, last):
    verify_hash(path, spec["archive_sha256"])
    prefix = f"{ticker},".encode()
    start, end = first.encode(), last.encode()
    with ZipFile(path) as archive, archive.open(spec["member"]) as file:
        digest = hashlib.sha256(file.readline())
        for line in file:
            if line.startswith(prefix) and start <= line[len(prefix):len(prefix) + 10] <= end:
                digest.update(line)
    if digest.hexdigest() != spec["snapshot_csv_sha256"]:
        raise ValueError("Archived WIKI rows differ from the snapshot")


def trade_date_candidates(calendar, lag, last_settlement):
    trade_days = [row["date"] for row in calendar if row["xnys_trading_session"] == "1"
                  and row["date"] <= last_settlement]
    candidates = {}
    for label, field in CALENDARS.items():
        settlement_days = [row["date"] for row in calendar if row[field] == "1"]
        candidates[label] = {}
        for trade in trade_days:
            settlement = settlement_days[bisect_right(settlement_days, trade) + lag - 1]
            candidates[label].setdefault(settlement, []).append(trade)
    return candidates


def evaluate(candidates, sales, sources):
    matches = {label: {name: 0 for name in sources} for label in candidates}
    checks = []
    for sale in sales:
        row = dict(sale)
        row["calendar_checks"] = {}
        price = Decimal(sale["price_per_share_usd"])
        shares = int(sale["shares"])
        for label, dates in candidates.items():
            trial = []
            for date in dates.get(sale["settlement_date"], []):
                by_source = {}
                for name, bars in sources.items():
                    bar = bars[date]
                    by_source[name] = {
                        "low_usd": str(bar["low"]),
                        "high_usd": str(bar["high"]),
                        "volume": int(bar["volume"]),
                        "price_outside_by_usd": str(max(Decimal(0), bar["low"] - price, price - bar["high"])),
                        "compatible": bar["low"] <= price <= bar["high"] and shares <= bar["volume"],
                    }
                trial.append({"trade_date": date, "sources": by_source})
            row["calendar_checks"][label] = trial
            for name in sources:
                matches[label][name] += any(entry["sources"][name]["compatible"] for entry in trial)
        checks.append(row)
    return matches, checks


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--inputs", type=Path, default=ROOT, help="Directory holding the protocol and source CSV files")
    parser.add_argument("--wiki", type=Path, help="Optional original pinned WIKI archive")
    args = parser.parse_args()
    protocol = json.loads((args.inputs / "protocol.json").read_text())
    paths = {name: args.inputs / file for name, file in [
        ("filing", "filing_sales.csv"), ("wiki", "wiki_prices.csv"), ("kibot", "kibot_prices.csv"),
    ]}
    for name, path in paths.items():
        verify_hash(path, protocol[name]["snapshot_csv_sha256"])
    verify_hash(CALENDAR, protocol["daily_calendar_sha256"])
    with paths["kibot"].open(newline="") as file:
        kibot = [
            {"date": datetime.strptime(row[0], "%m/%d/%Y").date().isoformat(),
             **dict(zip(FIELDS, row[1:], strict=True))}
            for row in csv.reader(file)
        ]
    wiki_rows = read_csv(paths["wiki"])
    if any(row["ticker"] != protocol["ticker"] for row in wiki_rows):
        raise ValueError("Unexpected ticker in WIKI")
    sources = {"wiki": source_bars(wiki_rows), "kibot": source_bars(kibot)}
    if sources["wiki"].keys() != sources["kibot"].keys():
        raise ValueError("Source session dates differ")
    if args.wiki:
        wiki_from_archive(args.wiki, protocol["wiki"], protocol["ticker"],
                          min(sources["wiki"]), max(sources["wiki"]))
    calendar = read_csv(CALENDAR)
    sales = read_csv(paths["filing"])
    candidates = trade_date_candidates(calendar, protocol["lag_days"],
                                       max(sale["settlement_date"] for sale in sales))
    matches, checks = evaluate(candidates, sales, sources)
    result = {
        "sale_count": len(sales),
        "shares_sold": sum(int(sale["shares"]) for sale in sales),
        "price_sessions_per_source": {name: len(bars) for name, bars in sources.items()},
        "calendar_compatible_sales_by_source": matches,
        "sales": checks,
    }
    report = args.inputs / "result.json"
    payload = json.dumps(result, indent=2) + "\n"
    if args.check and report.read_text() != payload:
        raise ValueError("Stored result differs")
    if not args.check:
        report.write_text(payload)
    print(json.dumps({key: value for key, value in result.items() if key != "sales"}))


if __name__ == "__main__":
    main()
