"""Сборка помесячной диагностики отбора по конечной дате."""

import argparse
from collections import defaultdict
import csv
from fractions import Fraction
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path


TASK = Path("research/hq_reviews/r107")
ROLE = Path(__file__).resolve().parent
BASE = "41c6a3e63de62241b6c69bc1e7a25a1d239f1636"
WINDOW_FIELDS = ("years", "unique_ids", "always", "first", "last", "both_ends")
SOURCE_REVISION = "70893a9868a772cb1f945b22545e59aee5b0fad1"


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
    with path.open(newline="", encoding="utf-8") as file:
        reader = csv.DictReader(file)
        if not set((*texts, *numbers)) <= set(reader.fieldnames or ()):
            raise ValueError(f"UNKNOWN {path.name}/fields")
        result = []
        for line, row in enumerate(reader, 2):
            record = {field: row.get(field) or None for field in texts}
            record.update({field: _integer(row.get(field), f"{path.name}/{line}/{field}") for field in numbers})
            result.append(record)
    return result


def read_inputs(root, survival):
    breadth = read(root / "shared/breadth.csv", ("ym", "return_month"), tuple(f"n{k}" for k in survival.DEPTHS))
    terminal = read(root / "reference/terminal.csv", ("ym",), tuple(f"last{k}" for k in survival.DEPTHS))
    windows = {}
    for row in read(root / "reference/windows.csv", (), WINDOW_FIELDS):
        years = row["years"]
        if years is None:
            raise ValueError("UNKNOWN windows/years")
        if years not in survival.WINDOWS or years in windows:
            raise ValueError(f"STOP windows/{years}")
        windows[years] = row
    if windows.keys() != set(survival.WINDOWS):
        raise ValueError("UNKNOWN windows")
    months = survival.compare_months(breadth, terminal)
    expected_months = [f"{year}-{month:02d}" for year in range(survival.FIRST_RETURN, survival.LAST_RETURN + 1)
                       for month in range(1, 13)]
    actual_months = [row["return_month"] for row in months if row["depth"] == 1]
    if set(actual_months) - set(expected_months):
        raise ValueError("STOP months/window")
    if actual_months != expected_months:
        raise ValueError("UNKNOWN months/calendar")
    return months, windows


def pct(value):
    return None if value is None else f"{100 * value:.6f}"


def rate_fields(rate):
    return {
        **{field: rate[field] for field in ("months", "rate_months", "pairs", "kept", "lost")},
        "loss_pair_pct": pct(rate["loss_pair"]),
        "loss_month_mean_pct": pct(rate["loss_month_mean"]),
        "difference_pp": pct(rate["difference"]),
    }


def span(rows, years, through=2021):
    start = through + 1 - years
    return [row for row in rows if start <= int(row["return_month"][:4]) <= through]


def maximum_gap(rows):
    known = [row for row in rows if row["difference"] is not None]
    return min(known, key=lambda row: (-abs(row["difference"]), row["year"], row["depth"]), default=None)


def rate_tables(months, survival):
    by_year = defaultdict(list)
    for row in months:
        by_year[int(row["return_month"][:4]), row["depth"]].append(row)
    annual = [dict(year=year, depth=depth, **survival.loss_rates(group))
              for (year, depth), group in sorted(by_year.items())]
    survival_rows, window_rates = [], []
    for years in survival.WINDOWS:
        window = span(months, years)
        for depth in survival.DEPTHS:
            rate = survival.loss_rates([row for row in window if row["depth"] == depth])
            survival_rows.append(dict(years=years, depth=depth, **{k: rate[k] for k in ("pairs", "kept", "lost")}))
            peak = maximum_gap([row for row in annual if row["depth"] == depth and 2022 - years <= row["year"]])
            window_rates.append(dict(years=years, depth=depth, **rate_fields(rate),
                                     max_abs_gap_year=peak["year"] if peak else None,
                                     max_abs_gap_pp=pct(abs(peak["difference"])) if peak else None,
                                     difference_pp_at_peak=pct(peak["difference"]) if peak else None))
    yearly = [dict(year=row["year"], depth=row["depth"], **rate_fields(row)) for row in annual]
    peak = maximum_gap(annual)
    peak_summary = dict(year=peak["year"], depth=peak["depth"], **rate_fields(peak)) if peak else None
    return survival_rows, yearly, window_rates, peak_summary


def groups(months, windows, survival):
    output = []
    for years in survival.WINDOWS:
        row = survival.key_partition(windows[years], [month for month in span(months, years) if month["depth"] == 1])
        output.append(dict(**row,
                           first_absent_last_pct=pct(Fraction(row["first_only"], row["first"])) if row["first"] else None,
                           unique_absent_last_pct=pct(Fraction(row["unique_absent_last"], row["unique_ids"]))
                           if row["unique_ids"] else None))
    return output


def portfolios(months, survival):
    rows = []
    for row in months:
        if row["depth"] != 62:
            continue
        for size in survival.SIZES:
            status = "OK" if size <= row["pairs"] else "STOP"
            result = (survival.account_bounds(row["pairs"], row["kept"], size)
                      if status == "OK" else dict(min_lost=None, max_lost=None))
            rows.append(dict(ym=row["ym"], return_month=row["return_month"], depth=62, size=size,
                             pairs=row["pairs"], kept=row["kept"], lost=row["lost"], status=status, **result))

    windows = []
    for years in survival.WINDOWS:
        window = span(rows, years)
        for size in survival.SIZES:
            relevant = [row for row in window if row["size"] == size]
            feasible = [row for row in relevant if row["status"] == "OK"]
            windows.append(dict(years=years, size=size, months=len(relevant), feasible_months=len(feasible),
                                stop_months=len(relevant) - len(feasible),
                                zero_loss_possible=sum(row["min_lost"] == 0 for row in feasible),
                                some_loss_unavoidable=sum(row["min_lost"] > 0 for row in feasible),
                                all_loss_possible=sum(row["max_lost"] == size for row in feasible),
                                no_loss_guaranteed=sum(row["max_lost"] == 0 for row in feasible)))
    return rows, windows


def write_csv(path, rows):
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=rows[0].keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def calculate(repo):
    survival = load("survival")
    task = repo / TASK
    observed, windows = read_inputs(task, survival)
    survival_rows, annual, window_rates, peak = rate_tables(observed, survival)
    cohorts = groups(observed, windows, survival)
    bounds, bound_windows = portfolios(observed, survival)
    by_month = [dict(**row, loss_pct=pct(Fraction(row["lost"], row["pairs"])) if row["pairs"] else None)
                for row in observed]
    example = [row for row in bounds if row["return_month"] == "1997-01"]
    summary = {
        "revision": BASE, "source_revision": SOURCE_REVISION, "source_release": "2022.03", "python": "CPython 3.13",
        "input_manifest_sha256": sha256((task / "sol_2.sha256").read_bytes()).hexdigest(),
        "source_diagnostic": "RETROSPECTIVE_PANEL_KEYS", "source_end_date_assumption": "STOP",
        "market_admission": "STOP", "market_result": "UNKNOWN", "monetary_loss": "UNKNOWN",
        "calendar": {"signal_from": observed[0]["ym"], "signal_through": observed[-1]["ym"],
                     "first_return_month": observed[0]["return_month"], "last_return_month": observed[-1]["return_month"],
                     "months": len(observed) // len(survival.DEPTHS)},
        "window_rates": window_rates, "peak_year_gap": peak, "cohorts": cohorts, "account_windows": bound_windows,
        "account_example": example,
    }
    tables = {"months": by_month, "annual": annual, "survival": survival_rows, "window_rates": window_rates,
              "cohorts": cohorts, "position_bounds": bounds}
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
