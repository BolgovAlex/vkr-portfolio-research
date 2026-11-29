"""Проверить доступ к полному тексту подач S03 в двух журналах EDGAR."""

import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import gzip
import json
from pathlib import Path

from tools.repro.audit_s03_public_edgar_logs import (
    NEW_SHA, OLD_SHA, TIMING, TIMING_SHA, read_log, sec,
)


ARCHIVES = {
    "2011-02-25": ("log20110225", OLD_SHA, "status_available"),
    "2020-07-31": ("log20200731", NEW_SHA, "request_only"),
}


def lookup_rows(rows, day):
    by_key = {}
    for row in rows:
        if not row["accepted_local"][:10] <= day <= row["first_signal"]:
            continue
        key = (int(row["cik"]), row["accession"])
        if key in by_key:
            raise ValueError(f"Повтор ключа подачи: {key}")
        cut = datetime.fromisoformat(row["first_signal_utc"])
        accepted = cut - timedelta(seconds=row["conservative_gap_seconds"])
        by_key[key] = (cut, accepted, row["uses"])
    return by_key


def latest_legacy_utc(row):
    local = datetime.fromisoformat(f'{row["date"]}T{row["time"]}').replace(tzinfo=timezone.utc)
    hours, minutes = divmod(abs(int(Decimal(row["zone"]))), 100)
    if hours > 14 or minutes > 59:
        raise ValueError("Неизвестный формат смещения старого журнала")
    return local + timedelta(hours=hours, minutes=minutes)


def full_text_path(key):
    cik, accession = key
    return f'/Archives/edgar/data/{cik}/{accession.replace("-", "")}/{accession}.txt'


def legacy_events(log, filings, day):
    for row in log:
        if row["extention"] != ".txt" or row["code"] not in ("200", "200.0"):
            continue
        if row["idx"] not in ("0", "0.0") or not row["cik"] or not row["size"]:
            continue
        key = (int(Decimal(row["cik"])), row["accession"])
        if key not in filings or int(Decimal(row["size"])) <= 0:
            continue
        if row["date"] != day:
            raise ValueError("Дата строки не совпадает с датой архива")
        latest = latest_legacy_utc(row)
        if filings[key][1] <= latest < filings[key][0]:
            yield key, latest, {"raw_time": row["date"] + "T" + row["time"],
                                "zone": row["zone"], "status": 200,
                                "file_size": int(Decimal(row["size"]))}


def recent_events(log, filings, day):
    paths = {full_text_path(key): key for key in filings}
    for row in log:
        key = paths.get(row["uri_path"])
        if key is None:
            continue
        time = datetime.fromisoformat(row["_time"])
        if time.date().isoformat() != day:
            raise ValueError("Дата строки не совпадает с датой архива")
        if filings[key][1] <= time < filings[key][0]:
            yield key, time.astimezone(timezone.utc), {"raw_time": row["_time"],
                                                      "status": None, "file_size": None}


def audit_day(raw_dir, rows, day, stem, sha, evidence_type):
    archive = raw_dir / f"{stem}.zip"
    if sec.sha(archive) != sha:
        raise ValueError(f"Отпечаток не совпадает: {archive}")
    filings = lookup_rows(rows, day)
    log = read_log(archive, f"{stem}.csv")
    if evidence_type == "status_available":
        events = legacy_events(log, filings, day)
    else:
        events = recent_events(log, filings, day)

    event_counts = Counter()
    earliest = {}
    for key, time, evidence in events:
        event_counts[key] += 1
        if key not in earliest or time < earliest[key][0]:
            earliest[key] = time, evidence
    records = []
    for key, (time, evidence) in sorted(earliest.items()):
        cut, _, uses = filings[key]
        records.append({
            "cik": key[0], "accession": key[1], "full_text_path": full_text_path(key),
            "signal_utc": cut.isoformat(), "uses": uses, "qualifying_events": event_counts[key],
            "event_utc_upper_bound": time.isoformat(), **evidence,
        })
    return {
        "archive_date": day, "archive_sha256": sha, "evidence_type": evidence_type,
        "candidates": len(filings), "candidate_uses": sum(row[2] for row in filings.values()),
        "matched": len(records), "matched_uses": sum(row["uses"] for row in records),
        "records": records,
    }


def run(raw_dir):
    if sec.sha(TIMING) != TIMING_SHA:
        raise ValueError("Отпечаток таблицы отсечек не совпадает")
    with gzip.open(TIMING, "rt", encoding="utf-8") as source:
        rows = json.load(source)["rows"]
    return {
        "timing_bundle_sha256": TIMING_SHA, "bridge_keys": len(rows),
        "bridge_uses": sum(row["uses"] for row in rows),
        "audits": [audit_day(raw_dir, rows, day, *archive) for day, archive in ARCHIVES.items()],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw-dir", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(run(args.raw_dir), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
