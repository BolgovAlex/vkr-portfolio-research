"""Recheck frozen M06 standard settlement dates against SEC CNS observations."""

import argparse
from bisect import bisect_right
import csv
from datetime import date, timedelta
import gzip
from hashlib import sha256
import json
from pathlib import Path

from tools.repro.audit_s04_cns_observations import archive_name, load_counts
from tools.s04_next.calendar import calendar_releases


ROOT = Path(__file__).resolve().parents[2]
MARKET = "data/long_history/market/sessions.csv"
M06 = "research/completion/m06_settlement_extension"
SOURCES = f"{M06}/sources.json"
TRADES = f"{M06}/trade_dates.csv"
SIGNALS = f"{M06}/scheduled_months.csv"
TERMINAL = "research/completion/s01_dividend_basis/terminal_settlement_calendar.csv"
RIGHTS = "research/completion/s01_dividend_basis/cash_terms.csv.gz"
EVIDENCE = ROOT / M06 / "cns_observations"
HASHES = {
    MARKET: "d3e827134a0ea25309a5406c259a0d95a63160e7384d037ecaaa77659da8d838",
    SOURCES: "12e11720c43209ce3fa1449143b0170fae408068c4bcc0d6611d7994aa86e1c7",
    TRADES: "dc7d8422de8f5fa43dfc61824d2218f67954477ba4b850c10f552ed4ff7fd14c",
    SIGNALS: "c86e2ef06ce908808761756c456baf8a748da2c9d4e03d6a3a5acb3af8a7b616",
    TERMINAL: "5e55f3367bc8ea4e7a2c0c95582a29af0c56b81b66407d6de6b46f6748b30998",
    RIGHTS: "34067e553ad8b052906fa8e95bbfd249c9c8b09d110ac772362558ef87e9cba9",
}
START = date(2022, 1, 1)
TERMINAL_TRADE = date(2026, 2, 2)
END = date(2026, 2, 4)


def csv_rows(path):
    opener = gzip.open if path.endswith(".gz") else open
    with opener(ROOT / path, "rt", encoding="utf-8", newline="") as stream:
        yield from csv.DictReader(stream)


def trading_calendar(sources, terminal):
    historic = {row["date"] for row in csv_rows(MARKET) if "2022-01-01" <= row["date"] <= "2025-12-31"}
    published_tail = set(sources["exchange_calendar_tail"]["trading_sessions"])
    terminal_tail = {row["trade_date"] for row in terminal}
    opens_after_terminal = {"2026-02-03", "2026-02-04"}
    return historic | published_tail | terminal_tail | opens_after_terminal


def compare_releases(baseline, selected):
    disagreements = []
    for row in baseline:
        actual = selected[date.fromisoformat(row["trade_date"])]
        expected_dates = row["candidate_settlement_date"], row["candidate_first_open_with_proceeds"]
        actual_dates = actual.settlement_date.isoformat(), actual.first_open_with_proceeds.isoformat()
        if actual_dates != expected_dates:
            disagreements.append({
                "trade_date": row["trade_date"],
                "expected_settlement_and_release": expected_dates,
                "observed_calendar_settlement_and_release": actual_dates,
            })
    return disagreements


def check_rights(releases):
    first_ex_date = {}
    previous_settlement = None
    for trade, release in releases.items():
        if previous_settlement is not None:
            assert previous_settlement <= release.settlement_date
            record = previous_settlement
            while record < release.settlement_date:
                first_ex_date[record.isoformat()] = trade.isoformat()
                record += timedelta(days=1)
        previous_settlement = release.settlement_date
    rows = list(csv_rows(RIGHTS))
    keys = {(row["security_id"], row["provider_ex_date"]) for row in rows}
    assert len(keys) == len(rows)
    differences = []
    for row in rows:
        actual = first_ex_date.get(row["record_date"])
        if actual != row["provider_ex_date"] or actual != row["standard_ex_date_by_settlement"]:
            differences.append({
                "security_id": row["security_id"],
                "record_date": row["record_date"],
                "provider_ex_date": row["provider_ex_date"],
                "frozen_standard_ex_date": row["standard_ex_date_by_settlement"],
                "observed_calendar_ex_date": actual,
            })
    return {
        "cash_event_pairs": len(rows),
        "cash_event_pairs_on_entry_or_exit": sum(row["on_entry"] == "True" or row["on_exit"] == "True" for row in rows),
        "standard_ex_date_disagreements": differences,
    }


def write_table(path, rows):
    with path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def run(raw, receipt, output):
    for path, expected in HASHES.items():
        assert sha256((ROOT / path).read_bytes()).hexdigest() == expected, path
    receipt_bytes = receipt.read_bytes()
    files = json.loads(receipt_bytes)["files"]
    dates = [(START + timedelta(days=index)).isoformat() for index in range((END - START).days + 1)]
    names = {archive_name(day) for day in dates}
    assert all(row["status"] == 200 for row in files)
    assert len(files) == len(names) and {row["filename"] for row in files} == names
    counts, trailers, extra_fields = load_counts(raw, files)
    sources = json.loads((ROOT / SOURCES).read_bytes())
    terminal = list(csv_rows(TERMINAL))
    trades = list(csv_rows(TRADES)) + terminal
    signals = list(csv_rows(SIGNALS))
    trading = trading_calendar(sources, terminal)
    assert trading <= set(dates)
    trade_dates = {row["trade_date"] for row in trades}
    assert len(trades) == len(trade_dates)
    assert trade_dates == {day for day in trading if day <= TERMINAL_TRADE.isoformat()}
    ordered_trading = sorted(trading)
    assert len(signals) == len({row["signal_date"] for row in signals}) == 48
    for signal in signals:
        assert ordered_trading[bisect_right(ordered_trading, signal["signal_date"])] == signal["trade_date"]
    observed = {day for day in dates if counts[day]}
    expected = (trading - sources["trading_without_standard_settlement"].keys()
                | sources["standard_settlement_without_trading"].keys())
    rows = [{
        "date": day,
        "xnys_trading_session": int(day in trading),
        "candidate_standard_equity_settlement_day": int(day in expected),
        "observed_cns_rows": counts[day],
    } for day in dates]
    releases = calendar_releases(list(map(date.fromisoformat, ordered_trading)),
                                  sorted(map(date.fromisoformat, observed)), TERMINAL_TRADE)
    report = {
        "reference_commit": "1a6ca5f8b66723e5e8958bd60af5ee66da54ab1b",
        "input_sha256": HASHES,
        "receipt_sha256": sha256(receipt_bytes).hexdigest(),
        "archives": len(files),
        "archives_with_verified_trailers": trailers,
        "rows_with_extra_description_fields": extra_fields,
        "calendar_min_date": dates[0],
        "calendar_max_date": dates[-1],
        "calendar_dates": len(rows),
        "market_sessions": len(trading),
        "dates_with_observed_cns_rows": len(observed),
        "observed_cns_rows": sum(counts[day] for day in dates),
        "trading_without_observations": sorted(trading - observed),
        "observations_without_trading": sorted(observed - trading),
        "calendar_disagreements": sorted(observed ^ expected),
        "trade_dates_checked": len(trades),
        "trade_date_disagreements": compare_releases(trades, releases),
        "monthly_signal_dates_checked": len(signals),
        "monthly_signal_disagreements": compare_releases(signals, releases),
        "terminal_diagnostic_trade_date": TERMINAL_TRADE.isoformat(),
        "terminal_diagnostic_settlement_date": releases[TERMINAL_TRADE].settlement_date.isoformat(),
        "terminal_diagnostic_first_open_with_proceeds": releases[TERMINAL_TRADE].first_open_with_proceeds.isoformat(),
        **check_rights(releases),
        "reserved_outcomes_read": False,
        "broker_availability_observed": False,
    }
    output.mkdir()
    write_table(output / "daily.csv", rows)
    (output / "result.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", type=Path, required=True)
    parser.add_argument("--receipt", type=Path, default=EVIDENCE / "download.json")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(run(args.raw, args.receipt, args.output), indent=2))


if __name__ == "__main__":
    main()
