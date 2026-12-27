"""Датированные поля группы ledger, необходимые для календаря и выходов."""

from collections import Counter, defaultdict
import csv
from dataclasses import dataclass
from datetime import date
from hashlib import sha256
from io import StringIO


BASE = "research/hq_reviews/r79"
SOURCE = "667befc6b4d16ecb31bdf8b2c286aa98ed4b2824"
MANIFEST = f"{BASE}/ledger.sha256"
MANIFEST_SHA = "7adb22537d13f9b98ada82dde903e60cdff01b1f3ec02af63e2405c1426b1ed5"
SIGNALS = f"{BASE}/decision_dates.csv"
ACTIVE = f"{BASE}/shared/active.csv"
SESSIONS = f"{BASE}/shared/sessions.csv"
HOLDINGS = f"{BASE}/shared/holdings.csv"
DAILY = "research/hq_reviews/r70/archive/daily.csv"
BATCHES = "research/hq_reviews/r78/shared/batches.csv"
EXECUTION = "research/hq_reviews/r70/results/sol_4/output/execution.csv"
YEARS = ("2019", "2020", "2021")
MODELS = ("H", "B", "M")


class InputIssue(ValueError):
    def __init__(self, status, key, reason, scope):
        super().__init__(f"{status} {key}: {reason}")
        self.as_row = {"status": status, "key": key, "reason": reason, "scope": scope}


def check(condition, key, reason, scope, status="STOP"):
    if not condition:
        raise InputIssue(status, key, reason, scope)


def day_key(raw):
    try:
        value = date.fromisoformat(raw).isoformat()
    except (TypeError, ValueError):
        value = None
    check(value == raw and value is not None, raw, "invalid calendar date", "calendar")
    return value


def int_field(raw, key, name):
    check(raw not in (None, ""), key, f"missing {name}", name, "UNKNOWN")
    try:
        return int(raw)
    except ValueError as exc:
        raise InputIssue("STOP", key, f"invalid {name}", name) from exc


@dataclass(frozen=True)
class Order:
    sent: int
    filled: int | None
    side: str
    outcome: str
    fill_record: str


@dataclass(frozen=True)
class Ledger:
    days: dict
    signals: dict
    active: dict
    batches: dict
    pre: dict
    post: dict
    orders: dict


def session_days(rows, daily_rows):
    header = {}
    for row in rows:
        key = (row["year"], day_key(row["date"]), row["model"])
        year, _, model = key
        check(year in YEARS and model in MODELS and key not in header, key, "invalid or duplicate session", "calendar")
        check(row["signal"] in ("0", "1") and row["has_fills"] in ("0", "1"), key, "invalid session flags", "calendar")
        positions = int_field(row["positions"], key, "positions")
        check(positions >= 0, key, "negative position count", "holdings")
        header[key] = (positions, row["signal"] == "1", row["has_fills"] == "1")

    seen = set()
    for row in daily_rows:
        key = (row["year"], day_key(row["date"]), row["model"])
        check(key not in seen and key in header, key, "duplicate or unexpected archived close", "calendar")
        check(
            int_field(row["position_count"], key, "position_count") == header[key][0],
            key, "archived and issued position counts differ", "holdings",
        )
        seen.add(key)
    missing = sorted(header.keys() - seen)
    check(not missing, missing[0] if missing else "daily", "archived close missing", "calendar", "UNKNOWN")

    days = {}
    for year, expected in zip(YEARS, (253, 254, 253), strict=True):
        dates = tuple(sorted({day for y, day, _ in header if y == year}))
        check(len(dates) <= expected, year, "extra sessions", "calendar")
        check(len(dates) == expected, year, "incomplete sessions", "calendar", "UNKNOWN")
        check(
            (dates[0], dates[-1]) == (f"{int(year) - 1}-12-31", f"{year}-12-31"),
            year, "start or end date differs", "calendar",
        )
        for day in dates:
            for model in MODELS:
                check((year, day, model) in header, (year, day, model), "missing model close", "calendar", "UNKNOWN")
        days[year] = dates
    return days, header


def signal_sets(rows, active_rows, days, header):
    signals = {year: set() for year in YEARS}
    for row in rows:
        year, signal = row["year"], day_key(row["signal"])
        key = (year, signal)
        check(year in days and signal in days[year], key, "signal outside archive sessions", "signals")
        check(signal not in signals[year], key, "duplicate signal", "signals")
        signals[year].add(signal)
    for year in YEARS:
        check(len(signals[year]) == 12, year, "expected 12 signals", "signals", "UNKNOWN")
        for day in days[year]:
            for model in MODELS:
                check(
                    header[year, day, model][1] == (day in signals[year]),
                    (year, day, model), "signal flag differs from the dated list", "signals",
                )

    by_ordinal = defaultdict(dict)
    for row in active_rows:
        year, signal, security = row["year"], day_key(row["signal"]), row["security_id"]
        key = (year, signal)
        check(year in signals and signal in signals[year], key, "active list has no signal", "active lists")
        ordinal = int_field(row["ordinal"], key, "ordinal")
        check(1 <= ordinal <= 16 and ordinal not in by_ordinal[key], key, "invalid or duplicate ordinal", "active lists")
        check(bool(security), (year, signal, ordinal), "missing security key", "active lists", "UNKNOWN")
        check(security not in by_ordinal[key].values(), (year, signal, security), "duplicate security", "active lists")
        by_ordinal[key][ordinal] = security

    active = {}
    for year, dates in signals.items():
        for signal in dates:
            key = (year, signal)
            check(len(by_ordinal[key]) == 16, key, "incomplete active list", "active lists", "UNKNOWN")
            active[key] = frozenset(by_ordinal[key].values())
    return {year: tuple(sorted(dates)) for year, dates in signals.items()}, active


def batch_days(rows, days, signals):
    by_model = {}
    next_day = {(year, a): b for year, dates in days.items() for a, b in zip(dates, dates[1:])}
    for row in rows:
        year, model = row["year"], row["model"]
        signal, execution = day_key(row["signal"]), day_key(row["execution"])
        key = (year, signal, model)
        check(
            year in signals and signal in signals[year] and model in MODELS and key not in by_model,
            key, "invalid or duplicate batch key", "exit evidence",
        )
        check(next_day.get((year, signal)) == execution, key, "batch execution is not on next session", "exit evidence")
        by_model[key] = execution
    result = {}
    for year, dates in signals.items():
        for signal in dates:
            for model in MODELS:
                key = (year, signal, model)
                check(key in by_model, key, "missing batch date", "exit evidence", "UNKNOWN")
            result[year, signal] = by_model[year, signal, MODELS[0]]
    return result


def holding_slices(rows, days, header):
    pre = {(year, day, model): {} for year in days for day in days[year] for model in MODELS}
    post = {key: {} for key in pre}
    seen = set()
    for row in rows:
        year, day, security = row["year"], day_key(row["date"]), row["security_id"]
        key = (year, day, security)
        check(year in days and day in days[year] and bool(security), key, "invalid holdings key", "holdings")
        check(key not in seen, key, "duplicate holdings row", "holdings")
        seen.add(key)
        nonzero = False
        for model in MODELS:
            for side, slice_ in (("pre", pre), ("post", post)):
                amount = int_field(row[f"{side}_{model}"], key, f"{side}_{model}")
                check(amount >= 0, (*key, model), "negative share balance", "holdings")
                if amount:
                    slice_[year, day, model][security] = amount
                    nonzero = True
        check(nonzero, key, "row has no positive balance", "holdings")

    for year, dates in days.items():
        for i, day in enumerate(dates):
            for model in MODELS:
                key = (year, day, model)
                prior = {} if i == 0 else post[year, dates[i - 1], model]
                check(pre[key] == prior, key, "pre balance differs from preceding close", "holdings")
                check(len(post[key]) == header[key][0], key, "post holdings count differs from calendar", "holdings")
                if i == 0:
                    check(not post[key], key, "nonempty initial equity position", "holdings")
    return pre, post


def order_index(rows, batches, header):
    orders, actual = {}, Counter()
    for row in rows:
        year, model, security = row["year"], row["model"], row["security_id"]
        signal, execution = day_key(row["signal"]), day_key(row["execution"])
        key = (year, signal, model, security)
        check(
            model in MODELS and key not in orders and bool(security) and batches.get((year, signal)) == execution,
            key, "invalid or duplicate execution key", "exit evidence",
        )
        sent = int_field(row["sent"], key, "sent")
        side, outcome, record = row["side"], row["outcome"], row["fill_record"]
        check(
            (side == "BUY" and sent > 0) or (side == "SELL" and sent < 0),
            key, "submission sign differs from side", "exit evidence",
        )
        filled = None
        if (outcome, record) == ("FILLED", "PRESENT"):
            filled = int_field(row["filled"], key, "filled")
            check(0 < abs(filled) <= abs(sent) and sent * filled > 0, key, "invalid filled quantity", "exit evidence")
            actual[year, execution, model] += 1
        else:
            check(
                (outcome, record) == ("UNKNOWN", "ABSENT") and row["filled"] in ("", None),
                key, "conflicting execution status", "exit evidence",
            )
        orders[key] = Order(sent, filled, side, outcome, record)
    for key, (_, _, has_fills) in header.items():
        check(bool(actual[key]) == has_fills, key, "execution flag differs from issued fills", "exit evidence")
    return orders


def load(root, verified):
    def read(path):
        try:
            return (root / path).read_bytes()
        except FileNotFoundError as exc:
            raise InputIssue("UNKNOWN", path, "pinned input missing", "input provenance") from exc

    raw = read(MANIFEST)
    check(sha256(raw).hexdigest() == MANIFEST_SHA, MANIFEST, "SHA-256 differs", "input provenance")
    verified[MANIFEST] = MANIFEST_SHA
    pins = {}
    for line in raw.decode("utf-8").splitlines():
        digest, relative = line.split("  ", 1)
        check(relative not in pins, relative, "repeated manifest key", "input provenance")
        pins[relative] = digest

    def rows(path):
        blob = read(path)
        digest = sha256(blob).hexdigest()
        check(digest == pins.get(path), path, "SHA-256 differs", "input provenance")
        verified[path] = digest
        return csv.DictReader(StringIO(blob.decode("utf-8")))

    days, header = session_days(rows(SESSIONS), rows(DAILY))
    signals, active = signal_sets(rows(SIGNALS), rows(ACTIVE), days, header)
    batches = batch_days(rows(BATCHES), days, signals)
    pre, post = holding_slices(rows(HOLDINGS), days, header)
    orders = order_index(rows(EXECUTION), batches, header)
    return Ledger(days, signals, active, batches, pre, post, orders)
