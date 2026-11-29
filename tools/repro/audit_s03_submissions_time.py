"""Сверить точные отметки принятия EDGAR с первыми отсечками моста S03."""

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timedelta
import gzip
import json
from pathlib import Path
import re
from zoneinfo import ZoneInfo

from tools.repro.audit_s03_public_edgar_logs import TIMING, TIMING_SHA, sec


SOURCE = "https://data.sec.gov/submissions/"
FILE_NAME = re.compile(r"CIK(?P<cik>[0-9]{10})(?:-submissions-[0-9]+)?\.json")
FIELDS = ("accessionNumber", "acceptanceDateTime", "filingDate", "reportDate", "form")
EASTERN = ZoneInfo("America/New_York")


def source_records(raw, by_cik):
    candidates = defaultdict(set)
    files = []
    for path in sorted(raw.glob("CIK*.json")):
        name = FILE_NAME.fullmatch(path.name)
        if name is None or name["cik"] not in by_cik:
            raise ValueError(f"Неизвестный файл для моста: {path.name}")
        cik = name["cik"]
        data = json.loads(path.read_bytes())
        if path.name == f"CIK{cik}.json":
            if int(data["cik"]) != int(cik):
                raise ValueError(f"CIK в ответе не совпал: {path.name}")
            data = data["filings"]["recent"]
        matches = 0
        for accession, *facts in zip(*(data[field] for field in FIELDS), strict=True):
            if accession in by_cik[cik]:
                candidates[(cik, accession)].add((*facts, path.name))
                matches += 1
        files.append({"url": SOURCE + path.name, "bytes": path.stat().st_size,
                      "sha256": sec.sha(path), "bridge_rows": matches})
    return candidates, files


def resolve(row, candidates):
    observed = defaultdict(list)
    for *facts, file in sorted(candidates, key=repr):
        observed[tuple(facts)].append(file)
    result = {key: row[key] for key in ("cik", "accession", "period_end", "uses", "first_signal_utc")}
    if len(observed) != 1:
        result["status"] = "not_found" if not observed else "conflicting_records"
        result["source_records"] = [
            {**dict(zip(FIELDS[1:], facts, strict=True)), "files": files}
            for facts, files in observed.items()
        ]
        return result
    (raw_accepted, filed, report_date, form), files = next(iter(observed.items()))
    result.update({"acceptanceDateTime": raw_accepted, "filingDate": filed,
                   "reportDate": report_date, "form": form, "files": files})
    if not raw_accepted:
        result["status"] = "timestamp_missing"
        return result
    exact = datetime.fromisoformat(raw_accepted)
    if exact.utcoffset() != timedelta(0):
        raise ValueError(f"Ожидалась отметка в UTC: {raw_accepted}")
    cutoff = datetime.fromisoformat(row["first_signal_utc"])
    old_upper = cutoff - timedelta(seconds=row["conservative_gap_seconds"])
    et = exact.astimezone(EASTERN).replace(tzinfo=None)
    old_local = datetime.fromisoformat(row["accepted_local"])
    result.update({
        "status": "before_signal" if exact < cutoff else "at_or_after_signal",
        "seconds_before_signal": (cutoff - exact).total_seconds(),
        "seconds_vs_prior_conservative_utc": (exact - old_upper).total_seconds(),
        "seconds_vs_prior_local": (et - old_local).total_seconds(),
        "filing_date_agrees": filed == row["source_filed"],
        "report_date_agrees": report_date == row["period_end"],
    })
    return result


def run(raw):
    if sec.sha(TIMING) != TIMING_SHA:
        raise ValueError("Отпечаток исходных отсечек изменился")
    with gzip.open(TIMING, "rt", encoding="utf-8") as source:
        rows = json.load(source)["rows"]
    by_cik = defaultdict(set)
    for row in rows:
        by_cik[row["cik"]].add(row["accession"])
    candidates, files = source_records(raw, by_cik)
    results = [resolve(row, candidates[(row["cik"], row["accession"])]) for row in rows]
    measured = [r for r in results if "seconds_before_signal" in r]
    counts = Counter(r["status"] for r in results)
    uses = Counter()
    for row in results:
        uses[row["status"]] += row["uses"]
    return {
        "timing_bundle_sha256": TIMING_SHA, "target_filings": len(rows),
        "target_ciks": len(by_cik), "counts": dict(sorted(counts.items())),
        "bridge_uses": dict(sorted(uses.items())), "source_receipts": files,
        "minimum_gap_record": min(measured, key=lambda r: r["seconds_before_signal"]) if measured else None,
        "later_than_prior_conservative_clock": sum(r["seconds_vs_prior_conservative_utc"] > 0 for r in measured),
        "maximum_seconds_vs_prior_conservative_clock": max(
            (r["seconds_vs_prior_conservative_utc"] for r in measured), default=None
        ),
        "different_filing_date": sum(not r["filing_date_agrees"] for r in measured),
        "different_period_end": sum(not r["report_date_agrees"] for r in measured),
        "records": results,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw-dir", required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps(run(args.raw_dir), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
