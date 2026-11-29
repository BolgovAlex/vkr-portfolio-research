"""Проверить аналитическое покрытие S02 на доступных сигналах 2026 года."""

from argparse import ArgumentParser
from collections import Counter
from contextlib import contextmanager
import csv
from gzip import open as gzopen
import importlib
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import exchange_calendars as xcals
import pandas as pd

from tools.data_foundation.s02_panel import checksum


ROOT = Path(__file__).resolve().parents[2]
STAGE = ROOT / "tools/stage_close/s02"
PROTOCOL = ROOT / "research/stage_close/s02/protocol.json"
ADMISSIONS = ROOT / "research/data_foundation/s02/admissions.parquet"
LEGACY = ROOT / "research/completion/m02_reserved_late_supplement/sec_submissions.json.gz"
ARCHIVE_MANIFEST = ROOT / "research/data_coverage_1990/manifest.json"
END = pd.Timestamp("2026-11-13")
SNAPSHOT = pd.Timestamp("2025-12-31")
FUND_URL = "https://www.sec.gov/Archives/edgar/data/884394"
SEC_INDEX = "CIK0000884394.json"
FIXED_INPUTS = {
    PROTOCOL: "2cefcd30869b82da64128751c8c8976966236483fea7116523b4b13b8f9682c2",
    ADMISSIONS: "a131cef774e4ef629487019f2d4a063b44c571ae3a6ec223eed759a965682ffa",
    LEGACY: "b3d41200bc403c002d905b5780d57f66b64a0edab818a80e8a2593047ae178af",
    ARCHIVE_MANIFEST: "bc1589440958fb43a0ba1a1d17758b8706d4460a09522e2d16375af295efb45e",
    ROOT / "data/long_history/market/sessions.csv": "d3e827134a0ea25309a5406c259a0d95a63160e7384d037ecaaa77659da8d838",
    STAGE / "build.py": "14b39ace24205f888c6da602a6ae6a67d5ecebcf9539cf9d716786bd20767ab0",
    STAGE / "parse_filings.py": "c036654ac22cf59ea341e40164152d92b51cee8a4c9a479ed5706f1119ee4e65",
    STAGE / "collect.py": "2f3c53fe3e21054d50f927eb85b101949fc8c01116e2fe37a83ce43c96ddfeae",
}
FRESH = {
    SEC_INDEX: "54398bef107f4399e17c418f63621f63c5156440f5a3ec0c2e13342172970011",
    "0001410368-25-031962.xml": "407ce7dab8150788f6339490ba3abadd60d56ced87b4b2ecfcecc0353816cf21",
    "0001410368-26-020131.xml": "2a2d0f79ff374b85b73997a4ff2af807a3fe559875d46af235eebf7e18b34601",
    "0001410368-26-055357.xml": "15293bbf92268cdc02e39cb8116eae2ad64dfc7afb16a751e48b9bf232f4fb00",
    "0001410368-26-089410.xml": "5a8faea251c09850a2d0baacd89f98fbb892209b7c88d186edba8cab6293e62f",
}
DETAIL_FIELDS = (
    "security_id", "issuer_name", "issue_title", "currency", "ticker", "provider_ticker",
    "ticker_evidence_accession", "ticker_known_at_utc", "anchor_count", "oldest_anchor",
    "max_relative_anchor_error", "warmup_sessions", "status", "analytical_eligible",
)


@contextmanager
def native_s02():
    sys.path.insert(0, str(STAGE))
    try:
        yield importlib.import_module("build"), importlib.import_module("parse_filings")
    finally:
        sys.path.remove(str(STAGE))


def frozen_receipts(archive_paths):
    dates = json.loads(ARCHIVE_MANIFEST.read_text())
    sources = {ROOT / item["path"]: item["sha256"] for item in dates["inputs"]}
    if dates["end"] != END.date().isoformat():
        raise ValueError("Changed calendar boundary")
    required = {**FIXED_INPUTS, **{path: sources[path] for path in archive_paths}}
    for path, expected in required.items():
        if checksum(path) != expected:
            raise ValueError(f"Wrong source version: {path}")
    return {path.relative_to(ROOT).as_posix(): sha for path, sha in required.items()}


def load_positions(raw_dir, temp, parser, last_signal):
    for name, expected in FRESH.items():
        if checksum(raw_dir / name) != expected:
            raise ValueError(f"Wrong SEC snapshot: {name}")
    sec = json.loads((raw_dir / SEC_INDEX).read_bytes())
    if int(sec["cik"]) != 884394 or sec["filings"]["files"]:
        raise ValueError("The fixed SEC index should contain this fund's complete table")
    recent = sec["filings"]["recent"]
    columns = ("accessionNumber", "form", "reportDate", "filingDate", "acceptanceDateTime")
    records = {
        accession: {"accession": accession, "form": form, "report_date": end,
                    "filing_date": filed, "accepted_at_utc": accepted}
        for accession, form, end, filed, accepted in zip(*(recent[col] for col in columns), strict=True)
        if form.startswith("NPORT-P") and end >= "2024-03-31"
    }
    with gzopen(LEGACY, "rt", encoding="utf-8") as source:
        old = {entry["accession"]: entry for entry in json.load(source)["reports"]}
    all_positions, receipts = [], []
    for accession, original in sorted(records.items(), key=lambda pair: pair[1]["report_date"]):
        available_at = parser.available_at(original)
        if available_at > last_signal:
            receipts.append({**original, "available_at_utc": available_at.isoformat(),
                             "status": "outside_signal_window"})
            continue
        name = accession + ".xml"
        if name in FRESH:
            path, digest = raw_dir / name, FRESH[name]
            url = f"{FUND_URL}/{accession.replace('-', '')}/primary_doc.xml"
            representation = "sec_primary_xml"
        else:
            path = temp / name
            entry = old[accession]
            path.write_bytes(entry["embedded_primary_xml"].encode("utf-8"))
            digest, url = entry["reconstructed_primary_xml_sha256"], entry["complete_submission_url"]
            representation = "xml_section_of_complete_submission"
        rows = parser.parse_nport({**original, "file": str(path), "sha256": digest})
        all_positions.extend(rows)
        receipts.append({**original, "available_at_utc": available_at.isoformat(),
                         "status": representation, "url": url, "sha256": digest, "positions": len(rows)})
    positions = pd.DataFrame(all_positions)
    positions["issuer_key"] = positions.issuer_name.map(parser.normalize_name)
    positions["holding_key"] = positions.cusip.fillna(positions["isin"])
    positions["price_reported"] = positions.value_usd / positions.shares
    return positions, receipts


def calendar():
    month_end = END + pd.offsets.MonthEnd(0)
    exchange_schedule = xcals.get_calendar("XNYS").schedule.loc["2024-01-01":month_end]
    schedule = exchange_schedule.loc[:END].copy()
    assert schedule.index[-1] == END
    utc_days = schedule.index.strftime("%Y-%m-%d")
    schedule["daily_bar_available_at_utc"] = pd.to_datetime(utc_days + "T22:00:00Z", utc=True)
    schedule["signal_at_utc"] = pd.to_datetime(utc_days + "T23:00:00Z", utc=True)
    assert pd.to_datetime(schedule.close, utc=True).lt(schedule.daily_bar_available_at_utc).all()
    legacy = pd.read_csv(ROOT / "data/long_history/market/sessions.csv",
                         usecols=["date", "is_month_end", "signal_at_utc", "daily_bar_available_at_utc"],
                         parse_dates=["date"])
    controls = legacy.loc[legacy.is_month_end & legacy.date.between("2024-01-01", SNAPSHOT)]
    for field in ("signal_at_utc", "daily_bar_available_at_utc"):
        assert (schedule.loc[controls.date, field].to_numpy()
                == pd.to_datetime(controls[field], utc=True, format="mixed").to_numpy()).all()
    year = exchange_schedule.loc["2026"]
    month_ends = year.groupby(year.index.to_period("M")).tail(1).index
    return schedule, month_ends[month_ends <= END]


def dated_proxies():
    rows = pd.read_parquet(ADMISSIONS,
                           columns=["signal_date", "security_id", "ticker", "ticker_known_at_utc",
                                    "ticker_observed_date", "ticker_evidence_accession", "cusip_known_at_utc"],
                           filters=[("signal_date", "=", SNAPSHOT)])
    assert len(rows) == 441 and rows.security_id.is_unique
    assert rows.ticker_evidence_accession.unique().tolist() == ["0002000324-25-004145"]
    assert rows.ticker_known_at_utc.nunique() == 1
    assert rows.cusip_known_at_utc.le(rows.ticker_known_at_utc).all()
    return rows.assign(cusip=rows.security_id.str.removeprefix("CUSIP.")).rename(columns={
        "ticker_known_at_utc": "available_at_utc", "ticker_observed_date": "meeting_date",
        "ticker_evidence_accession": "accession",
    })


def clean_records(rows):
    return (pd.DataFrame(rows).reindex(columns=DETAIL_FIELDS).astype(object)
            .where(lambda rows: rows.notna(), None).to_dict("records"))


def run(raw_dir):
    config = json.loads(PROTOCOL.read_bytes())
    dates, signals = calendar()
    proxy = dated_proxies()
    proxy["issuer_key"] = proxy["cusip"]
    with native_s02() as (s02, parser), TemporaryDirectory() as directory:
        hashes = frozen_receipts((s02.ARCHIVE, s02.NONTRADE))
        positions, sources = load_positions(raw_dir, Path(directory), parser,
                                            dates.loc[signals[-1], "signal_at_utc"])
        quotes, providers = s02.load_quotes(dates.loc[:signals[-1]], proxy, config)
        months = []
        for day in signals:
            at = dates.loc[day, "signal_at_utc"]
            complete, complete_status = s02.quote_assets(positions, proxy, dates, quotes, providers, config, day)
            past_dates = dates.loc[:day]
            known = proxy.loc[proxy.available_at_utc.le(at)]
            past_quotes, past_providers = s02.load_quotes(past_dates, known, config)
            rows, status = s02.quote_assets(
                positions.loc[positions.available_at_utc.le(at)], known, past_dates,
                past_quotes, past_providers, config, day,
            )
            assert status == complete_status == "cohort_available"
            assert [row for row in rows if row["analytical_eligible"]] == [
                row for row in complete if row["analytical_eligible"]
            ]
            counts = Counter(row["status"] for row in rows)
            admitted = sum(row["analytical_eligible"] for row in rows)
            months.append({
                "signal_date": day.date().isoformat(), "signal_at_utc": at.isoformat(),
                "membership_accession": rows[0]["membership_accession"],
                "membership_report_date": rows[0]["membership_report_date"].date().isoformat(),
                "membership_available_at_utc": rows[0]["membership_available_at_utc"].isoformat(),
                "expected_holdings": len(rows), "analytical_candidates": admitted,
                "reaches_analytical_width": admitted >= config["minimum_release_cross_section"],
                "prefix_replay_agrees": True, "status_counts": dict(sorted(counts.items())),
                "records": clean_records(rows),
            })
    partial_month = None if END in signals else END.strftime("%Y-%m")
    return {"through": END.date().isoformat(), "partial_month": partial_month,
            "project_inputs_sha256": hashes, "official_inputs_sha256": FRESH,
            "published_reports": sources, "signals": months}


def write_monthly(path, result):
    rows = [{key: value for key, value in signal.items() if key not in ("status_counts", "records")}
            for signal in result["signals"]]
    with path.open("w", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--raw-dir", type=Path, required=True)
    parser.add_argument("--monthly-csv", type=Path)
    args = parser.parse_args()
    result = run(args.raw_dir)
    if args.monthly_csv:
        write_monthly(args.monthly_csv, result)
    print(json.dumps(result, ensure_ascii=False, indent=2,
                     default=lambda value: value.isoformat(), allow_nan=False))


if __name__ == "__main__":
    main()
