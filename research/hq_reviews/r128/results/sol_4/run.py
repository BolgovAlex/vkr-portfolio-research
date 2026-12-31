"""Два варианта диагностики S02 и сопоставление с приемкой R127"""

import csv
import json
import sys
from collections import Counter, defaultdict, deque
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[2])]

from api import proxy
from r126.results.sol_2.api import window
from r128 import feed
from report import write_report

INCLUDE = ("history", "funds", "panel")
FIRST_START = "1991-11-29"
GUARDED = "QUARANTINE"
SENSITIVITY = "SENSITIVITY"
VARIANTS = {GUARDED: True, SENSITIVITY: False}
BASE = ("members", "missing", "exits", "exit_known")
MEASURES = (
    "known", "gain", "overlap", "exact_duplicate", "different_only", "any_difference",
    "difference_ge_1_bp", "opposite_sign", "zero_disagreement",
)
BY_SOURCE = (
    "common", "equal", "unequal", "difference_ge_1_bp", "opposite_sign",
    "same_nonzero_sign", "one_zero", "both_zero",
)


@dataclass
class Month:
    start: str
    end: str
    baseline: Counter = field(default_factory=Counter)
    archive: dict = field(default_factory=lambda: defaultdict(Counter))
    by_time: dict = field(default_factory=lambda: defaultdict(Counter))
    gaps: dict = field(default_factory=lambda: defaultdict(Counter))
    differences: dict = field(default_factory=lambda: defaultdict(Counter))
    origins: dict = field(default_factory=lambda: defaultdict(Counter))
    refusals: dict = field(default_factory=lambda: defaultdict(Counter))
    flags: Counter = field(default_factory=Counter)


def _signed(value):
    return int(value > 0) - int(value < 0)


def _metrics(value, prior):
    if not prior:
        return Counter(known=1, gain=1)
    sign = _signed(value)
    duplicate = value in prior
    return Counter(
        known=1,
        overlap=1,
        exact_duplicate=int(duplicate),
        different_only=int(not duplicate),
        any_difference=int(any(other != value for other in prior)),
        difference_ge_1_bp=int(any(abs(other - value) >= 0.0001 for other in prior)),
        opposite_sign=int(any(sign * _signed(other) == -1 for other in prior)),
        zero_disagreement=int(any((value == 0) != (other == 0) for other in prior)),
    )


def _difference(value, prior):
    left, right = _signed(value), _signed(prior)
    return Counter(
        common=1,
        equal=int(value == prior),
        unequal=int(value != prior),
        difference_ge_1_bp=int(abs(value - prior) >= 0.0001),
        opposite_sign=int(left * right == -1),
        same_nonzero_sign=int(left * right == 1),
        one_zero=int((left == 0) != (right == 0)),
        both_zero=int(left == right == 0),
    )


def _record(month, mode, result, old, leaving):
    scopes = ("HISTORY", "EXITS") if leaving else ("HISTORY",)
    value = result["value"]
    if value is None:
        month.refusals[mode][result["reason"]] += 1
        if not old:
            for scope in scopes:
                month.gaps[mode, scope][result["reason"]] += 1
        return

    measures = _metrics(value, old.values())
    for scope in scopes:
        month.archive[mode, scope].update(measures)
    month.origins[mode, result["reason"]].update(
        known=1, gain=measures["gain"], overlap=measures["overlap"]
    )
    clock = month.by_time[mode, result["available_at_utc"]]
    clock.update(measures)
    if leaving:
        clock.update(exit_known=1, exit_gain=measures["gain"])

    for name, prior in old.items():
        month.differences[mode, name].update(_difference(value, prior))


def summarize_month(previous, current):
    start, end = previous["day"], current["day"]
    estimates = {mode: proxy(previous, current, quarantine=q) for mode, q in VARIANTS.items()}
    keys = [row["ticker"] for row in current["history"]]
    if len(set(keys)) != len(keys) or set(keys) != set(estimates[GUARDED]):
        raise ValueError(f"{start}: состав history отличается от исходных ключей")
    by_end = {row["ticker"] for row in current["base"]}
    month = Month(start, end)
    for row in current["panel"]:
        for flag in row["quarantine"]:
            month.flags[f"panel_{flag}"] += 1
        if row["quarantine"]:
            month.flags["panel_any"] += 1

    for row in current["history"]:
        ticker = row["ticker"]
        if (row["start"], row["end"]) != (start, end) or set(row["estimates"]) != set(feed.NAMES):
            raise ValueError(f"{start}: нарушены даты или состав версий history")
        leaving = row["end_status"] == "OUTSIDE"
        if leaving != (ticker not in by_end):
            raise ValueError(f"{start}: класс выхода не совпадает с составом конца")

        old = {
            name: sample["value"] for name, sample in row["estimates"].items()
            if sample["value"] is not None
        }
        month.baseline.update(
            members=1, missing=int(not old), exits=int(leaving),
            exit_known=int(leaving and bool(old)),
        )
        month.baseline.update(old.keys())

        guarded = estimates[GUARDED][ticker]
        sensitivity = estimates[SENSITIVITY][ticker]
        if guarded != sensitivity:
            if (
                guarded["reason"] != "QUARANTINED"
                or sensitivity["value"] is None
                or guarded["available_at_utc"] != sensitivity["available_at_utc"]
                or guarded["quarantine_flags"] != sensitivity["quarantine_flags"]
            ):
                raise ValueError(f"{start}: снятие карантина изменило другое условие")
            month.flags["matched_any"] += 1
            for flag in guarded["quarantine_flags"]:
                month.flags[f"matched_{flag}"] += 1
        for mode, result in ((GUARDED, guarded), (SENSITIVITY, sensitivity)):
            _record(month, mode, result, old, leaving)
    return month


def _sum_counts(counters):
    total = Counter()
    for counts in counters:
        total.update(counts)
    return total


def _fields(counts, fields):
    return {key: counts[key] for key in fields}


def _scope_counts(months, mode, scope):
    total = _sum_counts(month.baseline for month in months)
    subset = "EXITS" if scope == "EXITS" else "HISTORY"
    values = _sum_counts(month.archive.get((mode, subset), Counter()) for month in months)
    if subset == "EXITS":
        members = total["exits"]
        prior = total["exit_known"]
    else:
        members = total["members"]
        prior = members - total["missing"]
    missing = members - prior
    return {
        "intervals": len(months),
        "members": members,
        "prior_known": prior,
        "prior_missing": missing,
        "exits": total["exits"],
        "prior_exit_known": total["exit_known"],
        **_fields(values, MEASURES),
        "combined_known": prior + values["gain"],
        "still_missing": missing - values["gain"],
        "s02_unknown": members - values["known"],
    }


def decision_rows(frame, months, expected):
    day, cutoff = frame["day"], frame["decision_at"]
    pairs = [(month.start, month.end) for month in months]
    if len(pairs) != 60 or pairs != expected or pairs[-1][1] >= day:
        raise ValueError(f"{day}: нужны 60 завершенных пар из календаря")
    baseline = _sum_counts(month.baseline for month in months)
    if cutoff is not None:
        feed.usable_at(
            {"label_end_date": pairs[-1][1], "available_at_utc": cutoff}, day, cutoff
        )

    rows, unresolved = [], {}
    for mode in VARIANTS:
        counts = Counter()
        gaps = _sum_counts(month.gaps.get((mode, "HISTORY"), Counter()) for month in months)
        observed_months = usable_months = gaining_months = 0
        for month in months:
            observed_months += bool(month.archive.get((mode, "HISTORY"), Counter())["known"])
            usable = Counter()
            for (variant, stamp), candidates in month.by_time.items():
                if variant != mode:
                    continue
                dated = {"label_end_date": month.end, "available_at_utc": stamp}
                if feed.usable_at(dated, day, cutoff):
                    usable.update(candidates)
                else:
                    reason = "NO_DECISION_CLOCK" if cutoff is None else "AFTER_CUTOFF"
                    counts[reason] += candidates["known"]
                    gaps[reason] += candidates["gain"]
            counts.update(usable)
            usable_months += bool(usable["known"])
            gaining_months += bool(usable["gain"])

        still_missing = baseline["missing"] - counts["gain"]
        if still_missing != sum(gaps.values()):
            raise ValueError(f"{day}: суммы причин и остатков расходятся")
        rows.append({
            "day": day, "variant": mode, "intervals": len(months),
            "first": pairs[0][0], "last_end": pairs[-1][1],
            **_fields(baseline, BASE),
            "decision_clock": "UNKNOWN" if cutoff is None else "CONDITIONAL",
            "observed_months": observed_months, "usable_months": usable_months,
            "gaining_months": gaining_months,
            **_fields(counts, MEASURES + ("exit_known", "exit_gain")),
            "late_candidates": counts["AFTER_CUTOFF"],
            "no_clock_candidates": counts["NO_DECISION_CLOCK"],
            "combined_known": baseline["members"] - still_missing,
            "still_missing": still_missing,
            "s02_unknown": baseline["members"] - counts["known"],
        })
        unresolved[mode] = gaps
    return rows, unresolved


def analyze(data, asof):
    days = feed.dates(asof)
    sessions = feed.sessions(asof)
    positions = {day: index for index, day in enumerate(sessions)}
    rolling = deque(maxlen=60)
    months, decisions, decision_gaps = [], [], {}
    source = feed.frames(asof, data, include=INCLUDE, first=FIRST_START)
    for previous, current in pairwise(source):
        start, end = previous["day"], current["day"]
        if current["span"] != sessions[positions[start] : positions[end] + 1]:
            raise ValueError(f"{end}: нет полной последовательности сессий")
        if end >= feed.FIRST:
            bounds = window(end, days[:days.index(end) + 1], sessions[:positions[end] + 1])
            expected = [(pair["start"], pair["end"]) for pair in bounds["pairs"]]
            rows, gaps = decision_rows(current, rolling, expected)
            decisions.extend(rows)
            decision_gaps[end] = gaps
        if current["history"]:
            month = summarize_month(previous, current)
            rolling.append(month)
            months.append(month)
        elif end < feed.LAST:
            raise ValueError(f"{end}: пропущен интервал history")
    return months, decisions, decision_gaps


def _controls(root, name):
    with (root / f"{name}.csv").open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def _check_controls(root, months, decisions):
    pairs = _controls(root, "pairs")
    if len(pairs) != len(months) or len(pairs) != 359:
        raise ValueError("R127: изменилось число исходных интервалов")
    for month, row in zip(months, pairs, strict=True):
        base = month.baseline
        expected = {
            **_fields(base, BASE + feed.NAMES),
            "prior": base["members"] - base["missing"],
            "known": base["members"] - base["missing"],
            "added": 0,
        }
        if (month.start, month.end) != (row["start"], row["end"]) or any(
            int(row[key]) != value for key, value in expected.items()
        ):
            raise ValueError(f"{month.start}: исходные числа отличаются от R127")

    guarded = [row for row in decisions if row["variant"] == GUARDED]
    dates = _controls(root, "decisions")
    if len(guarded) != len(dates) or len(dates) != 300:
        raise ValueError("R127: изменилось число сигналов")
    for real, control in zip(guarded, dates, strict=True):
        if any(real[key] != control[key] for key in ("day", "first", "last_end")) or any(
            real[key] != int(control[key]) for key in ("members", "missing", "exits")
        ):
            raise ValueError(f"{real['day']}: окно отличается от R127")

    priority = _controls(root, "priority")
    keys = {(row["start"], row["end"]): int(row["missing"]) for row in priority}
    matched = [month for month in months if (month.start, month.end) in keys]
    if len(priority) != 92 or len(matched) != len(keys) or len(keys) != len(priority):
        raise ValueError("R127: не совпала группа приоритетных интервалов")
    if sum(keys.values()) != 26962 or any(
        month.baseline["missing"] != keys[month.start, month.end] for month in matched
    ):
        raise ValueError("R127: изменилось число пропусков в приоритетной группе")
    return matched


def _prefix(data, full, day):
    months, decisions, gaps = full
    shortened = analyze(data, day)
    expected = (
        [month for month in months if month.end <= day],
        [row for row in decisions if row["day"] <= day],
        {signal: rows for signal, rows in gaps.items() if signal <= day},
    )
    if shortened != expected:
        raise ValueError(f"{day}: результаты изменились в коротком префиксе")
    return {"end": day, "intervals": len(shortened[0]), "signals": len(shortened[1]) // 2}


def _csv(output, name, rows):
    with (output / f"{name}.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=tuple(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def _tables(output, months, priority, decisions, decision_gaps):
    scopes = [
        {"scope": scope, "variant": mode, **_scope_counts(source, mode, scope)}
        for scope, source in (("HISTORY", months), ("EXITS", months), ("PRIORITY", priority))
        for mode in VARIANTS
    ]
    _csv(output, "scopes", scopes)
    priority_keys = {month.start for month in priority}
    monthly = [
        {
            "start": month.start, "end": month.end, "priority": int(month.start in priority_keys),
            "scope": scope, "variant": mode, **_scope_counts([month], mode, scope),
        }
        for month in months for scope in ("HISTORY", "EXITS") for mode in VARIANTS
    ]
    _csv(output, "months", monthly)
    reasons = [
        {
            "start": month.start, "end": month.end, "scope": scope,
            "variant": mode, "reason": reason, "prior_gap_count": count,
        }
        for month in months for scope in ("HISTORY", "EXITS") for mode in VARIANTS
        for reason, count in sorted(month.gaps.get((mode, scope), {}).items())
    ]
    _csv(output, "gap_reasons", reasons)
    _csv(output, "windows", decisions)
    _csv(output, "window_gap_reasons", [
        {"day": day, "variant": mode, "reason": reason, "prior_gap_count": count}
        for day, by_mode in decision_gaps.items() for mode, gaps in by_mode.items()
        for reason, count in sorted(gaps.items())
    ])
    _csv(output, "comparisons", [
        {
            "scope": scope, "variant": mode, "source": name,
            **_fields(
                _sum_counts(month.differences.get((mode, name), Counter()) for month in source),
                BY_SOURCE,
            ),
        }
        for scope, source in (("HISTORY", months), ("PRIORITY", priority))
        for mode in VARIANTS for name in feed.NAMES
    ])
    return scopes


def main(root, output, data):
    full = analyze(data, feed.LAST)
    months, decisions, decision_gaps = full
    controls = root / "research/hq_reviews/r127/acceptance/output"
    priority = _check_controls(controls, months, decisions)
    prefix_day = next((row["day"] for row in decisions if row["gain"] > 0), feed.FIRST)
    prefix = _prefix(data, full, prefix_day)
    output.mkdir(parents=True, exist_ok=True)
    scopes = _tables(output, months, priority, decisions, decision_gaps)
    write_report(output, months, priority, decisions, scopes, prefix)


if __name__ == "__main__":
    root, output, data = map(Path, sys.argv[1:])
    main(root, output, data)
