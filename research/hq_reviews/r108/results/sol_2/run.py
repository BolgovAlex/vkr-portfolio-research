"""Сборка календаря ширины и отдельной ретроспективной диагностики."""

import argparse
import csv
from fractions import Fraction
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path


TASK = Path("research/hq_reviews/r108")
ROLE = Path(__file__).resolve().parent
BASE = "4ec07aa85de147d61ef600b8871ab3138ecef435"


def load(name):
    path = ROLE / f"{name}.py"
    spec = spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _integer(value, location):
    if value in ("", None):
        return None
    if not value.isascii() or not value.isdecimal():
        raise ValueError(f"STOP {location}")
    return int(value)


def read(path, texts, numbers):
    result = []
    with path.open(newline="", encoding="utf-8") as file:
        reader = csv.DictReader(file)
        if not set((*texts, *numbers)) <= set(reader.fieldnames or ()):
            raise ValueError(f"UNKNOWN {path.name}/fields")
        for line, row in enumerate(reader, 2):
            values = {field: row.get(field) or None for field in texts}
            values.update({field: _integer(row.get(field), f"{path.name}/{line}/{field}") for field in numbers})
            result.append(values)
    return result


def read_months(task, history):
    raw = read(task / "shared/months.csv", ("return_month", "signal", "status"), (*history.FIELDS, *history.PANEL))
    rows = history.normalize_months(raw)
    expected = [f"{year}-{month:02d}" for year in range(history.LAST_YEAR + 1 - max(history.WINDOWS), history.LAST_YEAR + 1)
                for month in range(1, 13)]
    actual = [row["return_month"] for row in rows]
    if set(actual) - set(expected):
        raise ValueError("STOP months/window")
    if actual != expected:
        raise ValueError("UNKNOWN months/calendar")
    return rows


def read_windows(task, history, retrospective):
    result = {}
    for row in read(task / "reference/windows.csv", (), retrospective.WINDOW_FIELDS):
        years = row["years"]
        if years is None:
            raise ValueError("UNKNOWN windows/years")
        if years not in history.WINDOWS or years in result:
            raise ValueError(f"STOP windows/{years}")
        result[years] = row
    if result.keys() != set(history.WINDOWS):
        raise ValueError("UNKNOWN windows")
    return result


def percent(numerator, denominator):
    return f"{100 * Fraction(numerator, denominator):.6f}" if numerator is not None and denominator else None


def _printable_history(row):
    median = row["median"]
    if median is not None:
        return {**row, "median": f"{median:.0f}" if median.denominator == 1 else f"{median:.1f}"}
    return row


def price_tables(rows, history):
    by_window = {years: history.window(rows, years) for years in history.WINDOWS}
    widths = []
    thresholds = []
    panel = []
    for years, window in by_window.items():
        for field in history.FIELDS:
            row = _printable_history(history.history_stats(window, field))
            widths.append(dict(years=years, **row, lost_pct_from_n=percent(row["lost_from_n"], row["n_pairs"])))
            for threshold in history.THRESHOLDS:
                thresholds.append(dict(years=years, **history.threshold_history(window, field, threshold)))
        for field in ("n", "full", *history.PANEL):
            row = _printable_history(history.history_stats(window, field))
            panel.append(dict(years=years, source="R107" if field in history.PANEL else "R108",
                              **{key: row[key] for key in ("field", "months", "pairs", "minimum", "first_min_signal", "median", "status")}))
    return by_window, widths, thresholds, panel


def retrospective_tables(rows, by_window, widths, task, history, retrospective):
    inputs = read(task / "reference/terminal.csv", ("signal",), tuple(retrospective.TERMINAL_FIELDS.values()))
    terminal = retrospective.align_terminal(rows, inputs)
    windows = read_windows(task, history, retrospective)
    terminal_windows = []
    fixed = []
    minimums = {(row["years"], row["field"]): row["minimum"] for row in widths}
    for years, monthly in by_window.items():
        selected = history.window(terminal, years)
        bounds = retrospective.fixed_bounds(monthly, selected, windows[years])
        for field in retrospective.TERMINAL_FIELDS:
            base = retrospective.terminal_total(selected, field)
            relative = percent(base["lost"], base["pairs"])
            terminal_windows.append(dict(years=years, **base, loss_pct=relative,
                                         loss_rate_status="OK" if relative is not None else "UNKNOWN"))
            rolling_min = minimums[years, field]
            lower, upper = bounds[field]["fixed_lower"], bounds[field]["fixed_upper"]
            for threshold in history.THRESHOLDS:
                fixed.append(dict(years=years, field=field, threshold=threshold, monthly_minimum=rolling_min,
                                  fixed_lower=lower, fixed_upper=upper,
                                  fixed_exact=lower if lower == upper else None,
                                  status=retrospective.fixed_comparison(rolling_min, lower, upper, threshold)))
    monthly = [dict(**row, loss_pct=percent(row["lost"], row["pairs"])) for row in terminal]
    return terminal_windows, monthly, fixed, list(windows.values())


def write_csv(path, rows):
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=rows[0].keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def calculate(repo):
    history, retrospective = load("history"), load("retrospective")
    task = repo / TASK
    rows = read_months(task, history)
    by_window, widths, thresholds, panel = price_tables(rows, history)
    loss, terminal_months, fixed, windows = retrospective_tables(
        rows, by_window, widths, task, history, retrospective
    )
    summary = {
        "revision": BASE, "python": "CPython 3.13",
        "input_manifest_sha256": sha256((task / "sol_2.sha256").read_bytes()).hexdigest(),
        "market_admission": "STOP", "market_result": "UNKNOWN", "market_years_completed": 0,
        "training_eligibility": "UNKNOWN",
        "source_projection_status": "OK", "source_preliminary_decimal_conversion": "STOP_RESOLVED",
        "calendar": {"from": rows[0]["return_month"], "through": rows[-1]["return_month"], "months": len(rows),
                     "source_unknown_months": sum(row["status"] == "UNKNOWN" for row in rows),
                     "reserved_training_months": history.TRAINING_MONTHS},
        "history": widths, "full_thresholds": [row for row in thresholds if row["field"] == "full"],
        "independent_panel": panel, "terminal": loss, "fixed": fixed, "unions": windows,
    }
    tables = {"history": widths, "thresholds": thresholds, "panel": panel,
              "terminal": loss, "terminal_months": terminal_months, "fixed": fixed}
    return tables, summary


def build(repo, output):
    tables, summary = calculate(repo)
    section = load("section")
    output.mkdir(parents=True, exist_ok=True)
    for name, rows in tables.items():
        write_csv(output / f"{name}.csv", rows)
    (output / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (output / "section.md").write_text(section.render(summary), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    build(args.repo, args.output)
