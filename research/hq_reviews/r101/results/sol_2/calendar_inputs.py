"""Датированные ключи решения и отдельная ретроспективная проверка покрытия"""

from collections import Counter, defaultdict
import csv
from datetime import date
from fractions import Fraction


HORIZONS = (25, 35, 40, 50)
FLAGS = ("price7", "price2", "bars2", "cfo")
TERMINAL_MONTH = "2021-12"
COMPLETE = "complete_conditional_holder_path"
CENSORED = "censored_at_development_end"
ENTRY_SUPPORTED = {"no_recorded_event", "cash_amount_and_payable_supported", "quantity_split_with_document"}


def require(condition, key):
    if not condition:
        raise ValueError(f"{key} - нарушен контракт календаря или ключей")


def add_month(month, step=1):
    year, m = map(int, month.split("-"))
    require(1 <= m <= 12 and month == f"{year:04d}-{m:02d}", month)
    y, remainder = divmod(12*year + m-1 + step, 12)
    return f"{y:04d}-{remainder+1:02d}"


def read_rows(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def index(rows, columns):
    items = {}
    for row in rows:
        key = tuple(row[name] for name in columns)
        require(key not in items and all(key), key)
        items[key] = row
    return items


def timeline(rows):
    previous = None
    for row in rows:
        month, decision = row["month"], row["return_month"]
        require(add_month(month) == decision and (previous is None or month == previous), month)
        year = int(decision[:4])
        require(all(row[f"y{h}"] == str(int(2022-h <= year <= 2021)) for h in HORIZONS), month)
        previous = decision
    require(len(rows) == 600 and rows[0]["month"] == "1971-12" and previous == TERMINAL_MONTH, "timeline")
    return rows


def decision_view(rows, signal_date):
    """Только признаки запрошенного дня, без S04 и следующих состояний"""
    require(date.fromisoformat(signal_date).isoformat() == signal_date, signal_date)
    current = {}
    for row in rows:
        if row["signal_date"] != signal_date:
            continue
        key = row["security_id"]
        require(key and key not in current, (signal_date, key))
        values = tuple(row[k] for k in FLAGS)
        require(all(value in ("0", "1", "") for value in values), (signal_date, key, "flags"))
        current[key] = {k: int(v) if v else None for k, v in zip(FLAGS, values, strict=True)}
    return current


def diagnostics(root):
    package = root / "research/hq_reviews/r101"
    grid = timeline(read_rows(package / "shared/timeline.csv"))
    raw_signals = read_rows(package / "shared/signals.csv")
    raw_paths = read_rows(package / "shared/paths.csv")
    keys = index(raw_signals, ("signal_date", "security_id"))
    path_keys = index(raw_paths, ("signal_date", "security_id"))
    require(path_keys.keys() <= keys.keys(), "paths/signal_key")
    cohorts = index(read_rows(package / "reference/cohorts.csv"), ("signal_date",))
    month_dates, features, paths = {}, defaultdict(list), defaultdict(list)
    for (signal_date,), row in cohorts.items():
        parsed = date.fromisoformat(signal_date)
        month = signal_date[:7]
        require(parsed.isoformat() == signal_date and month not in month_dates, signal_date)
        month_dates[month] = signal_date
    for (signal_date, _), row in keys.items():
        require((signal_date,) in cohorts, (signal_date, "cohort"))
        features[signal_date].append(row)
    for (signal_date, _), row in path_keys.items():
        paths[signal_date].append(row)
    available = {}
    for signal_date, rows in features.items():
        available[signal_date] = decision_view(rows, signal_date)
        cohort = cohorts[(signal_date,)]
        expected = int(cohort["original_admitted"]) - int(cohort["quarantined_admissions"])
        require(expected == len(available[signal_date]), (signal_date, "cohort_positions"))

    result = []
    for row in grid:
        month, next_month = row["month"], row["return_month"]
        signal_date, next_date = month_dates.get(month), month_dates.get(next_month)
        supplied = available.get(signal_date)
        next_supplied = available.get(next_date)
        found = paths.get(signal_date)
        result.append(month_row(row, signal_date, supplied, found, next_date, next_supplied, cohorts))
    terminal_date = month_dates.get(TERMINAL_MONTH)
    terminal_signals, terminal_paths = available.get(terminal_date), paths.get(terminal_date)
    terminal = dict(
        month=TERMINAL_MONTH, evaluation_date="2021-12-31", s03_snapshot_date=terminal_date,
        s03_keys=len(terminal_signals) if terminal_signals is not None else None,
        s04_keys=len(terminal_paths) if terminal_paths is not None else None,
        s04_censored=path_counts(terminal_paths)["censored"] if terminal_paths is not None else None,
        account_state_status="UNKNOWN", next_execution_status="UNKNOWN", decision_in_scope=False,
    )
    return grid, result, raw_signals, terminal


def path_counts(rows):
    stats = Counter()
    for row in rows:
        state, quarantine = row["path_status"], row["label_quarantine"]
        require(quarantine in ("0", "1", ""), (row["signal_date"], row["security_id"], "quarantine"))
        stats["censored"] += state == CENSORED
        stats["quote_gap"] += row["quote_status"] != "conditional_nominal_vendor_close"
        entry_gap = row["entry_event_status"] not in ENTRY_SUPPORTED
        stats["entry_gap"] += entry_gap
        stats["holder_event_gap"] += state == "holder_event_incomplete"
        stats["daily_price_gap"] += state == "daily_price_path_incomplete"
        stats["entry_known"] += bool(row["entry"])
        stats["end_known"] += bool(row["end"])
        stats["missing_dates"] += not (row["entry"] and row["end"])
        stats["quarantine"] += quarantine == "1"
        stats["quarantine_unknown"] += quarantine == ""
        stats["unpriced_days_known_gap"] += bool(row["unpriced_days"] and Fraction(row["unpriced_days"]) > 0)
        stats["blocked_events_known_gap"] += bool(row["blocked_events"] and Fraction(row["blocked_events"]) > 0)
        if state == COMPLETE and quarantine == "0":
            stats["complete"] += 1
            stats["complete_entry_gap"] += entry_gap
    return stats


def month_row(row, signal_date, features, found, next_date, next_features, cohorts):
    count = len(features) if features is not None else None
    stats = path_counts(found) if found is not None else None
    cohort = cohorts.get((signal_date,), {})
    expected = cohort.get("expected_cohort_positions")
    fraction = str(Fraction(count, int(expected))) if count is not None and expected else None
    month, after = row["month"], row["return_month"]
    raw_scope = "S03_PROJECTION" if features is not None else (
        "DOCUMENTED_AGGREGATE_ONLY" if "1990-01" <= month <= "1999-12" else "UNKNOWN")
    return dict(
        **row, raw_scope=raw_scope, signal_date=signal_date, s03_status="KNOWN" if features is not None else "UNKNOWN",
        s03_keys=count, named_cohort=cohort.get("membership_cohort"), named_cohort_positions=expected,
        s03_cohort_share=fraction,
        price7=sum(f["price7"] == 1 for f in features.values()) if count is not None else None,
        price2=sum(f["price2"] == 1 for f in features.values()) if count is not None else None,
        bars2=sum(f["bars2"] == 1 for f in features.values()) if count is not None else None,
        cfo=sum(f["cfo"] == 1 for f in features.values()) if count is not None else None,
        market4=sum(f["price2"] == f["bars2"] == 1 for f in features.values()) if count is not None else None,
        full5=sum(f["price2"] == f["bars2"] == f["cfo"] == 1 for f in features.values()) if count is not None else None,
        s04_status="KNOWN" if found is not None else "UNKNOWN", s04_keys=len(found) if found is not None else None,
        s03_without_s04=count-(len(found) if found is not None else 0) if count is not None else None,
        **{f"s04_{name}": stats[name] if stats is not None else None for name in
           ("complete", "complete_entry_gap", "quote_gap", "entry_gap", "holder_event_gap",
            "daily_price_gap", "entry_known", "end_known", "missing_dates", "quarantine",
            "quarantine_unknown", "unpriced_days_known_gap", "blocked_events_known_gap", "censored")},
        paths16="UNKNOWN" if stats is None else ("YES" if stats["complete"] >= 16 else "BELOW_ON_RECORD"),
        paths200="UNKNOWN" if stats is None else ("YES" if stats["complete"] >= 200 else "BELOW_ON_RECORD"),
        next_snapshot_date=next_date, next_s03_keys=len(next_features) if next_features is not None else None,
        next_same_keys=len(features.keys() & next_features.keys()) if features is not None and next_features is not None else None,
        next_snapshot_status="KNOWN" if next_features is not None else "UNKNOWN",
        next_account_status="UNKNOWN", terminal_month=int(after == TERMINAL_MONTH),
    )


def span(rows, predicate):
    selected = [r for r in rows if predicate(r)]
    run, best = [], []
    for row in selected:
        if run and add_month(run[-1]["month"]) != row["month"]:
            run = []
        run.append(row)
        if len(run) > len(best):
            best = run.copy()
    by_year = Counter(row["return_month"][:4] for row in selected)
    full_years = sorted(y for y, count in by_year.items() if count == 12)
    streak = longest = 0
    previous = None
    for year in map(int, full_years):
        streak = streak+1 if previous is not None and year == previous+1 else 1
        longest = max(longest, streak)
        previous = year
    return dict(count=len(selected), longest=len(best), first=best[0]["month"] if best else None,
                last=best[-1]["month"] if best else None, full_years=len(full_years), consecutive_full_years=longest)
