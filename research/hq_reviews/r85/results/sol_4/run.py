"""Воспроизводит статические ценовые таблицы R85 Sol 4"""

import argparse
import csv
import hashlib
import json
import sys
import tempfile
from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass, replace
from pathlib import Path


if __name__ == "__main__" and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from analysis import UNKNOWN, exit_limit, select
from report import describe_year, describe_switch, section


BASE_SHA = "8877743493ab263c1388b2952ccb81dbcd6333aa"
MANIFEST_SHA = "dd9f848da2b595afcce818aee7d4434bd2b8d3a780371d1a3459233457819a09"
HUB = Path("research/hq_reviews")
YEARS = ("2019", "2021")
SWITCH_DATE = "2021-08-31"


@dataclass(frozen=True)
class PriceYear:
    year: str
    calendar: list[dict[str, str]]
    schedule: list[dict[str, str]]
    marks: list[dict[str, str]]
    closes: list[dict[str, str]]


@dataclass
class Tables:
    coverage: list[dict]
    exits: list[dict]
    followups: list[dict]


def require(match, message):
    if not match:
        raise ValueError(message)


def verify_inputs(root):
    contents = (root / HUB / "r85/sol_4.sha256").read_bytes()
    require(hashlib.sha256(contents).hexdigest() == MANIFEST_SHA, "Изменилась закрепленная опись Sol 4")
    for line in contents.decode("utf-8").splitlines():
        expected, relative = line.split("  ", 1)
        require(hashlib.sha256((root / relative).read_bytes()).hexdigest() == expected, f"Изменился вход {relative}")


def read_csv(path):
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def write_csv(path, rows, fields=None):
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=rows[0].keys() if fields is None else fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def load_year(root, year):
    shared = root / HUB / "r82/shared"
    calendar, schedule, marks = ([row for row in read_csv(shared / f"{name}.csv") if row["year"] == year]
                                 for name in ("calendar", "schedule", "marks"))
    closes = read_csv(root / HUB / "r80/panel" / f"closes_{year}.csv")
    require(all(row["year"] == year for row in closes), f"Чужой год в закрытиях {year}")
    return PriceYear(year, calendar, schedule, marks, closes)


def _index(rows, field):
    groups = defaultdict(list)
    for row in rows:
        groups[row[field]].append(row)
    return groups


def queries(source, through=None, *, mark_on_cutoff=True):
    """Окно закрытия привязано к строго более раннему сигналу"""
    windows = {row["signal"]: row for row in source.schedule}
    trading = [row["date"] for row in source.calendar if row["trading"] == "1"]
    signals = [row["date"] for row in source.calendar if row["signal"] == "1"]
    require(len(trading) == 253 and trading == sorted(set(trading)) and trading[0] == source.calendar[0]["date"],
            f"Не совпала сетка торговых дат {source.year}")
    require(list(windows) == signals and len(signals) == len(source.schedule) == 12, f"Не совпала сетка сигналов {source.year}")
    cutoff = through or trading[-1]
    require(cutoff in trading, f"Нет торговой даты отсечения {cutoff}")
    marks = _index(source.marks, "signal")
    closes = _index(source.closes, "date")
    expected_signals = {day for day in signals if day < cutoff or (mark_on_cutoff and day == cutoff)}
    expected_closes = {day for day in trading[1:] if day <= cutoff}
    require(set(marks) == expected_signals and set(closes) == expected_closes, f"Пропущенная или лишняя дата {source.year} {cutoff}")
    rank = {}
    previously_seen = set()
    previous_active = []
    for number, signal in enumerate(signals, 1):
        first = trading[bisect_left(trading, signal) + 1]
        end = signals[number] if number < len(signals) else trading[-1]
        schedule = windows[signal]
        require((schedule["slot"], schedule["next_session"], schedule["end"]) == (str(number), first, end),
                f"Границы окна {signal} расходятся с календарем")
        if signal not in marks:
            continue
        active = [row["security_id"] for row in sorted(marks[signal], key=lambda row: int(row["ordinal"] or 0))
                  if row["ordinal"]]
        rank[signal] = {"active": active, "previous_active": previous_active, "previously_seen": sorted(previously_seen)}
        previous_active = active
        previously_seen.update(active)

    for day in trading:
        if day in closes:
            signal = signals[bisect_left(signals, day) - 1]
            yield {"year": source.year, "signal": signal, "date": day, "phase": "close", "schedule": windows[signal],
                   **rank[signal], "rows": closes[day]}
        if day in marks:
            yield {"year": source.year, "signal": day, "date": day, "phase": "mark", "schedule": windows[day],
                   **rank[day], "rows": marks[day]}


def apply(dated_queries):
    """Пара выхода связывает лишь отметку сигнала и первое закрытие его окна"""
    tables = Tables([], [], [])
    mark_by_window = {}
    exit_by_window = {}
    for query in dated_queries:
        reply = select(query)
        require(reply["status"] == "OK", f"Срез {query['phase']} {query['date']} отклонен {reply.get('issues')}")
        coverage = reply["coverage"]
        tables.coverage.extend(coverage)
        for row in coverage:
            if row["group"] != "EXIT":
                continue
            code = row["security_id"]
            key = row["signal"], code
            current = reply["cents"].get(code)
            if row["phase"] == "MARK":
                mark_by_window[key] = (current, row["reason"])
            elif row["first"]:
                mark, mark_reason = mark_by_window[key]
                result = {"year": row["year"], "signal": row["signal"], "date": row["date"], "security_id": code,
                          **exit_limit(mark, current), "mark_reason": mark_reason, "close_reason": row["reason"],
                          "actual_exit": UNKNOWN}
                tables.exits.append(result)
                exit_by_window[key] = result
            else:
                first = exit_by_window[key]
                tables.followups.append({"year": row["year"], "signal": row["signal"], "date": row["date"], "phase": "CLOSE",
                                         "security_id": code, "exit_test_date": first["date"], "first_close_price_test": first["price_test"],
                                         "window_end": query["schedule"]["end"], "missing": row["missing"], "reason": row["reason"],
                                         "price_needed_when": row["need_condition"], "can_exclude_when": "ZERO_ON_ALL_REACHABLE_BRANCHES"})
    return tables


def cut_inputs(source, cutoff, scratch, *, mark_on_cutoff=True):
    marks = [row for row in source.marks if row["signal"] < cutoff or (mark_on_cutoff and row["signal"] == cutoff)]
    closes = [row for row in source.closes if row["date"] <= cutoff]
    write_csv(scratch / "marks.csv", marks, source.marks[0].keys())
    write_csv(scratch / "closes.csv", closes, source.closes[0].keys())
    return replace(source, marks=read_csv(scratch / "marks.csv"), closes=read_csv(scratch / "closes.csv"))


def check_record(year, date, case, status, key, reason, matched):
    return {"year": year, "date": date, "case": case, "status": status, "key": key, "reason": reason,
            "matched_coverage_rows": matched}


def checks(source, dated_queries, full, scratch):
    dates = sorted({row[key] for row in source.schedule for key in ("signal", "next_session", "end")})
    cuts = [(cutoff, True) for cutoff in dates]
    if source.year == "2021":
        cuts.append((SWITCH_DATE, False))
    result = []
    for cutoff, with_mark in cuts:
        short = cut_inputs(source, cutoff, scratch, mark_on_cutoff=with_mark)
        prefix = apply(queries(short, cutoff, mark_on_cutoff=with_mark))
        expected = Tables(
            [row for row in full.coverage if row["date"] < cutoff or (row["date"] == cutoff and (with_mark or row["phase"] == "CLOSE"))],
            [row for row in full.exits if row["date"] <= cutoff], [row for row in full.followups if row["date"] <= cutoff],
        )
        require(prefix == expected, f"Результат изменился после отсечения {cutoff}")
        name = "cut_through_mark" if with_mark else "cut_before_corrected_mark"
        result.append(check_record(source.year, cutoff, name, "OK", cutoff, "IDENTICAL_PREFIX", len(prefix.coverage)))

    example = next(query for query in dated_queries if query["phase"] == "close")
    reordered = example | {"rows": list(reversed(example["rows"]))}
    require(select(example) == select(reordered), f"Перестановка строк изменила классификацию {source.year}")
    result.append(check_record(source.year, example["date"], "reorder_rows", "OK", "rows", "SAME_KEYS_AND_RANKS", len(example["rows"])))
    swapped = example | {"active": list(reversed(example["active"]))}
    result.append(rejected(swapped, "swap_active_ranks", "ORDINAL_MISMATCH"))
    historical = next(query for query in dated_queries if set(query["previously_seen"]) - set(query["active"]) - set(query["previous_active"]))
    omitted = min(set(historical["previously_seen"]) - set(historical["active"]) - set(historical["previous_active"]))
    missing = historical | {"rows": [row for row in historical["rows"] if row["security_id"] != omitted]}
    result.append(rejected(missing, "omit_cumulative_key", "MISSING_CUMULATIVE_KEY"))
    return result


def rejected(query, name, reason):
    result = select(query)
    require(result["status"] == "STOP" and result["issues"][0]["reason"] == reason, f"Подмена прошла {name} {query['date']}")
    return check_record(query["year"], query["date"], name, "STOP", result["issues"][0]["key"], reason, 0)


def run(root, output):
    verify_inputs(root)
    output.mkdir(parents=True, exist_ok=False)
    all_tables = Tables([], [], [])
    diagnostics = []
    starts = {}
    with tempfile.TemporaryDirectory() as work:
        for year in YEARS:
            source = load_year(root, year)
            dated = list(queries(source))
            full = apply(dated)
            diagnostics.extend(checks(source, dated, full, Path(work)))
            starts[year] = describe_year(full.coverage, full.exits, full.followups)
            all_tables.coverage.extend(full.coverage)
            all_tables.exits.extend(full.exits)
            all_tables.followups.extend(full.followups)
    gaps = [row for row in all_tables.coverage if row["missing"]]
    require(len(gaps) == 424, "Не воспроизведено 424 исходных ценовых пробела")
    write_csv(output / "coverage.csv", all_tables.coverage)
    write_csv(output / "gaps.csv", gaps)
    write_csv(output / "exits.csv", all_tables.exits)
    write_csv(output / "exit_followups.csv", all_tables.followups)
    write_csv(output / "checks.csv", sorted(diagnostics, key=lambda row: (row["year"], row["date"], row["case"], row["key"])))
    seam = describe_switch(all_tables.coverage, SWITCH_DATE)
    report = {"role": "sol_4", "base_sha": BASE_SHA, "manifest_sha256": MANIFEST_SHA, "market_admission": "NOT_GRANTED",
              "starts": starts, "switch_example": seam, "coverage_rows": len(all_tables.coverage), "gap_rows": len(gaps),
              "exit_pairs": len(all_tables.exits), "followup_rows": len(all_tables.followups),
              "physical_cuts": sum(row["case"].startswith("cut_") for row in diagnostics),
              "structural_stop_probes": sum(row["status"] == "STOP" for row in diagnostics)}
    (output / "summary.json").write_text(json.dumps(report, ensure_ascii=False, allow_nan=False, sort_keys=True, indent=2) + "\n",
                                         encoding="utf-8")
    (output / "section.md").write_text(section(report), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    run(args.root, args.output)


if __name__ == "__main__":
    main()
