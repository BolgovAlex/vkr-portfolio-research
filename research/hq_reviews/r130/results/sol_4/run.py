"""Применение трех вариантов оценки к CORE и V16 на общем календаре"""

import csv
import json
import sys
from collections import Counter
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
if not __package__:
    sys.path.insert(0, str(HERE.parents[2]))

from r129.results.sol_4.api import evaluate
from r130 import feed
from r130.results.sol_4.api import score, series_at
from r130.results.sol_4.diagnostics import (
    PAIRS, PRIORITY, ZERO, blind_errors, donor_sample, fill_sensitivity, observations, sources,
)

MODES = ("CORE", "V16")
VARIANTS = ("SWITCH", "SNAPSHOT", "S02")


@dataclass
class Study:
    months: list = field(default_factory=list)
    measures: list = field(default_factory=list)
    median_dates: list = field(default_factory=list)
    comparisons: dict = field(default_factory=lambda: {
        (mode, pair): Counter() for mode in MODES for pair in PAIRS
    })
    median_totals: dict = field(default_factory=lambda: {mode: Counter() for mode in MODES})
    counts: list = field(default_factory=list)
    core_coverage: dict = field(default_factory=dict)


def _one(reader, data, day):
    try:
        blocks = tuple(reader(data, first=day, through=day))
    except KeyError as error:
        if error.args == (day,):
            return None
        raise
    if not blocks:
        return None
    if len(blocks) != 1 or blocks[0]["day"] != day:
        raise ValueError(f"{day}: ожидался один блок нужной даты")
    return blocks[0]


def _pure(series, estimate):
    row = estimate[series]
    return {
        "series": series, "known": row["known_weight"], "unknown": row["unknown_weight"],
        "exit_unknown": row["exit_unknown_weight"],
        "exact": row["exact"], "flat": row["flat"], "exit_loss": row["exit_loss"],
    }


def _sign(number):
    if number is None:
        return "UNKNOWN"
    if number > ZERO:
        return "POSITIVE"
    return "NEGATIVE" if number < ZERO else "ZERO"


def _monthly(meta, variant, record):
    if record is None:
        return {
            **meta, "variant": variant,
            "series": series_at(meta["end"]) if variant == "SWITCH" else variant.lower(),
            "known_weight": None, "unknown_weight": None, "exit_unknown_weight": None,
            "scenario_spread": None, "status": "UNKNOWN", "strict_flip": None, "touch_zero": None,
            "flat_sign": "UNKNOWN", "exit_loss_sign": "UNKNOWN",
        }
    equity = meta["equity_weight"]
    flat, loss = record["flat"], record["exit_loss"]
    if flat is None:
        status = "UNKNOWN"
    elif equity == 0:
        status = "CASH_ONLY"
    elif record["exact"] is None:
        status = "PARTIAL"
    else:
        status = "EXACT"
    return {
        **meta, "variant": variant, "series": record["series"],
        "known_weight": record["known"], "unknown_weight": record["unknown"],
        "exit_unknown_weight": record["exit_unknown"],
        "scenario_spread": None if flat is None else flat - loss,
        "status": status, "strict_flip": None if flat is None else flat > 0 and loss < 0,
        "touch_zero": None if flat is None else flat != loss and (flat == 0 or loss == 0),
        "flat_sign": _sign(flat), "exit_loss_sign": _sign(loss),
    }


def _source_row(meta, result, checks):
    base = None if result is None else result["known"]
    extra = None if checks is None else checks["candidate_weight"]
    return {
        **meta, "series": series_at(meta["end"]), "primary_known": base,
        "verified_rows": None if checks is None else checks["verified"],
        "technical_extra_rows": None if checks is None else checks["candidates"],
        "technical_extra_weight": extra,
        "technical_exit_rows": None if checks is None else checks["exit_candidates"],
        "technical_exit_weight": None if checks is None else checks["exit_candidate_weight"],
        **{f"candidate_{series}": None if checks is None else checks[series] for series in PRIORITY},
        "technical_known": None if checks is None else base + extra,
        "basis_status": "UNKNOWN" if checks is None or checks["candidates"] else "NO_CANDIDATE",
    }


def _median_row(meta, sample, blind, fills, result):
    row = {
        **meta, "series": series_at(meta["end"]),
        "core_donors": None if sample is None else sample["known_count"],
        "core_donors_after_mask": None if sample is None else sample["retained_count"],
        **{
            name: None if blind is None else blind[name]
            for name in ("hidden", "compared", "hidden_weight", "compared_weight", "changed_weight")
        },
        **{
            name: None if fills is None else fills[name]
            for name in (
                "survivor_missing", "survivor_missing_weight", "with_donors", "with_donors_weight",
                "filled", "filled_weight", "unfilled_survivor_weight",
            )
        },
        "fill_changed_weight": None if fills is None else fills["changed_weight"],
        "exit_unknown_weight": None if result is None else result["exit_unknown"],
        "fill_shifted_result": None if fills is None else fills["did_change"],
    }
    return row


def _totals(counter, blind, fills, series):
    counter.update(blind)
    counter.update(
        months=1, filled_months=int(bool(fills["filled"])), changed_months=int(fills["did_change"]),
        survivor_missing=fills["survivor_missing"], survivor_missing_weight=fills["survivor_missing_weight"],
        fill_count=fills["filled"], fill_weight=fills["filled_weight"],
        fill_changed_weight=fills["changed_weight"], unavailable_fills=fills["with_donors"] - fills["filled"],
        abs_delta=abs(fills["delta"]),
        fill_flat_sign_change=int(fills["flat_sign_change"]),
        fill_loss_sign_change=int(fills["loss_sign_change"]),
    )
    counter[f"compared_{series}"] += blind["compared"]


def _record_month(study, start, end, signal, outcome, selections):
    pairs = outcome is not None
    series = series_at(end)
    sample = labels = exits = None
    if pairs:
        labels = observations(outcome)
        exits = {ticker: row["leaving"] for ticker, row in outcome["rows"].items()}
        sample = donor_sample(start, selections["CORE"][0], labels, exits, series)
        counts = {"start": start, "end": end, "members": len(labels), "exits": sum(exits.values())}
        names = next(iter(labels.values())).keys() if labels else ()
        counts.update({name: sum(row[name] is not None for row in labels.values()) for name in names})
        counts["any"] = sum(any(value is not None for value in row.values()) for row in labels.values())
        study.counts.append(counts)

    for mode in MODES:
        keys, w = selections.get(mode, ((), None))
        results = source_checks = blind = fills = switch = None
        meta = {
            "start": start, "end": end, "mode": mode,
            "selected": None if signal is None else len(keys),
            "equity_weight": None if w is None else sum(w.values(), ZERO),
            "input_status": "MISSING_SIGNAL" if signal is None else "OK" if pairs else "MISSING_OUTCOME",
        }
        if pairs:
            switch = score(signal, w, outcome)
            estimate = evaluate(signal, w, outcome)
            results = {"SWITCH": switch, "SNAPSHOT": _pure("snapshot", estimate), "S02": _pure("s02", estimate)}
            if switch != results[series.upper()]:
                raise ValueError(f"{end}: основная ветвь не совпала с выбранным источником")
            if mode == "CORE":
                study.core_coverage[start] = estimate["coverage"]
            source_checks, cross = sources(keys, w, labels, exits, series)
            for pair, comparison in cross.items():
                study.comparisons[mode, pair].update(comparison)
            blind = blind_errors(keys, w, sample)
            fills = fill_sensitivity(keys, w, labels, exits, switch, sample)
            _totals(study.median_totals[mode], blind, fills, series)

        for variant in VARIANTS:
            study.months.append(_monthly(meta, variant, None if results is None else results[variant]))
        study.measures.append(_source_row(meta, switch, source_checks))
        study.median_dates.append(_median_row(meta, sample, blind, fills, switch))


def analyze(data, *, days=feed.DAYS):
    study = Study()
    following = dict(zip(feed.DAYS, feed.CALENDAR[1:], strict=True))
    for day in days:
        end = following[day]
        signal = _one(feed.signals, data, day)
        selections = {}
        outcome = None
        if signal is not None:
            for mode in MODES:
                keys = feed.select(signal, mode)
                selections[mode] = keys, feed.shares(signal, keys)
            outcome = _one(feed.outcomes, data, end)
            if outcome is not None and outcome["start"] != day:
                raise ValueError(f"{end}: несовместимое начало исхода")
        _record_month(study, day, end, signal, outcome, selections)
    return study


def _csv(path):
    with path.open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def check_r129(root, study):
    prior = root / "research/hq_reviews/r129"
    outcomes = {r["start"]: r for r in _csv(prior / "shared/outcomes.csv")}
    for row in study.counts:
        if {key: str(value) for key, value in row.items()} != outcomes[row["start"]]:
            raise ValueError(f"{row['start']}: счетчики исхода расходятся с R129")
    legacy = {
        row["start"]: row for row in _csv(prior / "results/sol_4/output/coverage.csv")
        if row["mode"] == "CORE"
    }
    for start, row in study.core_coverage.items():
        if any(value != Fraction(legacy[start][key]) for key, value in row.items()):
            raise ValueError(f"{start}: веса покрытия CORE расходятся с R129")
    if len(study.counts) == len(feed.DAYS):
        accepted = json.loads((prior / "acceptance/output/summary.json").read_text(encoding="utf-8"))
        core = [row for row in study.months if row["mode"] == "CORE"]
        for series in ("snapshot", "s02"):
            rows = [row for row in core if row["variant"] == series.upper()]
            actual = {
                f"{series}_complete": sum(row["status"] == "EXACT" for row in rows),
                f"{series}_strict_flip": sum(row["strict_flip"] is True for row in rows),
            }
            if any(value != accepted["modes"]["CORE"][key] for key, value in actual.items()):
                raise ValueError("Контроль одиночных рядов CORE расходится с приемкой R129")
    return {"outcomes": len(study.counts), "core_coverage": len(study.core_coverage)}


def main(root, output, data):
    from r130.results.sol_4.report import publish

    study = analyze(data)
    checks = check_r129(root, study)
    prefix = analyze(data, days=feed.DAYS[:1])
    if (
        prefix.months != study.months[:len(prefix.months)]
        or prefix.median_dates != study.median_dates[:len(prefix.median_dates)]
        or prefix.measures != study.measures[:len(prefix.measures)]
    ):
        raise ValueError("Первый интервал изменился на физическом префиксе")
    output.mkdir(parents=True, exist_ok=True)
    publish(output, study, checks, prefix.months[0]["end"])


if __name__ == "__main__":
    root, output, data = map(Path, sys.argv[1:])
    main(root, output, data)
