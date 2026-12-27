"""Описи вызовов, границы расчета и проверки датированного доступа."""

from bisect import bisect_right
from collections import Counter
import csv
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from adapter import Tape, state
from source import SOURCE, YEARS, check


def digest(value):
    canonical = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256(canonical.encode("utf-8")).hexdigest()


def request_row(result):
    active = [entry for entry in result["entries"] if entry["ordinal"] is not None]
    calendar = result["calendar"]
    settle = result.get("sale_t_plus_2", {})
    return {
        "year": result["year"], "phase": result["phase"], "signal": result["signal"], "date": result["date"],
        "window_index": result["window_index"],
        "status_all": result["status"], "status_active": state(active),
        **result["coverage"],
        "active_unknown_prices": sum(entry["price"]["status"] == "UNKNOWN" for entry in active),
        "event_rows": sum(entry.get("event_index", {}).get("event_rows", 0) for entry in result["entries"]),
        "event_stop_keys": sum(entry.get("event_index", {}).get("status") == "STOP" for entry in result["entries"]),
        "previous_trading": calendar["previous_trading"],
        "next_trading": calendar["next_trading"],
        "trading_flag": calendar["trading"],
        "settlement_flag": calendar["settlement"],
        "signal_flag": calendar["signal"],
        "settlement_days_found": "|".join(settle.get("settlement_days_found", [])),
        "settlement_status": settle.get("settlement_status"),
        "settlement_date": settle.get("settlement_date"),
        "available_open_status": settle.get("available_open_status"),
        "available_open": settle.get("available_open"),
        "response_sha256": digest(result),
    }


def faults(result):
    base = {field: result[field] for field in ("year", "phase", "signal", "date")}
    for entry in result["entries"]:
        point = base | {
            "security_id": entry["security_id"],
            "scope_of_key": "active" if entry["ordinal"] is not None else "historical",
        }
        for kind in ("price", "event_index"):
            item = entry.get(kind)
            if item is not None and item["status"] in ("UNKNOWN", "STOP"):
                yield point | {"dependency": kind, "status": item["status"], "reason": item["reason"]}


def physical_prefix(raw, year, cutoff):
    """Независимо загрузить физические копии без других стартов и рыночного хвоста."""
    filtered, removed = {}, {}
    with TemporaryDirectory(prefix="r80-tape-prefix.") as temp:
        for field in ("active", "marks", "closes", "events"):
            rows = getattr(raw, field)
            path = Path(temp) / (field + ".csv")
            coordinate = "date" if field in ("closes", "events") else "signal"
            with path.open("w", encoding="utf-8", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=tuple(rows[0]), lineterminator="\n")
                writer.writeheader()
                for row in rows:
                    if row["year"] == year and row[coordinate] <= cutoff:
                        writer.writerow(row)
            with path.open(encoding="utf-8", newline="") as stream:
                filtered[field] = tuple(csv.DictReader(stream))
            removed[f"{field}_rows_removed"] = len(rows) - len(filtered[field])
            removed[f"{field}_future_rows_removed_in_start"] = sum(
                row["year"] == year and row[coordinate] > cutoff for row in rows
            )
    return replace(raw, **filtered), removed


def isolation(raw, tape, views):
    receipts, rejections = [], []
    for year in YEARS:
        year_views = views[year]
        signal = tape.schedule.signals[year][5]
        sig = next(result for result in year_views if result["phase"] == "signal" and result["signal"] == signal)
        day = next(
            result for result in year_views if result["phase"] == "daily" and
            any(entry["event_index"]["status"] == "CONDITIONAL" for entry in result["entries"])
        )
        for baseline in (sig, day):
            cut = baseline["date"]
            prefix, removed = physical_prefix(raw, year, cut)
            isolated = Tape(prefix)
            if baseline["phase"] == "signal":
                replay = isolated.signal_slice(year, baseline["signal"])
            else:
                replay = isolated.daily_slice(year, baseline["signal"], cut)
            check(
                baseline == replay and all(removed[f"{k}_future_rows_removed_in_start"] > 0
                                           for k in ("active", "marks", "closes", "events")),
                (year, baseline["phase"], cut), "physical prefix changed the dated response", "isolation",
            )
            receipts.append({
                "year": year, "phase": baseline["phase"], "signal": baseline["signal"], "cutoff": cut,
                "original_sha256": digest(baseline), "prefix_sha256": digest(replay),
                "verification": "PASS", **removed,
            })

        sample = next(x for x in sig["entries"] if x["ordinal"] is not None and x["price"]["status"] == "CONDITIONAL")
        security = sample["security_id"]
        key = (year, signal, security)
        prefix, _ = physical_prefix(raw, year, signal)
        mark = next(row for row in prefix.marks if (row["year"], row["signal"], row["security_id"]) == key)
        rest = tuple(row for row in prefix.marks if (row["year"], row["signal"], row["security_id"]) != key)
        missing = Tape(replace(prefix, marks=rest)).signal_slice(year, signal, [security])
        corrupt = Tape(replace(prefix, marks=rest + (mark | {"ordinal": "99"},))).signal_slice(year, signal, [security])
        for case, response, wanted, reason in (
            ("missing_current_mark", missing, "UNKNOWN", "MISSING_PRICE_ROW"),
            ("corrupt_current_ordinal", corrupt, "STOP", "ordinal differs from dated composition"),
        ):
            actual = response["entries"][0]["price"]
            check(response["status"] == wanted and actual["reason"] == reason and actual["cents"] is None,
                  key, "required current mark did not fail as expected", "isolation")
            rejections.append({
                "case": case, "year": year, "signal": signal, "date": signal, "security_id": security,
                "response_status": response["status"], "reason": actual["reason"],
                "price_emitted_for_tested_key": False, "verification": "PASS",
            })

        sample = next(entry for entry in day["entries"] if entry["event_index"]["status"] == "CONDITIONAL")
        event_key = (year, day["signal"], day["date"], sample["security_id"])
        prefix, _ = physical_prefix(raw, year, day["date"])
        remaining = tuple(
            row for row in prefix.events
            if tuple(row[field] for field in ("year", "signal", "date", "security_id")) != event_key
        )
        missing_event = Tape(replace(prefix, events=remaining)).daily_slice(
            year, day["signal"], day["date"], [sample["security_id"]],
        )
        marker = missing_event["entries"][0]["event_index"]
        check(missing_event["status"] == "STOP" and marker["reason"] == "event count differs from close row"
              and marker["items"] == [], event_key, "missing current event did not stop", "isolation")
        rejections.append({
            "case": "missing_current_event", "year": year, "signal": day["signal"], "date": day["date"],
            "security_id": sample["security_id"], "response_status": missing_event["status"],
            "reason": marker["reason"], "price_emitted_for_tested_key":
                missing_event["entries"][0]["price"]["cents"] is not None,
            "verification": "PASS",
        })

    old_signal = tape.schedule.signals["2019"][0]
    next_signal = tape.schedule.signals["2019"][1]
    stale_date = tape.schedule.context("2019", next_signal)["next_trading"]
    for case, year, signal, date, actual in (
        ("wrong_year", "2019", "2019-12-31", "2019-12-31", tape.signal_slice("2019", "2019-12-31")),
        ("stale_window", "2019", old_signal, stale_date, tape.daily_slice("2019", old_signal, stale_date)),
    ):
        check(actual["status"] == "STOP" and "entries" not in actual,
              (year, signal, date), "invalid key leaked a response", "isolation")
        rejections.append({
            "case": case, "year": year, "signal": signal, "date": date, "security_id": None,
            "response_status": actual["status"], "reason": actual["issue"]["reason"],
            "price_emitted_for_tested_key": False, "verification": "PASS",
        })
    return receipts, rejections


def group_count(rows, column):
    counts = Counter(row[column] for row in rows)
    return {status: counts[status] for status in ("OK", "UNKNOWN", "STOP")}


def analyze(raw, tape):
    views = {year: [] for year in YEARS}
    for year in YEARS:
        views[year].extend(tape.signal_slice(year, s) for s in tape.schedule.signals[year])
    for year, signal, day in tape.schedule.daily_keys:
        views[year].append(tape.daily_slice(year, signal, day))
    for year in YEARS:
        check(len(views[year]) == 264, year, "wrong request grid size", "audit")
        for result in views[year]:
            check("entries" in result, (year, result["signal"], result["date"]),
                  result.get("issue", {}).get("reason", "whole request unavailable"), "audit")

    receipts, rejections = isolation(raw, tape, views)
    descriptions = {year: [request_row(result) for result in views[year]] for year in YEARS}
    problems = [problem for values in views.values() for result in values for problem in faults(result)]
    calendar_diffs = [
        {"year": year, "date": day, **flags}
        for year in YEARS for day, flags in sorted(tape.schedule.days[year].items())
        if flags["trading"] != flags["settlement"]
    ]
    shifted, outside = [], []
    for year in YEARS:
        trading = tape.schedule.trading[year]
        for row in descriptions[year]:
            if row["phase"] == "signal":
                continue
            if row["available_open_status"] == "OUTSIDE":
                outside.append(row)
            i = bisect_right(trading, row["date"])
            naive = trading[i + 1] if i + 1 < len(trading) else None
            if naive != row["settlement_date"]:
                shifted.append({
                    "year": year, "date": row["date"], "signal": row["signal"],
                    "second_trading_date": naive, "settlement_date": row["settlement_date"],
                    "available_open": row["available_open"],
                })

    def scope(year, name):
        selected = [row for row in descriptions[year] if row["phase"] == name]
        return {
            "requests": len(selected),
            "all_scope": group_count(selected, "status_all"),
            "active_scope": group_count(selected, "status_active"),
            **{field: sum(row[field] for row in selected) for field in (
                "requested", "active_requested", "historical_requested", "conditional_prices",
                "unknown_prices", "active_unknown_prices", "event_rows", "event_stop_keys",
            )},
        }

    all_rows = [row for rows in descriptions.values() for row in rows]
    example = next(row for row in all_rows if row["phase"] == "signal" and
                   row["status_all"] == "UNKNOWN" and row["status_active"] == "OK")
    window_day = tape.schedule.signals["2019"][1]
    following = tape.schedule.context("2019", window_day)["next_trading"]
    summary = {
        "status": "OK", "source_commit": SOURCE, "scope": "US_DEVELOPMENT_TAPE",
        "signal_requests": sum(row["phase"] == "signal" for row in all_rows),
        "daily_requests": sum(row["phase"] == "daily" for row in all_rows),
        "signal_status_all": group_count([row for row in all_rows if row["phase"] == "signal"], "status_all"),
        "daily_status_all": group_count([row for row in all_rows if row["phase"] == "daily"], "status_all"),
        "daily_status_active": group_count([row for row in all_rows if row["phase"] == "daily"], "status_active"),
        "request_stats": {year: {name: scope(year, name) for name in ("signal", "daily")} for year in YEARS},
        "calendar_mode_differences": len(calendar_diffs),
        "settlement_different_from_second_trading": len(shifted),
        "settlement_outside": sum(row["settlement_status"] == "OUTSIDE" for row in outside),
        "availability_outside_with_known_settlement": sum(row["settlement_status"] == "OK" for row in outside),
        "physical_prefix_matches": len(receipts),
        "current_or_invalid_key_checks": len(rejections),
        "calendar_last_date": {year: tape.schedule.trading[year][-1] for year in YEARS},
        "next_window_example": {
            "year": "2019", "closing_day": window_day, "daily_owner": tape.schedule.owner("2019", window_day),
            "new_signal": window_day, "following_trade": following,
            "following_owner": tape.schedule.owner("2019", following),
        },
        "historical_scope_gap_example": {
            "request": example,
            "affected": next(p for p in problems if p["phase"] == "signal" and
                             p["date"] == example["date"] and p["year"] == example["year"]),
        },
        "calendar_divergence_example": next(row for row in shifted if row["settlement_date"] is not None),
        "settlement_boundary_examples": [
            next(row for row in outside if row["year"] == year and row["settlement_status"] == "OK")
            for year in YEARS
        ],
        "market_execution_availability": "UNKNOWN",
    }
    tables = {f"requests_{year}.csv": descriptions[year] for year in YEARS}
    tables.update({
        "price_gaps.csv": [row for row in problems if row["dependency"] == "price"],
        "event_stops.csv": [row for row in problems if row["dependency"] == "event_index"],
        "calendar_differences.csv": calendar_diffs,
        "shifted_settlement.csv": shifted,
        "outside_tplus2.csv": outside,
        "physical_prefix.csv": receipts,
        "required_key_checks.csv": rejections,
    })
    return summary, tables
