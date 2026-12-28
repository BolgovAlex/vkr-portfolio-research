"""Check public-access evidence and calendar coverage in the released S03 bridge."""

import argparse
from collections import Counter
import csv
from datetime import datetime
import gzip
from io import TextIOWrapper
import json
from pathlib import Path
from zipfile import ZipFile

from tools.repro import audit_s03_sec_quarters as sec
from tools.repro.audit_s03_sec_bridge import REPO


TIMING = REPO / "research/stages/s03/sec_quarter_audit/filing_time/filing_time_rows.json.gz"
TIMING_SHA = "f7854ee3b89eea96338e8e5676dddf50cd78e5f4979de630844191b408368bc3"
OLD_SHA = "b8b2227051abef19bf9e611540c87f7df3a3e9294111b58e92b07dc7f7799cca"
NEW_SHA = "62b9e3e4fe188b22da99168af6e0e82c5267655740ac40c92de1cef299a6340d"
OLD_RANGE = "2003-01-01", "2017-06-30"
NEW_RANGE = "2020-05-19", "2025-06-30"
IP = "0001193125-11-046928"
MSFT = "0001564590-20-034944"
MSFT_PATH = "/Archives/edgar/data/789019/000156459020034944/msft-10k_20200630.htm"


def read_log(path, name):
    with ZipFile(path) as archive, archive.open(name) as compressed:
        with TextIOWrapper(compressed, encoding="utf-8-sig", newline="") as source:
            yield from csv.DictReader(source)


def successful_response(old, filing):
    doc = []
    for row in read_log(old, "log20110225.csv"):
        if (row["accession"] == IP and row["extention"] == "d10k.htm"
                and float(row["idx"]) == 0 and float(row["code"]) == 200):
            assert int(float(row["cik"])) == int(filing["cik"])
            doc.append({key: row[key] for key in ("date", "time", "zone", "extention", "code", "idx", "size")})
    event = min(doc, key=lambda row: (row["date"], row["time"]))
    assert (datetime.fromisoformat(filing["first_signal"]) - datetime.fromisoformat(event["date"])).days >= 2
    return {
        "accession": filing["accession"], "first_signal": filing["first_signal"],
        "first_matching_success_in_daily_archive": event, "successful_responses_found": len(doc),
    }


def path_request(new, filing):
    requests = [row["_time"] for row in read_log(new, "log20200731.csv") if row["uri_path"] == MSFT_PATH]
    earliest = min(requests, key=datetime.fromisoformat)
    assert datetime.fromisoformat(earliest) < datetime.fromisoformat(filing["first_signal_utc"])
    return {
        "accession": filing["accession"], "first_signal": filing["first_signal"],
        "first_matching_request_in_daily_archive": earliest, "uri_path": MSFT_PATH,
        "requests_found_for_exact_path": len(requests), "status_code_available": False,
    }


def calendar_coverage(rows):
    def overlaps(start, end, window):
        return start <= window[1] and end >= window[0]

    groups = Counter()
    uses = Counter()
    for row in rows:
        start, end = row["accepted_local"][:10], row["first_signal"]
        assert start and start <= end
        status = (
            overlaps(start, end, OLD_RANGE), overlaps(start, end, NEW_RANGE),
        )
        name = {
            (True, False): "old_only", (False, True): "new_only",
            (True, True): "both", (False, False): "neither",
        }[status]
        groups[name] += 1
        uses[name] += row["uses"]
    return {
        "calendar_key_counts": {name: groups[name] for name in ("old_only", "new_only", "both", "neither")},
        "calendar_bridge_occurrences": {name: uses[name] for name in ("old_only", "new_only", "both", "neither")},
    }


def run(old, new):
    for path, digest in ((old, OLD_SHA), (new, NEW_SHA), (TIMING, TIMING_SHA)):
        assert sec.sha(path) == digest, path
    rows = json.loads(gzip.decompress(TIMING.read_bytes()))["rows"]
    filings = {row["accession"]: row for row in rows}
    assert len(filings) == len(rows) == 2587 and sum(row["uses"] for row in rows) == 27424
    return {
        "reference_commit": "4a9d885f98dc99bca90c4c9cb6c941da21fd69b1",
        "timing_bundle_sha256": TIMING_SHA, "old_zip_sha256": OLD_SHA, "new_zip_sha256": NEW_SHA,
        "old_log_date_range": OLD_RANGE, "new_log_date_range": NEW_RANGE,
        **calendar_coverage(rows),
        "old_positive_control": successful_response(old, filings[IP]),
        "new_request_control": path_request(new, filings[MSFT]),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--old", type=Path, required=True)
    parser.add_argument("--new", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = run(args.old, args.new)
    with args.output.open("x", encoding="utf-8") as output:
        json.dump(result, output, indent=2, ensure_ascii=False)
        output.write("\n")


if __name__ == "__main__":
    main()
