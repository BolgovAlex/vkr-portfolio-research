"""Воспроизводит сверку 307 ключей с уже выпущенной проекцией CTA"""

import argparse
import csv
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import date
from fractions import Fraction
from pathlib import Path


if __name__ == "__main__" and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from analysis import (Pair, StudyStop, compare, identity, key, label, number, pair, require, route, uint, unique)
from report import describe, section


BASE_SHA = "02c751ef5fe7051a118a6eb96872096a91879f84"
MANIFEST_SHA = "ee4734abebe5726f827ca21e032ea082afd5f7aae7c8ebb07dbca11c5a6bf690"
HUB = Path("research/hq_reviews")
YEARS = ("2019", "2021")
_SHA = re.compile(r"[0-9a-f]{64}\Z")
_FILE = re.compile(r"CTA\.(?:Summary|Summ)\.EODSUM\.([0-9]{8})\.csv\Z")


def _input_bytes(root, relative):
    try:
        return (root / relative).read_bytes()
    except OSError as error:
        raise StudyStop(relative, "INPUT_UNAVAILABLE") from error


def verify_inputs(root):
    manifest_path = "research/hq_reviews/r87/sol_4.sha256"
    payload = _input_bytes(root, manifest_path)
    require(hashlib.sha256(payload).hexdigest() == MANIFEST_SHA, manifest_path, "MANIFEST_CHANGED")
    for line in payload.decode("utf-8").splitlines():
        expected, relative = line.split("  ", 1)
        require(hashlib.sha256(_input_bytes(root, relative)).hexdigest() == expected, relative, "INPUT_HASH_MISMATCH")


def read_csv(path):
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def write_csv(path, rows, order):
    ordered = sorted(rows, key=order)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=ordered[0].keys(), lineterminator="\n")
        writer.writeheader()
        for row in ordered:
            writer.writerow({name: number(value) if isinstance(value, Fraction) else value for name, value in row.items()})


def grouped(rows, selector):
    result = defaultdict(list)
    for row in rows:
        result[selector(row)].append(row)
    return result


def _iso(value, location):
    try:
        parsed = date.fromisoformat(value)
    except ValueError as error:
        raise StudyStop(location, "INVALID_DATE") from error
    require(parsed.isoformat() == value, location, "INVALID_DATE")
    return parsed


def _positive_cents(value, location):
    if value == "":
        return None
    price = uint(value)
    require(price is not None and price > 0, location, "INVALID_REFERENCE_CENTS")
    return price


def approved_inputs(root):
    hub = root / HUB
    table = unique(read_csv(hub / "r87/keys.csv"), key)
    links = unique(read_csv(hub / "r87/shared/links.csv"), key)
    priority = unique(read_csv(hub / "r86/acceptance/output/priority.csv"), key)
    upstream = unique(read_csv(hub / "r86/results/sol_4/output/independent_queue.csv"), key)
    require(len(table) == 307 and links.keys() == table.keys(), "keys.csv", "R87_KEY_SET_MISMATCH")
    focus = {row_key for row_key, row in table.items() if row["focus"] == "1"}
    require(len(focus) == 20 and focus == priority.keys() == upstream.keys(), "keys.csv", "R86_PRIORITY_SET_MISMATCH")
    references = {}
    for row_key, row in table.items():
        signal = _iso(row["signal"], row_key)
        asof = _iso(row["date"], row_key)
        require(row["year"] in YEARS and str(asof.year) == row["year"] and signal < asof and row["focus"] in ("0", "1"),
                row_key, "INVALID_KEY_WINDOW")
        if row_key in focus:
            frozen, earlier = priority[row_key], upstream[row_key]
            require(not row["control_cents"] and frozen["candidate_cents"] == earlier["candidate_cents"]
                    and frozen["price_status"] == earlier["recovery"] and frozen["conditional_cents"] == earlier["conditional_cents"],
                    row_key, "R86_REFERENCE_MISMATCH")
            references[row_key] = _positive_cents(frozen["candidate_cents"], row_key), "CANDIDATE", frozen["price_status"]
        else:
            references[row_key] = _positive_cents(row["control_cents"], row_key), "ORIGINAL_R80", "CONDITIONAL"
    return table, links, references


def snapshots(root, table):
    shared = root / HUB / "r87/shared"
    receipts = read_csv(shared / "receipts.csv")
    attempts = unique(receipts, lambda row: (row["date"], uint(row["attempt"])))
    frames = grouped(table.values(), lambda row: row["date"])
    require(len(frames) == 19 and {row["date"] for row in receipts} == frames.keys(), "receipts.csv", "DATE_QUEUE_MISMATCH")
    require(all(attempt in (1, 2) for _, attempt in attempts), "receipts.csv", "INVALID_ATTEMPT_NUMBER")
    for receipt in receipts:
        name = _FILE.fullmatch(receipt["filename"])
        require(name is not None and name[1] == receipt["date"].replace("-", ""), receipt["date"], "RECEIPT_FILENAME_DATE_MISMATCH")
        require(bool(receipt["status"]), receipt["date"], "RECEIPT_STATUS_MISSING")
    final = {}
    for receipt in receipts:
        day = receipt["date"]
        if day not in final or int(receipt["attempt"]) > int(final[day]["attempt"]):
            final[day] = receipt
    messages = read_csv(shared / "cta.csv")
    unique(messages, lambda row: (row["date"], uint(row["line"])))
    by_date = grouped(messages, lambda row: row["date"])
    require(set(by_date) <= frames.keys(), "cta.csv", "CTA_DATE_OUTSIDE_QUEUE")
    for row in messages:
        line = uint(row["line"])
        require(line is not None and line > 0 and bool(_SHA.fullmatch(row["row_sha256"])), (row["date"], row["line"]), "INVALID_CTA_ROW_ID")
    for day, receipt in final.items():
        retained = uint(receipt["retained"])
        require(retained == len(by_date.get(day, [])), day, "RETAINED_MESSAGE_COUNT_MISMATCH")
        if receipt["status"] == "PASS":
            require(receipt["observed_bytes"] and receipt["observed_bytes"] == receipt["expected_bytes"]
                    and bool(_SHA.fullmatch(receipt["sha256"])), day, "INVALID_FILE_RECEIPT")
        else:
            require(retained == 0, day, "MESSAGES_ON_STOPPED_FILE")
    return frames, receipts, final, messages


def _version_detail(result, row_name):
    row = getattr(result, row_name)
    return {f"{row_name}_row_sha256": row["row_sha256"] if row else "", f"{row_name}_last_usd": row["last"] if row else "",
            f"{row_name}_volume": row["volume"] if row else "", f"{row_name}_prior": "SET" if row and label(row["prior"]) else ""}


def _matched(raw_key, link, receipt, candidate, reference, ambiguous):
    status = receipt["status"]
    eligible_link = link["status"] == "SIGNAL_ONLY" and bool(label(link["symbol"])) and not ambiguous
    if status != "PASS":
        evidence = Pair("UNKNOWN", status, None, None, {})
        comparison, bucket, delta, bp = "STOP", "STOP", None, None
    elif not eligible_link:
        reason = "AMBIGUOUS_DATED_SYMBOL_LINK" if ambiguous else "NO_DATED_SIGNAL_LINK"
        evidence = Pair("UNKNOWN", reason, None, None, {})
        comparison, bucket, delta, bp = "UNKNOWN", "NO_LINK", None, None
    else:
        evidence = candidate
        comparison, delta, bp = compare(reference[0], evidence.price_usd)
        bucket = "OTHER_UNKNOWN" if comparison == "UNKNOWN" else comparison
    reason = "REFERENCE_PRICE_MISSING" if evidence.price_usd and reference[0] is None else evidence.reason
    return {**identity(raw_key), "symbol": link["symbol"], "focus": int(raw_key["focus"]), "comparison_usd": evidence.price_usd,
            "comparison": comparison, "con_line": evidence.con["line"] if evidence.con else "",
            "part_line": evidence.part["line"] if evidence.part else "", "reason": reason,
            "bucket": bucket, "schema": evidence.schema, "receipt_status": status, "link_status": link["status"],
            "reference_cents": reference[0], "reference_source": reference[1], "reference_status": reference[2],
            "s04_minus_cta_usd": delta, "s04_minus_cta_bp": bp, "absolute_bp": abs(bp) if bp is not None else None,
            "venue_evidence": evidence.venue_evidence, **_version_detail(evidence, "con"), **_version_detail(evidence, "part"),
            "dated_security_class_confirmation": "UNKNOWN", "official_close": "UNKNOWN"}


def _versions(messages, pairs, table, links, matches):
    linking = grouped((row for row in links.values() if row["status"] == "SIGNAL_ONLY" and label(row["symbol"])),
                      lambda row: (row["date"], row["symbol"]))
    uses = {(row["date"], row[field]): mark for row in matches if row["comparison_usd"]
            for field, mark in (("con_line", "CONS_IN_PAIR"), ("part_line", "PART_IN_PAIR"))}
    result = []
    for row in messages:
        scope = row["date"], row["symbol"]
        linked = linking.get(scope, [])
        if len(linked) == 1:
            where = identity(table[key(linked[0])])
        else:
            where = {"year": row["date"][:4], "signal": "", "date": row["date"], "security_id": ""}
        use = uses.get((row["date"], row["line"]))
        if len(linked) == 1:
            reason = pairs[scope].reason
        else:
            reason = "AMBIGUOUS_DATED_SYMBOL_LINK" if linked else "NO_DATED_SIGNAL_LINK"
        result.append({**where, "symbol": row["symbol"], "schema": row["schema"], "kind": row["kind"],
                       "suffix": row["suffix"], "network": row["network"], "venue": row["venue"], "primary": row["primary"],
                       "time": row["time"], "sequence": row["sequence"], "last_usd": row["last"], "volume": row["volume"],
                       "prior": "SET" if label(row["prior"]) else "", "line": row["line"], "row_sha256": row["row_sha256"],
                       **pairs[scope].versions[row["line"]], "used_in_pair": use or "UNUSED",
                       "symbol_pair_reason": reason})
    return result


def _files(frames, receipts, final, messages):
    by_date = grouped(messages, lambda row: row["date"])
    files = []
    for receipt in receipts:
        day = receipt["date"]
        rows = frames[day]
        anchor = {(row["year"], row["signal"]) for row in rows}
        require(len(anchor) == 1, day, "FILE_DATE_HAS_MULTIPLE_WINDOWS")
        year, signal = next(iter(anchor))
        is_final = receipt is final[day]
        status = "OK" if receipt["status"] == "PASS" else "STOP"
        schemas = sorted({row["schema"] for row in by_date.get(day, [])}) if is_final and status == "OK" else []
        files.append({"year": year, "signal": signal, "date": day, "attempt": int(receipt["attempt"]), "final_attempt": int(is_final),
                      "status": status, "reason": receipt["status"], "filename": receipt["filename"], "expected_bytes": receipt["expected_bytes"],
                      "observed_bytes": receipt["observed_bytes"], "file_sha256": receipt["sha256"], "retained_messages": receipt["retained"],
                      "schema": "|".join(schemas) or "UNKNOWN", "focus_keys": sum(row["focus"] == "1" for row in rows),
                      "control_keys": sum(row["focus"] == "0" for row in rows)})
    return files


def calculation(root):
    verify_inputs(root)
    table, links, refs = approved_inputs(root)
    frames, receipts, final, messages = snapshots(root, table)
    by_symbol = grouped(messages, lambda row: (row["date"], row["symbol"]))
    pairs = {scope: pair(group) for scope, group in by_symbol.items()}
    link_counts = Counter((row["date"], row["symbol"]) for row in links.values() if row["status"] == "SIGNAL_ONLY")
    matches = []
    unknown = []
    no_message = pair([])
    for row_key, row in table.items():
        link = links[row_key]
        scope = row["date"], link["symbol"]
        item = _matched(row, link, final[row["date"]], pairs.get(scope, no_message), refs[row_key], link_counts[scope] > 1)
        matches.append(item)
        if item["comparison"] != "EXACT":
            source, evidence = route(item["reason"], item["comparison"], item["bucket"])
            unknown.append({**identity(item), "symbol": item["symbol"], "focus": item["focus"], "comparison": item["comparison"],
                            "bucket": item["bucket"], "reason": item["reason"], "source_filename": final[row["date"]]["filename"],
                            "next_source": source, "evidence_needed": evidence})
    versions = _versions(messages, pairs, table, links, matches)
    files = _files(frames, receipts, final, messages)
    stats = describe(matches, versions, files)
    report = {"status": "OK", "market_admission": "NOT_GRANTED", "base_sha": BASE_SHA, "manifest_sha256": MANIFEST_SHA,
              "role": "sol_4", **stats}
    return report, matches, versions, files, unknown


def run(root, output):
    output.mkdir(parents=True, exist_ok=False)
    try:
        summary, matches, versions, files, unknown = calculation(root)
    except StudyStop as error:
        summary = {"status": "STOP", "base_sha": BASE_SHA, "role": "sol_4", "key": error.key, "reason": str(error)}
    else:
        write_csv(output / "match.csv", matches, key)
        write_csv(output / "versions.csv", versions, lambda row: (*key(row), row["symbol"], row["kind"], int(row["line"])))
        write_csv(output / "files.csv", files, lambda row: (row["year"], row["signal"], row["date"], row["attempt"]))
        write_csv(output / "unconfirmed.csv", unknown, key)
        (output / "section.md").write_text(section(summary), encoding="utf-8")
    (output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, allow_nan=False, sort_keys=True, indent=2) + "\n",
                                         encoding="utf-8")
    return summary["status"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if run(args.root, args.output) != "OK":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
