"""Compare the dates reported in archived SEC CNS files with the S04 calendar."""

import argparse
from collections import Counter
import csv
from datetime import date
from hashlib import sha256
from io import BytesIO, TextIOWrapper
import json
from pathlib import Path
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[2]
CALENDAR = ROOT / "research/stages/s04/next/daily_calendar.csv"
CALENDAR_SHA256 = "ac418f9cb54e62f3a564afd55d7103c262cd6fbeb1862c35b2d7304f6420cdf4"
EVIDENCE = ROOT / "research/stages/s04/calendar_addendum/cns_observations"
SEC_ARCHIVES = (
    "https://www.sec.gov/files/data/frequently-requested-foia-document-fails-deliver-data/",
    "https://www.sec.gov/files/data/fails-deliver-data/",
    "https://www.sec.gov/files/data/other/fails-deliver-data/",
    "https://www.sec.gov/files/node/add/data_distribution/",
)
DATES = {
    "2010-10-11": "dated_notice",
    "2010-11-11": "dated_notice",
    "2011-10-10": "expert_example",
    "2012-10-08": "assumption",
    "2012-11-12": "assumption",
    "2013-10-14": "assumption",
    "2013-11-11": "dated_notice",
    "2014-10-13": "dated_notice",
    "2014-11-11": "assumption",
}
HEADER = ["SETTLEMENT DATE", "CUSIP", "SYMBOL", "QUANTITY (FAILS)", "DESCRIPTION", "PRICE"]


def archive_name(day):
    half = "a" if int(day[-2:]) < 15 else "b"
    return f"cnsfails{day[:7].replace('-', '')}{half}.zip"


def load_counts(raw_dir, receipts):
    total = Counter()
    verified_trailers = 0
    extra_description_fields = 0
    for row in receipts:
        name = row["filename"]
        path = raw_dir / name
        sec_names = (name, path.stem + "_0.zip")
        assert row["status"] == 200 and row["url"] in {
            prefix + sec_name for prefix in SEC_ARCHIVES for sec_name in sec_names
        }, name
        raw = path.read_bytes()
        assert len(raw) == row["bytes"] and sha256(raw).hexdigest() == row["sha256"], name
        counts = Counter()
        shares = 0
        trailers = []
        with ZipFile(BytesIO(raw)) as archive:
            member, = archive.namelist()
            with archive.open(member) as compressed, TextIOWrapper(
                compressed, encoding="latin-1", newline=""
            ) as source:
                reader = csv.reader(source, delimiter="|", quoting=csv.QUOTE_NONE)
                assert next(reader) == HEADER, name
                for fields in reader:
                    if not fields or not fields[0].strip():
                        continue
                    if fields[0].startswith("Trailer "):
                        assert len(fields) == 1
                        trailers.append(fields[0])
                        continue
                    assert not trailers and len(fields) >= len(HEADER), name
                    extra_description_fields += len(fields) > len(HEADER)
                    day = date.fromisoformat(fields[0]).isoformat()
                    assert archive_name(day) == name
                    quantity = int(fields[3])
                    assert quantity > 0
                    shares += quantity
                    counts[day] += 1
        if trailers:
            assert trailers == [f"Trailer record count {sum(counts.values())}",
                                f"Trailer total quantity of shares {shares}"], name
            verified_trailers += 1
        assert counts and not total.keys() & counts.keys(), name
        total.update(counts)
    return total, verified_trailers, extra_description_fields


def run(raw_dir, receipt_path, output):
    assert sha256(CALENDAR.read_bytes()).hexdigest() == CALENDAR_SHA256
    receipt_bytes = receipt_path.read_bytes()
    receipts = [row for row in json.loads(receipt_bytes)["files"] if row["status"] == 200]
    with CALENDAR.open(newline="", encoding="utf-8") as source:
        full_calendar = {row["date"]: row for row in csv.DictReader(source)}
    required = {archive_name(day) for day in full_calendar}
    available = {row["filename"] for row in receipts}
    assert len(receipts) == len(available) and available <= required
    counts, verified_trailers, extra_description_fields = load_counts(raw_dir, receipts)
    calendar = {day: row for day, row in full_calendar.items() if archive_name(day) in available}
    counts = {day: count for day, count in counts.items() if day in calendar}
    assert counts
    rows = [{
        "date": day,
        "xnys_trading_session": int(row["xnys_trading_session"]),
        "candidate_standard_equity_settlement_day": int(row["candidate_standard_equity_settlement_day"]),
        "observed_cns_rows": counts.get(day, 0),
    } for day, row in sorted(calendar.items())]
    by_date = {row["date"]: row for row in rows}
    open_no_cns = [row["date"] for row in rows if row["xnys_trading_session"] and not row["observed_cns_rows"]]
    closed_with_cns = [row for row in rows if not row["xnys_trading_session"] and row["observed_cns_rows"]]
    disagreements = [row for row in rows
                     if bool(row["observed_cns_rows"]) != bool(row["candidate_standard_equity_settlement_day"])]
    result = {
        "reference_commit": "db504098c42c7d10cd4d41230db85e2c39f9851e",
        "calendar_sha256": CALENDAR_SHA256,
        "receipt_sha256": sha256(receipt_bytes).hexdigest(),
        "required_archives": len(required),
        "archives": len(receipts),
        "archives_with_verified_trailers": verified_trailers,
        "rows_with_extra_description_fields": extra_description_fields,
        "missing_archive_names": sorted(required - available),
        "full_calendar_dates": len(full_calendar),
        "calendar_dates": len(rows),
        "market_sessions": sum(row["xnys_trading_session"] for row in rows),
        "dates_with_observed_cns_rows": len(counts),
        "observed_cns_rows": sum(counts.values()),
        "min_rows_on_observed_dates": min(counts.values()),
        "max_rows_on_observed_dates": max(counts.values()),
        "market_sessions_without_observed_cns_rows": open_no_cns,
        "nontrading_dates_with_observed_cns_rows": closed_with_cns,
        "disagreements_with_candidate_calendar": disagreements,
        "checked_bank_holidays": [
            {"date": day, "prior_evidence": basis, "observed_cns_rows": by_date[day]["observed_cns_rows"]}
            for day, basis in DATES.items() if day in by_date
        ],
        "broker_availability_observed": False,
    }
    output.mkdir()
    with (output / "daily.csv").open("x", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    (output / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", type=Path, required=True)
    parser.add_argument("--receipt", type=Path, default=EVIDENCE / "download.json")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = run(args.raw, args.receipt, args.output)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
