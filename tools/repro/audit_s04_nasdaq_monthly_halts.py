"""Сверить датированные остановки Nasdaq с назначенными сессиями S04."""

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date
import json
from pathlib import Path
from xml.etree import ElementTree

from tools.data_foundation.s04_status_coverage import CAUSAL, CUTOFF, NASDAQ, NS, inputs, sha256
from tools.data_foundation.s04_status_verify import CALENDAR, as_datetime, market_clock, rss_date
from tools.stage_close.s03 import file_info


@dataclass(frozen=True, order=True)
class Halt:
    symbol: str
    market: str
    reason: str
    start_day: str
    start_time: str
    resume_day: str
    resume_time: str

    @property
    def start_key(self):
        return self.symbol, self.market, self.reason, self.start_day, self.start_time


def archive_day(raw_dir, day):
    xml_path, receipt_path = (raw_dir / f"{day}.{extension}" for extension in ("xml", "json"))
    raw = xml_path.read_bytes()
    receipt = json.loads(receipt_path.read_text())
    compact = date.fromisoformat(day).strftime("%m%d%Y")
    url = f"{NASDAQ}feed=tradehalts&haltdate={compact}&resumedate={compact}"
    if (receipt["session"] != day or receipt["url"] != url or receipt["status"] != 200
            or receipt["sha256"] != sha256(raw) or receipt["bytes"] != len(raw)):
        raise ValueError(f"Квитанция RSS не совпала: {day}")
    channel = ElementTree.fromstring(raw).find("channel")
    rows = channel.findall("item")
    if len(rows) != receipt["records"] or int(channel.findtext(NS + "numItems")) != len(rows):
        raise ValueError(f"Число строк RSS не совпало: {day}")
    observations = []
    for item in rows:
        fields = {tag.removeprefix(NS): (item.findtext(tag) or "").strip()
                  for tag in (NS + key for key in ("IssueSymbol", "Mkt", "ReasonCode", "HaltDate",
                                                   "HaltTime", "ResumptionDate", "ResumptionTradeTime"))}
        start = rss_date(fields["HaltDate"])
        resume = rss_date(fields["ResumptionDate"])
        if day not in (start, resume):
            raise ValueError(f"Ответ не относится к дате начала или возобновления: {day}")
        resume_time = fields["ResumptionTradeTime"]
        if resume > CUTOFF.isoformat():
            resume, resume_time = "", ""
        observations.append(Halt(fields["IssueSymbol"], fields["Mkt"], fields["ReasonCode"],
                                 start, fields["HaltTime"], resume, resume_time))
    return receipt, observations


def matched_kept_intervals(by_event, keys, sessions):
    matches = []
    unresolved = []
    starts = Counter(event.start_key for event in by_event)
    for event, days in sorted(by_event.items()):
        start = as_datetime(event.start_day, event.start_time)
        end = as_datetime(event.resume_day, event.resume_time)
        known_interval = start is not None and end is not None and start < end
        conflicting_versions = starts[event.start_key] > 1
        for session, issue_id in keys.get(event.symbol, []):
            open_at, close_at = sessions[session]
            overlaps = known_interval and start <= close_at and open_at < end
            if not known_interval or conflicting_versions:
                if session in days or overlaps:
                    unresolved.append({
                        "session": session, "security_id": issue_id, **vars(event),
                        "source_sessions": sorted(days),
                        "reason_unresolved": "conflicting_resumption" if conflicting_versions else "unknown_interval",
                    })
                continue
            if overlaps:
                matches.append({
                    "session": session, "security_id": issue_id, **vars(event),
                    "source_sessions": sorted(days), "blocks_open": start <= open_at < end,
                    "blocks_close": start <= close_at < end,
                    "dates_differ": start.date() != end.date(),
                })
    return matches, unresolved


def run(raw_dir, allow_partial):
    cohort = inputs()
    if cohort.duplicated(["day", "source_symbol"]).any() or cohort.duplicated(["day", "security_id"]).any():
        raise ValueError("Тикер и выпуск должны быть однозначны внутри датированного состава S04")
    keys = defaultdict(list)
    for row in cohort.itertuples():
        keys[row.source_symbol].append((row.day.isoformat(), row.security_id))
    days = sorted(cohort["day"].astype(str).unique().tolist())
    source_receipts = []
    missing = []
    by_event = defaultdict(set)
    request_matches = Counter()
    for day in days:
        if not (raw_dir / f"{day}.json").is_file():
            if not allow_partial:
                raise ValueError(f"Нет архива RSS за {day}")
            missing.append(day)
            continue
        receipt, observations = archive_day(raw_dir, day)
        source_receipts.append(receipt)
        for event in observations:
            by_event[event].add(day)
            request_matches[event.start_day == day, event.resume_day == day] += 1
    matches, unresolved = matched_kept_intervals(by_event, keys, market_clock())
    counts = Counter(r["reason"] for r in matches)
    starts = Counter(r.start_key for r in by_event)
    return {
        "cohort_rows": len(cohort), "scheduled_sessions": len(days),
        "read_sessions": len(source_receipts), "missing_sessions": missing,
        "source_receipts": source_receipts,
        "raw_rows": sum(receipt["records"] for receipt in source_receipts),
        "request_boundary_rows": {
            "start_only": request_matches[True, False],
            "resumption_only": request_matches[False, True],
            "both": request_matches[True, True],
        },
        "unique_event_records": len(by_event), "revised_start_records": sum(n > 1 for n in starts.values()),
        "nominal_session_overlaps": len(matches),
        "open_keys": len({(r["session"], r["security_id"]) for r in matches if r["blocks_open"]}),
        "close_keys": len({(r["session"], r["security_id"]) for r in matches if r["blocks_close"]}),
        "incomplete_intervals_near_cohort": len(unresolved),
        "overlap_reasons": dict(sorted(counts.items())),
        "matched_intervals": matches, "incomplete_intervals": unresolved,
        "frozen_files": [file_info(path) for path in (CAUSAL / "nominal_signal_marks.parquet",
                                                     CAUSAL / "next_open_diagnostics.parquet", CALENDAR)],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw-dir", required=True, type=Path)
    parser.add_argument("--allow-partial", action="store_true")
    args = parser.parse_args()
    print(json.dumps(run(args.raw_dir, args.allow_partial), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
