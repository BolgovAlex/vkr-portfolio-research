"""Классификация покрытия оценки по закрепленным численностям R114."""

import argparse
from collections import Counter, defaultdict
import csv
from datetime import date
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path


ROLE = Path(__file__).resolve().parent
TASK = Path("research/hq_reviews/r114")
BASE = "99eb514a275b962153243f241e2fde3c9a30f5d4"
GROUPS = ("all", "p60", "q60", "p72", "q72")
CATEGORIES = ("positive", "quote", "zero", "blank", "absent")
HISTORY = ("month", "signal", "end", "sessions")
OUTCOME_COLUMNS = (*HISTORY, "group", "n", *CATEGORIES, "exit_positive")
GAP_COLUMNS = (*HISTORY, "price", "q_lag", *GROUPS[1:], "n")
WINDOWS = (
    ("1997-2021", "1997-01", "2021-12"),
    ("first_299", "1997-01", "2021-11"),
    ("dec_2021", "2021-12", "2021-12"),
    ("1987-2021", "1987-01", "2021-12"),
    ("1982-2021", "1982-01", "2021-12"),
)
METRICS = (
    "n", "mark", "quote", "unknown", "zero", "blank", "absent", "exit_positive",
    "quote_complete_q", "quote_broken_q", "numeric_values",
)
FLAGS = ("complete_mark", "complete_with_quote", "complete_only_with_quote")
THRESHOLDS = ("force_unknown_strict_at", "force_unknown_with_quote_at")


def load(name):
    spec = spec_from_file_location(name, ROLE / f"{name}.py")
    if spec is None or spec.loader is None:
        raise ImportError(name)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _rows(path, columns):
    try:
        with path.open(encoding="utf-8", newline="") as stream:
            reader = csv.DictReader(stream)
            fields = reader.fieldnames or []
            if not set(columns) <= set(fields) or len(fields) != len(set(fields)):
                raise ValueError(f"STOP {path.name}/заголовок")
            for row in reader:
                location = f"{path.name}/{reader.line_num}"
                selected = {field: row.get(field) for field in columns}
                if any(value is None for value in selected.values()):
                    raise ValueError(f"STOP {location}/поля")
                yield selected, location
    except FileNotFoundError as error:
        raise ValueError(f"UNKNOWN отсутствует {path.name}") from error


def _count(raw, location):
    if not raw.isascii() or not raw.isdecimal():
        raise ValueError(f"STOP {location}/счетчик")
    return int(raw)


def _calendar(row, location):
    month = row["month"]
    signal, end = date.fromisoformat(row["signal"]), date.fromisoformat(row["end"])
    sessions = _count(row["sessions"], f"{location}/sessions")
    if end.isoformat()[:7] != month or signal >= end or sessions == 0:
        raise ValueError(f"STOP {location}/границы месяца")
    return signal.isoformat(), end.isoformat(), sessions


def read_outcomes(path):
    grid, calendar = {}, {}
    for row, where in _rows(path, OUTCOME_COLUMNS):
        month, group = row["month"], row["group"]
        identity = (month, group)
        if group not in GROUPS or identity in grid:
            raise ValueError(f"STOP {where}/группа или повтор")
        timing = _calendar(row, where)
        if calendar.setdefault(month, timing) != timing:
            raise ValueError(f"STOP {where}/разные границы {month}")
        values = {field: _count(row[field], f"{where}/{field}") for field in ("n", *CATEGORIES, "exit_positive")}
        if sum(values[price] for price in CATEGORIES) != values["n"] or values["exit_positive"] > values["positive"]:
            raise ValueError(f"STOP {where}/баланс категорий")
        grid[identity] = values
    return grid, calendar


def read_gaps(path, grid, calendar):
    gaps = defaultdict(Counter)
    nonpositive_types = CATEGORIES[1:]
    for row, where in _rows(path, GAP_COLUMNS):
        month, price = row["month"], row["price"]
        time = _calendar(row, where)
        if calendar.get(month) != time or price not in nonpositive_types:
            raise ValueError(f"STOP {where}/дата или тип пробела")
        count = _count(row["n"], f"{where}/n")
        lag = _count(row["q_lag"], f"{where}/q_lag")
        if count == 0 or lag > time[2] or (lag == 0 and price != "quote"):
            raise ValueError(f"STOP {where}/размер или отставание пробела")
        assigned = ["all"]
        for group in GROUPS[1:]:
            flag = row[group]
            available = (month, group) in grid
            if (available and flag not in ("0", "1")) or (not available and flag != ""):
                raise ValueError(f"STOP {where}/флаг {group}")
            if flag == "1":
                assigned.append(group)
        for group in assigned:
            counts = gaps[month, group]
            counts[price] += count
            if price == "quote":
                counts["quote_complete_q" if lag == 0 else "quote_broken_q"] += count
    for identity, values in grid.items():
        for price in nonpositive_types:
            if gaps.get(identity, {}).get(price, 0) != values[price]:
                raise ValueError(f"STOP не сверены gaps и outcomes для {identity} {price}")
    return gaps


def _forcing_size(total, missing):
    return total - missing + 1 if missing else None


def _month_row(month, group, timing, outcome, gap, api):
    signal, end, sessions = timing
    identity = dict(month=month, signal=signal, end=end, sessions=sessions, group=group)
    if outcome is None:
        return dict(**identity, status="UNKNOWN", reason="GROUP_UNAVAILABLE",
                    **dict.fromkeys((*METRICS, *FLAGS, *THRESHOLDS)))
    potential = Counter()
    numeric = 0
    for price in CATEGORIES:
        count = outcome[price]
        potential[api.PRICE_STATUS[price]] += count
        mark = api.mark(price, 1, None, True)
        if mark["value"] is not None:
            numeric += count
    direct, quoted, unknown = (potential[name] for name in ("MARK", "QUOTE", "UNKNOWN"))
    n = outcome["n"]
    return dict(
        **identity, status="OK", reason="",
        n=n, mark=direct, quote=quoted, unknown=unknown,
        zero=outcome["zero"], blank=outcome["blank"], absent=outcome["absent"],
        exit_positive=outcome["exit_positive"],
        quote_complete_q=gap.get("quote_complete_q", 0), quote_broken_q=gap.get("quote_broken_q", 0),
        numeric_values=numeric,
        complete_mark=int(direct == n), complete_with_quote=int(unknown == 0),
        complete_only_with_quote=int(unknown == 0 and quoted > 0),
        force_unknown_strict_at=_forcing_size(n, quoted + unknown),
        force_unknown_with_quote_at=_forcing_size(n, unknown),
    )


def _months(first, last):
    for year in range(int(first[:4]), int(last[:4]) + 1):
        for number in range(1, 13):
            month = f"{year:04d}-{number:02d}"
            if first <= month <= last:
                yield month


def month_table(grid, calendar, gaps, api):
    months = tuple(_months("1972-01", "2021-12"))
    if set(months) != calendar.keys() or any((month, "all") not in grid for month in months):
        raise ValueError("UNKNOWN неполный календарь outcomes")
    return [_month_row(month, group, calendar[month], grid.get((month, group)), gaps.get((month, group), {}), api)
            for month in months for group in GROUPS]


def window_table(rows):
    results = []
    for window, first, last in WINDOWS:
        for group in GROUPS:
            relevant = [row for row in rows if row["group"] == group and first <= row["month"] <= last]
            known = [row for row in relevant if row["status"] == "OK"]
            status = "OK" if len(known) == len(relevant) else "UNKNOWN"
            totals = {field: sum(row[field] for row in known) if known else None for field in (*METRICS, *FLAGS)}
            results.append(dict(window=window, first=first, last=last, group=group,
                                status=status, months=len(relevant), known_months=len(known), **totals))
    return results


def calculate(repo):
    api = load("api")
    root = repo / TASK
    grid, calendar = read_outcomes(root / "shared/outcomes.csv")
    gaps = read_gaps(root / "shared/gaps.csv", grid, calendar)
    months = month_table(grid, calendar, gaps, api)
    windows = window_table(months)
    dec = next(row for row in months if row["month"] == "2021-12" and row["group"] == "all")
    example_held = 8
    lower, upper = api.overlap_bounds(dec["n"], dec["unknown"], example_held)
    summary = dict(
        revision=BASE, scope="US_DEVELOPMENT_AGGREGATES",
        input_manifest_sha256=sha256((root / "sol_2.sha256").read_bytes()).hexdigest(),
        python="CPython 3.13", units=dict(mark_amount="micro_usd", units="shares", coverage="issue_signal_pairs"),
        market_admission="STOP", account_nav="UNKNOWN", cash_from_marks="UNKNOWN",
        no_guarantee_reason="NO_HOLDINGS_OR_UNIT_BASIS_IN_AGGREGATES",
        data=dict(
            calendar_months=len(calendar), outcome_rows=len(grid), month_group_rows=len(months),
            group_months_unavailable=sum(row["status"] == "UNKNOWN" for row in months),
        ),
        windows={window: {row["group"]: row for row in windows if row["window"] == window}
                 for window, _, _ in WINDOWS},
        december_example=dict(
            source_month=dec["month"], group=dec["group"], start_pool=dec["n"], unresolved=dec["unknown"],
            relevant_holdings=example_held, lower_unresolved=lower, upper_unresolved=upper,
            force_unknown_at=dec["force_unknown_with_quote_at"],
        ),
    )
    return {"by_month": months, "by_window": windows}, summary


def build(repo, output):
    tables, summary = calculate(repo)
    section = load("section")
    output.mkdir(parents=True)
    for name, rows in tables.items():
        with (output / f"{name}.csv").open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    encoded = json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    (output / "summary.json").write_text(encoded, encoding="utf-8")
    (output / "section.md").write_text(section.render(summary), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    build(args.repo, args.output)
