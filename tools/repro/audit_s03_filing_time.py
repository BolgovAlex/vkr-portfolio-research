"""Compare EDGAR acceptance clocks with every use in the released S03 bridge."""

import argparse
from collections import Counter
import csv
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from tools.repro import audit_s03_sec_quarters as sec
from tools.repro.audit_s03_sec_bridge import EXPECTED, KEYS, REPO
from tools.repro.audit_s03_sec_mirror import SUB_FIELDS, csv_rows


BRIDGE = "research/stages/s03/bridge/provenance_development.parquet"
CALENDAR = "data/long_history/market/sessions.csv"
MIRROR_SUB = "research/stages/s03/sec_quarter_audit/public_mirror/sub.csv.gz"
PRIMARY = REPO / "research/stages/s03/sec_quarter_audit/filing_time/primary_accepted.json"
INPUT_SHA = {
    BRIDGE: sec.REPO_HASHES[BRIDGE],
    CALENDAR: "d3e827134a0ea25309a5406c259a0d95a63160e7384d037ecaaa77659da8d838",
    MIRROR_SUB: "56749b3cd02b25406cbe91c34857bc2959fe50b8a50888eb46997de4de78ac47",
}
EASTERN = ZoneInfo("America/New_York")
EST_FIXED = timezone(timedelta(hours=-5))
MINUTE_MARGIN = timedelta(minutes=1)


def calendar_signals():
    signals = {}
    with (REPO / CALENDAR).open(newline="", encoding="utf-8") as source:
        for row in csv.DictReader(source):
            if row["date"] > "2021-12-31":
                break
            if row["signal_at_utc"]:
                when = datetime.fromisoformat(row["signal_at_utc"])
                assert when.utcoffset() == timedelta(0)
                assert row["date"] not in signals
                signals[row["date"]] = when
    assert list(signals.values()) == sorted(set(signals.values()))
    return signals


def bridge_uses(signals):
    columns = ["issuer_cik", "accession", "period_end", "signal_date", "source_filed", "available_date"]
    uses = pd.read_parquet(REPO / BRIDGE, columns=columns).dropna(subset=["accession"])
    assert not uses[columns].isna().any().any()
    assert uses.source_filed.between("2009-10-01", "2021-12-31").all()
    assert uses.signal_date.le("2021-12-31").all()
    assert set(uses.signal_date) <= set(signals)
    assert uses.available_date.le(uses.signal_date).all()
    assert uses.period_end.le(uses.source_filed).all()
    grouped = uses.rename(columns={"issuer_cik": "cik"}).groupby(KEYS, sort=True).agg(
        first_signal=("signal_date", "min"),
        last_signal=("signal_date", "max"),
        source_filed=("source_filed", "first"),
        filed_versions=("source_filed", "nunique"),
        available_date=("available_date", "first"),
        available_versions=("available_date", "nunique"),
        uses=("signal_date", "size"),
    ).reset_index()
    assert (len(grouped), len(uses)) == EXPECTED["full"]
    assert grouped.accession.is_unique
    assert grouped.filed_versions.eq(1).all() and grouped.available_versions.eq(1).all()
    return grouped.to_dict("records")


def filing_times(accepted, primary):
    official = list(csv_rows(REPO / MIRROR_SUB, SUB_FIELDS))
    projected = list(csv_rows(accepted, [*SUB_FIELDS, "accepted"]))
    present = [{field: row[field] for field in SUB_FIELDS} for row in projected if row["cik"]]
    assert present == official, "The acceptance projection changed the released SUB fields"
    by_accession = {row["adsh"]: row for row in projected}
    primary_rows = json.loads(primary.read_bytes())["rows"]
    overrides = {row["accession"]: row for row in primary_rows}
    assert len(by_accession) == len(projected) and len(overrides) == len(primary_rows)
    return by_accession, overrides


def check_clock(filing, mirror, original, signals):
    accession = filing["accession"]
    row = mirror[accession]
    metadata_matches = (row["cik"] == filing["cik"] and
                        row["filed"] == filing["source_filed"].replace("-", ""))
    provenance = "mirror_sub_minute"
    accepted = row["accepted"] if metadata_matches else ""
    extra = MINUTE_MARGIN
    if accession in original:
        assert not metadata_matches
        source = original[accession]
        assert source["cik"] == filing["cik"] and source["filed"] == filing["source_filed"]
        assert source["source_url"].startswith("https://www.sec.gov/Archives/edgar/data/")
        provenance, accepted, extra = "sec_filing_index_seconds", source["accepted"], timedelta(0)

    first_cut = signals[filing["first_signal"]]
    result = {key: filing[key] for key in KEYS + [
        "uses", "source_filed", "available_date", "first_signal", "last_signal",
    ]}
    result.update({"source": provenance, "accepted_local": accepted, "first_signal_utc": first_cut.isoformat()})
    if not accepted:
        return {**result, "status": "unknown_acceptance"}
    clock = datetime.fromisoformat(accepted)
    assert clock.tzinfo is None and (provenance != "mirror_sub_minute" or clock.second == 0)
    eastern = clock.replace(tzinfo=EASTERN, fold=1).astimezone(timezone.utc) + extra
    fixed = clock.replace(tzinfo=EST_FIXED).astimezone(timezone.utc) + extra
    conservative = max(eastern, fixed)
    return {
        **result,
        "accepted_minute_buffer_seconds": int(extra.total_seconds()),
        "eastern_gap_seconds": int((first_cut - eastern).total_seconds()),
        "fixed_est_gap_seconds": int((first_cut - fixed).total_seconds()),
        "conservative_gap_seconds": int((first_cut - conservative).total_seconds()),
        "accepted_local_day_after_filed": clock.date().isoformat() > filing["source_filed"],
        "accepted_local_day_on_or_after_available": clock.date().isoformat() >= filing["available_date"],
        "status": ("before_first_signal" if conservative < first_cut else "on_or_after_first_signal"),
    }


def run(accepted, primary):
    for path, digest in INPUT_SHA.items():
        assert sec.sha(REPO / path) == digest, path
    signals = calendar_signals()
    uses = bridge_uses(signals)
    mirror, original = filing_times(accepted, primary)
    assert set(mirror) == {row["accession"] for row in uses}
    assert set(original) <= set(mirror)
    rows = [check_clock(filing, mirror, original, signals) for filing in uses]
    measured = [row for row in rows if "conservative_gap_seconds" in row]
    by_status = Counter(row["status"] for row in rows)
    return {
        "analysis": "EDGAR_acceptance_vs_released_signal_cutoff",
        "reference_commit": "0b036348569896722c59c8f3b88697e1f1322606",
        "repository_inputs_sha256": INPUT_SHA,
        "accepted_projection_sha256": sec.sha(accepted),
        "primary_acceptance_sha256": sec.sha(primary),
        "bridge_keys": len(rows), "bridge_rows": sum(row["uses"] for row in rows),
        "accepted_source_counts": dict(Counter(row["source"] for row in measured)),
        "key_status_counts": dict(by_status),
        "bridge_row_status_counts": {
            status: sum(row["uses"] for row in rows if row["status"] == status) for status in by_status
        },
        "accepted_local_day_after_filed": sum(row["accepted_local_day_after_filed"] for row in measured),
        "accepted_local_day_on_or_after_available": sum(row["accepted_local_day_on_or_after_available"] for row in measured),
        "minimum_conservative_gap": min(measured, key=lambda row: row["conservative_gap_seconds"]),
        "public_dissemination_observed": False,
        "reserved_outcomes_read": False,
        "rows": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accepted", type=Path, required=True)
    parser.add_argument("--primary", type=Path, default=PRIMARY)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = run(args.accepted, args.primary)
    with args.output.open("x", encoding="utf-8") as output:
        json.dump(result, output, indent=2, ensure_ascii=False, allow_nan=False)
        output.write("\n")


if __name__ == "__main__":
    main()
