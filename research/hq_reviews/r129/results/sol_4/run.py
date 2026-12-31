"""Два контроля по стартовому составу на 300 последовательных парах"""

import csv
import sys
from collections import Counter
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
if not __package__:
    sys.path.insert(0, str(HERE.parents[2]))

from r129 import feed
from r129.results.sol_4.api import ONE, SERIES, VERSIONS, ZERO, evaluate
from r129.results.sol_4.report import public_month, write_report

MODES = ("ALL", "CORE")
CAPITAL = 100_000
BP = 10_000


def start_controls(signal):
    members = signal["members"]
    core = {ticker for ticker, row in members.items() if feed.eligible(row, 8)}
    counts = {
        "members": len(members), "core": len(core),
        "full_id": sum(feed.eligible(row, 11) for row in members.values()),
    }

    modes = {}
    for mode, selected in (("ALL", members), ("CORE", core)):
        size = len(selected)
        weight = min(Fraction(1, 10), Fraction(4, 5 * size)) if size else ZERO
        modes[mode] = {
            "selected": size, "unit_weight": weight, "cash": ONE - size * weight,
            "weights": {ticker: weight if ticker in selected else ZERO for ticker in members},
            "status": "OK" if size else "EMPTY",
        }
    return counts, modes


def _pairs(first, through):
    beginning, ending = (feed.DAYS.index(day) for day in (first, through))
    if beginning > ending:
        raise ValueError("Нарушен порядок границ сигналов")
    left = feed.CALENDAR[beginning : ending + 1]
    right = feed.CALENDAR[beginning + 1 : ending + 2]
    return tuple(zip(left, right, strict=True))


def _paired_inputs(data, first, through):
    pairs = _pairs(first, through)
    starts = feed.signals(data, first=first, through=through)
    ends = None
    for (start, end), signal in zip(pairs, starts, strict=True):
        if signal["day"] != start:
            raise ValueError("Левый кадр не совпал с календарем")
        counts, controls = start_controls(signal)
        if ends is None:
            ends = iter(feed.outcomes(data, first=pairs[0][1], through=pairs[-1][1]))
        outcome = next(ends, None)
        if outcome is None or (outcome["start"], outcome["day"]) != (start, end):
            raise ValueError("Правая пара не совпала с календарем")
        yield signal, counts, controls, outcome
    if next(ends, None) is not None:
        raise ValueError("Лишний правый кадр")


def _outcome_counts(outcome):
    counts = Counter(members=len(outcome["rows"]))
    for row in outcome["rows"].values():
        observed = {version for version, value in row["values"].items() if value is not None}
        counts.update(observed)
        counts["any"] += bool(observed)
        counts["exits"] += row["leaving"]
    return {key: counts[key] for key in ("members", "exits", "any", *VERSIONS)}


def _sign(number):
    if number is None:
        return "UNKNOWN"
    if number > ZERO:
        return "POSITIVE"
    return "NEGATIVE" if number < ZERO else "ZERO"


def _scenario_switch(flat, exit_loss):
    if flat is None or exit_loss is None:
        return "UNKNOWN"
    if flat > 0 and exit_loss < 0:
        return "STRICT"
    if flat != exit_loss and (flat == 0 or exit_loss == 0):
        return "TOUCH"
    return "UNCHANGED"


def _scenario(label, metadata, item, coverage, *, max_weight):
    equity = metadata["equity_weight"]
    known, unknown = item["known_weight"], item["unknown_weight"]
    flat, loss = item["flat"], item["exit_loss"]
    if equity == 0:
        status = "CASH_ONLY"
    elif unknown == 0:
        status = "EXACT"
    else:
        status = "PARTIAL" if known else "UNKNOWN"
    spread = None if flat is None else flat - loss
    exit_unknown = item["exit_unknown_weight"]
    return {
        **metadata, "version": label, "result_status": status, **item,
        "known_positions": int(known / max_weight) if max_weight else 0,
        "unknown_positions": int(unknown / max_weight) if max_weight else 0,
        "exit_unknown_positions": int(exit_unknown / max_weight) if max_weight else 0,
        "unknown_known_elsewhere": coverage["any_weight"] - known,
        "exit_unknown_known_elsewhere": exit_unknown - coverage["exit_unknown_all_versions"],
        "unknown_all_versions": equity - coverage["any_weight"],
        "max_single_unknown_weight": max_weight if unknown else ZERO,
        "max_single_exit_unknown_weight": max_weight if exit_unknown else ZERO,
        "max_single_exit_unknown_bp": max_weight * BP if exit_unknown else ZERO,
        "flat_sign": _sign(flat), "exit_loss_sign": _sign(loss),
        "scenario_switch": _scenario_switch(flat, loss),
        "scenario_spread": spread,
        "scenario_spread_bp": None if spread is None else spread * BP,
        "scenario_spread_usd": None if spread is None else spread * CAPITAL,
    }


def _monthly(signal, outcome, controls):
    monthly, coverages = [], []
    for mode, control in controls.items():
        result = evaluate(signal, control["weights"], outcome)
        exits_without_any = sum(
            bool(control["weights"][ticker]) and row["leaving"]
            and all(value is None for value in row["values"].values())
            for ticker, row in outcome["rows"].items()
        )
        equity = ONE - control["cash"]
        metadata = {
            "start": signal["day"], "end": outcome["day"], "mode": mode,
            "members": len(signal["members"]), "selected": control["selected"],
            "start_status": control["status"],
            "equity_weight": equity, "cash_weight": control["cash"],
        }
        coverage = result["coverage"]
        all_unknown = equity - coverage["any_weight"]
        sign_span = coverage["positive_upper"] - coverage["positive_lower"]
        coverages.append({
            **metadata, **coverage, "unknown_all_versions": all_unknown,
            "exit_unknown_all_versions": control["unit_weight"] * exits_without_any,
            "exit_unknown_all_versions_positions": exits_without_any,
            "positive_span": sign_span, "disputed_sign_weight": sign_span - all_unknown,
        })

        for version in SERIES:
            monthly.append(_scenario(
                version, metadata, result[version], coverages[-1], max_weight=control["unit_weight"]
            ))
    _set_publication(monthly)
    return monthly, coverages


def _set_publication(rows):
    all_counts = {
        row["version"]: row["known_positions"] for row in rows if row["mode"] == "ALL"
    }
    for row in rows:
        number = row["known_positions"]
        if number == 1:
            status = "SINGLE_OBSERVATION"
        elif row["mode"] == "CORE" and number > 0 and all_counts[row["version"]] - number == 1:
            status = "SINGLE_COMPLEMENT"
        else:
            status = "AGGREGATE"
        row["publication"] = status


def analyze(data, *, first=feed.FIRST, through=feed.LAST, boundary=None):
    if feed.VERSIONS != VERSIONS:
        raise ValueError("Изменился состав архивных версий")
    months, coverages = [], []
    checks = {"signals": [], "outcomes": []}
    boundary = {} if boundary is None else boundary
    for signal, counts, controls, outcome in _paired_inputs(data, first, through):
        start, end = signal["day"], outcome["day"]
        if start in boundary and boundary[start] != (signal, counts, controls):
            raise ValueError("Стартовый срез изменился при полном чтении")
        month, coverage = _monthly(signal, outcome, controls)
        months.extend(month)
        coverages.extend(coverage)
        checks["signals"].append({"day": start, **counts})
        checks["outcomes"].append({"start": start, "end": end, **_outcome_counts(outcome)})
    return months, coverages, checks


def _boundary(data, days):
    result = {}
    for day in days:
        signal, = feed.signals(data, first=day, through=day)
        if signal["day"] != day:
            raise ValueError("Срез сигнала сдвинут")
        result[day] = (signal, *start_controls(signal))
    return result


def _check_published(root, checks):
    shared = root / "research/hq_reviews/r129/shared"
    for name, actual in checks.items():
        with (shared / f"{name}.csv").open(encoding="utf-8", newline="") as stream:
            reference = list(csv.DictReader(stream))
        expected = [{key: str(value) for key, value in row.items()} for row in actual]
        if expected != reference:
            raise ValueError(f"{name}: контрольные агрегаты штаба не совпали")


def _years(months):
    groups = {}
    for row in months:
        key = row["end"][:4], row["mode"], row["version"]
        groups.setdefault(key, []).append(row)
    data = []
    for (year, mode, version), rows in sorted(groups.items()):
        results = Counter(row["result_status"] for row in rows)
        switches = Counter(row["scenario_switch"] for row in rows)
        defined = [row for row in rows if row["scenario_spread"] is not None]
        widest = max((row["scenario_spread_bp"] for row in defined), default=None)
        data.append({
            "end_year": year, "mode": mode, "version": version, "months": len(rows),
            "complete_with_equity": results["EXACT"], "cash_only": results["CASH_ONLY"],
            "partial": results["PARTIAL"], "all_equity_unknown": results["UNKNOWN"],
            "known_scenarios": len(defined), "strict_flip": switches["STRICT"],
            "touch_zero": switches["TOUCH"], "max_spread_bp_when_defined": widest,
        })
    return data


def _table(output, name, rows):
    with (output / f"{name}.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=tuple(rows[0]), lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: "UNKNOWN" if value is None else value for key, value in row.items()})


def main(root, output, data):
    boundary = _boundary(data, (feed.FIRST, feed.LAST))
    months, coverages, checks = analyze(data, boundary=boundary)
    _check_published(root, checks)
    prefix_end = feed.FIRST
    short_months, short_coverages, short_checks = analyze(
        data, through=prefix_end, boundary={prefix_end: boundary[prefix_end]}
    )
    if (
        short_months != [row for row in months if row["start"] <= prefix_end]
        or short_coverages != [row for row in coverages if row["start"] <= prefix_end]
        or any(rows != checks[name][:len(rows)] for name, rows in short_checks.items())
    ):
        raise ValueError("На физическом префиксе изменился первый результат")

    output.mkdir(parents=True, exist_ok=True)
    years = _years(months)
    _table(output, "months", [public_month(row) for row in months])
    _table(output, "coverage", coverages)
    _table(output, "years", years)
    isolation = {
        "status": "OK", "individual_signal_checks": list(boundary),
        "prefix_last_start": prefix_end, "prefix_last_end": short_months[-1]["end"],
    }
    write_report(output, months, coverages, years, checks, isolation)


if __name__ == "__main__":
    root, output, data = map(Path, sys.argv[1:])
    main(root, output, data)
