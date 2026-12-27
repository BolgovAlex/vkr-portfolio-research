"""Подготовить потребности в цене из возможных остатков R80"""

import argparse
import csv
import hashlib
import io
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any


ROLE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROLE))

from chapter import section
from reachability import walk
from tape import CLOSE_FIELDS, EVENT_FIELDS, MARK_FIELDS, YEARS, TapeIssue, by_year, csv_rows, prepare_year, require


BASE = "dd6d911ecf85171c9ecf8a95aac421a0e8282c8b"
HQ = Path("research/hq_reviews")
R80 = HQ / "r80"
CALENDAR = R80 / "panel/calendar.csv"
SIGNALS = HQ / "r79/decision_dates.csv"
ACTIVE = HQ / "r79/shared/active.csv"
MARKS, EVENTS, PANEL_MANIFEST = (R80 / "panel" / name for name in ("marks.csv", "events.csv", "files.sha256"))
CLOSES = {year: R80 / f"panel/closes_{year}.csv" for year in YEARS}
INPUTS = (CALENDAR, SIGNALS, ACTIVE, MARKS, EVENTS, *CLOSES.values(), PANEL_MANIFEST,
          R80 / "HQ_REVIEW_R80.md", R80 / "CONTRACT.md", R80 / "TRANSFER_PROTOCOL.md", R80 / "TRANSFER_ADMISSION.md")
PHASE_ORDER = {"EVENT": 0, "CLOSE": 1, "MARK": 2}


def load_bytes(root):
    try:
        manifest = (ROLE / "inputs.sha256").read_text(encoding="utf-8")
    except OSError as error:
        raise TapeIssue("STOP", "inputs.sha256", "Недоступна опись роли", "custody") from error
    entries = [line.split(maxsplit=1) for line in manifest.splitlines()]
    expected = {Path(key): sha for sha, key in entries}
    require(expected.keys() == set(INPUTS) and len(entries) == len(INPUTS),
            "inputs.sha256", "Опись расходится с выдачей tape", "custody")
    data, hashes, issues = {}, {}, []
    for path in INPUTS:
        key = path.as_posix()
        try:
            raw = (root / path).read_bytes()
        except OSError:
            issues.append(dict(status="UNKNOWN", key=key, reason="Недоступен закрепленный вход", scope="input"))
            continue
        sha = hashlib.sha256(raw).hexdigest()
        if sha != expected[path]:
            issues.append(dict(status="STOP", key=key, reason="Расходится хеш закрепленного входа", scope="input", observed=sha))
            continue
        data[path], hashes[key] = raw, sha
    return data, hashes, issues


def verify_panel(data, hashes):
    panel_hashes = {path: sha for sha, path in (line.split(maxsplit=1)
                    for line in data[PANEL_MANIFEST].decode("utf-8").splitlines())}
    expected = (CALENDAR, MARKS, EVENTS, *CLOSES.values())
    require(set(panel_hashes) == {path.as_posix() for path in expected},
            "panel/files.sha256", "Отдельная опись панели расходится с выдачей", "custody")
    for path in expected:
        key = path.as_posix()
        if key in hashes:
            require(panel_hashes[key] == hashes[key], key, "Расходятся описи панели и группы", "custody")


def load_starts(data):
    def common(path, columns):
        return by_year(csv_rows(data[path], columns, path.as_posix()), path.as_posix())

    calendar = common(CALENDAR, ("year", "date", "trading", "settlement", "signal"))
    signals = common(SIGNALS, ("year", "signal"))
    active = common(ACTIVE, ("year", "signal", "ordinal", "security_id", "replaced"))
    marks = common(MARKS, MARK_FIELDS)
    events = common(EVENTS, EVENT_FIELDS)
    starts, issues = {}, []
    for year, path in CLOSES.items():
        if path not in data:
            continue
        try:
            daily = csv_rows(data[path], CLOSE_FIELDS, path.as_posix())
            require(all(row["year"] == year for row in daily), path.as_posix(), "Дневные строки другого старта", year)
            starts[year] = prepare_year(year, calendar[year], signals[year], active[year], marks[year], daily, events[year])
        except TapeIssue as error:
            issues.append(error.details)
        except (ValueError, KeyError) as error:
            issues.append(dict(status="STOP", key=path.as_posix(), reason=str(error), scope=year))
    return starts, issues


def earliest(rows):
    return min(rows, key=lambda row: (row["date"], PHASE_ORDER[row["phase"]], row["security_id"]), default=None)


def through(start, obstacle):
    if obstacle is None:
        return dict(last_close=start.trading[-1], transitions=len(start.trading) - 1)
    index = start.trading.index(obstacle["date"])
    if obstacle["phase"] != "MARK":
        index -= 1
    return dict(last_close=start.trading[index], transitions=index)


def coverage(rows):
    missing = [row for row in rows if row["status"] == "UNKNOWN"]
    needed = sum(row["needed"] for row in rows)
    missing_needed = sum(row["needed"] for row in missing)
    return dict(ever_active=len(rows), required=needed, optional=len(rows) - needed,
                missing_all=len(missing), missing_required=missing_needed, missing_optional=len(missing) - missing_needed)


def summarize(start, marks, closes, gaps, events) -> dict[str, Any]:
    needed = [row for row in gaps if row["needed"]]
    tainted = [row for row in events if row["needed"]]
    refusals = [row for row in closes if row["operation"] == "EXIT_REQUIRED" and row["price_test"] == "REFUSED"]
    first_data = earliest([*needed, *tainted])
    first_obstacle = earliest([*needed, *tainted, *refusals])
    first_active_mark = earliest(row for row in needed if row["phase"] == "MARK" and row["active"])
    first_buy_rejected_empty = earliest(row for row in closes if row["operation"] == "BUY_TEST"
                                        and row["price_test"] == "REFUSED" and not row["possible_before"])
    operations = Counter(f"{row['operation']}/{row['price_test']}" for row in closes if row["operation"] != "NONE")
    return dict(
        year=start.year, start=start.trading[0], end=start.trading[-1], transitions=len(start.trading) - 1,
        signals=len(start.windows), mark_coverage=coverage(marks), close_coverage=coverage(closes),
        entries=sum(row["composition"] == "ENTRY" for row in marks),
        departures=sum(row["composition"] == "EXITED" for row in marks),
        reentries=sum(row["composition"] == "RETURN" for row in marks),
        possible_operations=dict(operations), proved_exits=sum(row["proved_exit"] for row in closes),
        allowed_exit_with_retained_stop=sum(row["operation"] == "EXIT_REQUIRED" and row["price_test"] == "ALLOWED"
                                           and row["blocked_after"] for row in closes),
        event_stops_on_possible_holding=len(tainted), event_stops_without_holding=len(events) - len(tainted),
        required_gaps_witnesses=dict(Counter(row["explanation"]["status"] for row in needed)),
        first_required_mark=earliest(row for row in needed if row["phase"] == "MARK"),
        first_required_close=earliest(row for row in needed if row["phase"] == "CLOSE"),
        first_required_price=earliest(needed), first_dependent_event=earliest(tainted),
        first_data_dependency=first_data, all_paths_data_prefix=through(start, first_data),
        first_required_exit_refusal=earliest(refusals), first_refused_buy_without_holding=first_buy_rejected_empty,
        first_possible_obstacle=first_obstacle, before_possible_obstacle=through(start, first_obstacle),
        first_unavoidable_active_mark=first_active_mark, possible_flat_prefix=through(start, first_active_mark),
        first_ever_active_price_gap=earliest(gaps), terminal_possible_positions=sum(
            row["date"] == start.trading[-1] and row["possible_after"] for row in closes),
        year_readiness="STOP" if tainted or refusals else "UNKNOWN" if needed else "CONDITIONAL",
    )


def json_cell(item):
    return json.dumps(item, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def csv_body(rows, fields=None):
    if not rows:
        return ""
    file = io.StringIO(newline="")
    writer = csv.DictWriter(file, fieldnames=fields or list(rows[0]), lineterminator="\n", extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return file.getvalue()


def build(root: Path) -> dict[str, Any]:
    try:
        data, hashes, issues = load_bytes(root)
        if any(item["status"] == "STOP" or Path(item["key"]) not in CLOSES.values() for item in issues):
            severity = "STOP" if any(item["status"] == "STOP" for item in issues) else "UNKNOWN"
            return {"summary.json": dict(base=BASE, analysis_status=severity, issues=issues, inputs_sha256=hashes)}
        verify_panel(data, hashes)
        starts, broken = load_starts(data)
    except TapeIssue as error:
        return {"summary.json": dict(base=BASE, analysis_status=error.details["status"], issues=[error.details])}
    except (ValueError, KeyError, TypeError) as error:
        return {"summary.json": dict(base=BASE, analysis_status="STOP", reason=str(error))}

    years, marks_all, gaps_all, events_all, outputs = [], [], [], [], {}
    for year, start in starts.items():
        marks, closes, gaps, events = walk(start)
        years.append(summarize(start, marks, closes, gaps, events))
        marks_all.extend(marks)
        gaps_all.extend(gaps)
        events_all.extend(events)
        outputs[f"daily_{year}.csv"] = csv_body(closes, [key for key in closes[0] if key != "cents"])
    issues.extend(broken)
    analysis_status = "STOP" if any(row["status"] == "STOP" for row in issues) else "UNKNOWN" if issues else "OK"
    readiness = "STOP" if analysis_status == "STOP" or any(row["year_readiness"] == "STOP" for row in years) else (
        "UNKNOWN" if analysis_status == "UNKNOWN" or any(row["year_readiness"] == "UNKNOWN" for row in years) else "CONDITIONAL"
    )
    summary = dict(base=BASE, analysis_status=analysis_status, extended_model_readiness=readiness,
                   actual_account="UNKNOWN", new_trade_calls=0, new_optimizer_calls=0,
                   units=dict(price="integer US cents", counts="distinct dated keys or trading sessions"),
                   years=years, issues=issues, inputs_sha256=hashes)
    outputs["summary.json"] = summary
    outputs["signals.csv"] = csv_body(marks_all, [key for key in marks_all[0] if key != "cents"] if marks_all else None)
    for needed, name in ((True, "required_missing.csv"), (False, "optional_missing.csv")):
        fields = ("year", "phase", "signal", "date", "security_id", "status", "reason",
                  "last_proved_exit", "explanation")
        subset = [{**row, "explanation": json_cell(row["explanation"])} for row in gaps_all if row["needed"] == needed]
        outputs[name] = csv_body(subset, fields)
    outputs["event_stops.csv"] = csv_body([{**row, "explanation": json_cell(row["explanation"])} for row in events_all])
    if analysis_status == "OK":
        outputs["section.md"] = section(summary)
    return outputs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    files = build(args.root)
    args.output.mkdir(parents=True, exist_ok=False)
    for name, value in files.items():
        if name.endswith(".json"):
            value = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        (args.output / name).write_text(value, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
