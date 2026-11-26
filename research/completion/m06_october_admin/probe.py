"""Проверить датированные статусы CTA/UTP без чтения цен и исходов портфеля."""

import argparse
from collections import Counter, defaultdict
import csv
import gzip
from hashlib import sha256
import json
from pathlib import Path

import pyarrow.parquet as pq


SIGNAL = "2022-09-30"
SESSION = "20221003"
CLOSE_ET = "160000000000000"
BASE = "https://ftp.nyse.com/Historical%20Data%20Samples/DAILY%20TAQ/"
SIZE = {"CTS": 99_744_464, "UTP": 59_290_767}
WATCH = {"DXC", "BWA", "BRK.B", "CMCSA", "GOOGL"}
UTP_ALIASES = {
    "CMCS A": ("CMCSA", "CUSIP.20030N101", "https://www.sec.gov/Archives/edgar/data/1166691/000116669122000030/cmcsa-20220630.htm"),
    "GOOG L": ("GOOGL", "CUSIP.02079K305", "https://www.sec.gov/Archives/edgar/data/1652044/000119312522193655/d336210d8k.htm"),
}
FIELDS = {
    "CTS": (
        "Timestamp", "Symbol", "Message Category", "Message Type", "Message Sequence Number",
        "Participant Identifier", "Participant Timestamp", "Security Status", "Halt Reason",
        "Limit Up/Limit Down Indicator", "Market Wide Circuit Breaker Status",
    ),
    "UTP": (
        "Timestamp", "Symbol", "Message Category", "Message Type", "Message Sequence Number",
        "Market Center Originator ID", "Participant Timestamp", "Trading Action Code", "Trading Action Reason",
        "Trading Action Timestamp", "LULDPrice Band Indicator", "Market Wide Circuit Breaker Status",
    ),
}


def digest(path):
    with path.open("rb") as handle:
        checksum = sha256()
        while block := handle.read(1 << 20):
            checksum.update(block)
    return checksum.hexdigest()


def normalize(raw):
    return ".".join(raw.strip().upper().replace("/", ".").replace("-", ".").split())


def frozen_roster(repo, cfo):
    completion = repo / "research/completion"
    admissions = repo / "research/data_foundation/s02/admissions.parquet"
    anchors = completion / "m02_reserved_anchor_supplement/valuation_candidates.parquet"
    receipt = completion / "m02_reserved_cfo_crosscheck/summary.json"
    cfo_sha = digest(cfo)
    assert cfo_sha == json.loads(receipt.read_text())["reconstructed_rows_csv_sha256"]
    cfo_keys = set()
    with cfo.open(newline="") as handle:
        for row in csv.DictReader(handle):
            if row["signal_date"] == SIGNAL and row["status"] == "observed_asof_in_saved_snapshot":
                cfo_keys.add(row["security_id"])
    columns = ["signal_date", "security_id", "ticker"]
    admitted = [row for row in pq.read_table(admissions, columns=columns).to_pylist()
                if str(row["signal_date"])[:10] == SIGNAL]
    roster = {normalize(row["ticker"]): row["security_id"] for row in admitted}
    assert len(roster) == len(admitted) == len(set(roster.values())) == 421 and len(cfo_keys) == 311
    assert all(roster.get(symbol) == cusip for symbol, cusip, _ in UTP_ALIASES.values())
    candidate = {normalize(row["ticker"]): row["security_id"]
                 for row in pq.read_table(anchors, columns=columns + ["potential_next_mark"]).to_pylist()
                 if str(row["signal_date"])[:10] == SIGNAL and row["potential_next_mark"]
                 and row["security_id"] in cfo_keys}
    assert len(candidate) == 308 and candidate.items() <= roster.items()
    return roster, candidate, {
        "s02_admission_sha256": digest(admissions), "m02_anchor_sha256": digest(anchors),
        "cfo_rows_sha256": cfo_sha, "cfo_receipt_sha256": digest(receipt),
    }


def time(value):
    if not value.strip() or set(value) == {"0"}:
        return None
    value = value.strip()
    assert len(value) == 15 and value.isascii() and value.isdecimal(), value
    assert int(value[:2]) < 24 and int(value[2:4]) < 60 and int(value[4:6]) < 60, value
    return value


def inspect(path, side, roster, candidate):
    assert path.stat().st_size == SIZE[side]
    counts, summaries, market = Counter(), Counter(), Counter()
    seen, feed_spellings, transitions = set(), defaultdict(set), defaultdict(list)
    watch = {symbol: Counter() for symbol in sorted(WATCH)}
    watch_events = defaultdict(list)
    row_count = 0
    with gzip.open(path, "rt", encoding="utf-8", newline="") as handle:
        header = handle.readline().strip("\r\n").split("|")
        assert len(header) == len(set(header))
        positions = [header.index(name) for name in FIELDS[side]]
        for line in handle:
            fields = line.rstrip("\r\n").split("|", len(header) - 1)
            if fields[0] == "END":
                assert len(fields) >= 3 and fields[1] == SESSION and int(fields[2]) == row_count
                assert not any(field.strip() for field in fields[3:])
                assert handle.read(1) == "", "Лишняя строка после END"
                break
            assert len(fields) == len(header), (side, row_count)
            row_count += 1
            stamp, raw, category, kind, sequence, origin, participant, action, reason, *aux = (
                fields[index].strip() for index in positions
            )
            alias = UTP_ALIASES.get(raw) if side == "UTP" else None
            symbol = normalize(raw) if alias is None else alias[0]
            class_key = f"{category}/{kind}"
            counts[class_key] += 1
            if aux[-1]:
                assert aux[-1] in {"1", "2", "3"}
                market[aux[-1]] += 1
            if symbol not in roster:
                continue
            seen.add(symbol)
            feed_spellings[symbol].add(raw)
            summaries[class_key] += symbol in candidate
            if symbol in watch:
                watch[symbol][f"{class_key}/{action or '-'}"] += 1
                if action and (side == "UTP" or action != "F"):
                    watch_events[symbol].append({
                        "class": class_key, "code": action, "originator": origin,
                        "sip_time_et": time(stamp), "participant_time_et": time(participant),
                        "reason": reason,
                    })
            if side == "CTS" and (class_key != "T/S" or action not in {"2", "3"}):
                continue
            if side == "UTP" and (class_key not in {"A/H", "A/K"} or action not in {"H", "P", "Q", "T", "Z"}):
                continue
            transitions[symbol].append({
                "symbol": symbol, "security_id": roster[symbol], "joint_candidate": symbol in candidate,
                "class": class_key, "source_symbol": raw, "originator": origin, "code": action,
                "reason": reason, "sequence": int(sequence), "sip_time_et": time(stamp),
                "participant_time_et": time(participant), "action_time_et": time(aux[0]) if side == "UTP" else None,
            })
        else:
            raise ValueError(f"Нет терминальной строки END в {side}")

    latest = []
    for events in transitions.values():
        events.sort(key=lambda row: (row["sip_time_et"], row["sequence"]))
        by_scope = {}
        for event in events:
            if event["sip_time_et"] <= CLOSE_ET:
                scope = "cross_sro" if event["class"] == "A/H" else event["originator"]
                by_scope[scope] = event
        blocking = {"2"} if side == "CTS" else {"H", "P", "Q"}
        latest.extend({**event, "status_scope": scope} for scope, event in by_scope.items()
                      if event["code"] in blocking)
    return seen, {
        "url": BASE + path.name, "bytes": path.stat().st_size, "sha256": digest(path),
        "all_rows_with_valid_gzip_and_end": row_count, "all_message_classes": dict(sorted(counts.items())),
        "s02_symbols_with_admin": len(seen), "joint_symbols_with_admin": len(seen & candidate.keys()),
        "joint_message_classes": {key: value for key, value in sorted(summaries.items()) if value},
        "market_wide_breaker_level_records": dict(market),
        "s02_status_transitions": [row for symbol in sorted(transitions) for row in transitions[symbol]],
        "last_observed_blocking_status_at_close": sorted(
            latest, key=lambda row: (row["symbol"], row["status_scope"]),
        ),
        "watch": {symbol: {
            "in_s02": symbol in roster, "joint_candidate": symbol in candidate,
            "feed_spellings": sorted(feed_spellings[symbol]), "admin_status_classes": dict(sorted(watch[symbol].items())),
            "individual_non_band_status_messages": watch_events[symbol],
        } for symbol in sorted(WATCH)},
    }


def run(repo, cfo, folder):
    roster, candidate, metadata = frozen_roster(repo, cfo)
    seen, reports = {}, {}
    for side in ("CTS", "UTP"):
        path = folder / f"EQY_US_ALL_ADMIN_{side}_{SESSION}.gz"
        seen[side], reports[side] = inspect(path, side, roster, candidate)
    union = seen["CTS"] | seen["UTP"]
    alias_receipts = {
        raw: {"ticker": ticker, "security_id": cusip, "issuer_filing": filing,
              "message_classes": reports["UTP"]["watch"][ticker]["admin_status_classes"]}
        for raw, (ticker, cusip, filing) in UTP_ALIASES.items()
        if raw in reports["UTP"]["watch"][ticker]["feed_spellings"]
    }
    return {
        "status_file_audit": "PASS", "strict_close_admission": "BLOCK",
        "signal": SIGNAL, "session": "2022-10-03", "regular_close_et": CLOSE_ET,
        "sources": reports, "roster_inputs": metadata, "explicit_utp_aliases": alias_receipts,
        "s02_denominator": len(roster), "joint_denominator": len(candidate),
        "any_admin_s02": len(union), "any_admin_joint": len(union & candidate.keys()),
        "cross_tape_admin_overlap_joint": len(seen["CTS"] & seen["UTP"] & candidate.keys()),
        "s02_symbols_without_admin_match": sorted(roster.keys() - union),
        "joint_symbols_without_admin_match": sorted(candidate.keys() - union),
        "reserve_strategy_outcomes_read": False, "market_price_fields_used": False,
        "strict_ledger_months_changed": 0,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--cfo-rows", type=Path, required=True)
    parser.add_argument("--archives", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(run(args.repo, args.cfo_rows, args.archives), ensure_ascii=False, indent=2))
