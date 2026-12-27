"""Датировка прав, условных выплат и доступности на одной акции в R80."""

import argparse
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
import csv
from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from hashlib import sha256
import io
import json
from pathlib import Path


BASE_SHA = "dd6d911ecf85171c9ecf8a95aac421a0e8282c8b"
R80 = Path("research/hq_reviews/r80")
PANEL = R80 / "panel"
CALENDAR = PANEL / "calendar.csv"
EVENTS = PANEL / "events.csv"
DECISIONS = Path("research/hq_reviews/r79/decision_dates.csv")
ACTIVE = Path("research/hq_reviews/r79/shared/active.csv")
YEARS = ("2019", "2020", "2021")
CONDITIONAL = "CONDITIONAL"
UNKNOWN = "UNKNOWN"
OUTSIDE = "OUTSIDE"


class SourceStop(ValueError):
    def __init__(self, source, key, reason):
        super().__init__(f"{source}:{key}:{reason}")
        self.issue = {
            "status": "STOP", "source": source, "key": key, "reason": reason,
            "dependent_status": UNKNOWN, "dependent_scope": "R80_SOL_3_PANEL_ANALYSIS",
        }


def require(condition, source, key, reason):
    if not condition:
        raise SourceStop(source, key, reason)


def key_label(key):
    return "/".join(key)


def valid_date(text, source, key):
    try:
        valid = date.fromisoformat(text).isoformat() == text
    except (ValueError, TypeError):
        valid = False
    require(valid, source, key, "INVALID_DATE")
    return text


def int_field(text, source, key, field, minimum):
    try:
        value = int(text)
    except (TypeError, ValueError):
        raise SourceStop(source, key, f"INVALID_{field}") from None
    require(value >= minimum, source, key, f"INVALID_{field}")
    return value


def bit(text, source, key, field):
    require(text in ("0", "1"), source, key, f"INVALID_{field}")
    return text == "1"


def insert(rows, key, value, source):
    require(key not in rows, source, key_label(key), "DUPLICATE_KEY")
    rows[key] = value


class Sources:
    def __init__(self, root):
        self.root = root
        self.hashes = {}
        self.tape = self.manifest(R80 / "tape.sha256")
        self.panel = self.manifest(PANEL / "files.sha256", self.tape)

    def raw(self, path, pinned=None):
        key = path.as_posix()
        try:
            raw = (self.root / path).read_bytes()
        except FileNotFoundError:
            raise SourceStop("input", key, "MISSING_FILE") from None
        digest = sha256(raw).hexdigest()
        if pinned is not None:
            require(digest == pinned.get(key), "input", key, "SHA256_MISMATCH")
        self.hashes[key] = digest
        return raw

    def manifest(self, path, pinned=None):
        raw = self.raw(path, pinned)
        return {name: digest for digest, name in (line.split(maxsplit=1) for line in raw.decode().splitlines())}

    def rows(self, path):
        raw = self.raw(path, self.tape)
        if path.parent == PANEL:
            require(self.hashes[path.as_posix()] == self.panel.get(path.as_posix()), "panel", path.as_posix(), "SHA256_MISMATCH")
        return csv.DictReader(io.StringIO(raw.decode("utf-8"), newline=""))


@dataclass(frozen=True)
class Calendar:
    days: dict
    trading: tuple
    signals: tuple
    day_window: dict


@dataclass(frozen=True)
class Close:
    cents: int | None
    status: str
    reason: str
    event_rows: int


@dataclass
class Study:
    calendars: dict
    active: dict
    closes: dict
    events: dict


def read_calendars(sources):
    rows, signals = {}, {}
    for row in sources.rows(CALENDAR):
        year, day = row["year"], row["date"]
        key = year, day
        valid_date(day, "calendar", key_label(key))
        require(year in YEARS, "calendar", key_label(key), "UNEXPECTED_START")
        fields = tuple(bit(row[field], "calendar", key_label(key), field) for field in ("trading", "settlement", "signal"))
        insert(rows, key, fields, "calendar")
    for row in sources.rows(DECISIONS):
        key = row["year"], row["signal"]
        require(key in rows and all((rows[key][0], rows[key][2])), "decision_dates", key_label(key), "UNCONFIRMED_SIGNAL")
        insert(signals, key, True, "decision_dates")

    calendars = {}
    for year in YEARS:
        days = {day: flags for (start, day), flags in rows.items() if start == year}
        dates = sorted(days)
        require(
            bool(dates) and dates[0] == f"{int(year)-1}-12-31" and dates[-1][:4] == year,
            "calendar", year, "WRONG_START_BOUNDARIES",
        )
        for before, after in zip(dates, dates[1:]):
            require((date.fromisoformat(after) - date.fromisoformat(before)).days == 1, "calendar", f"{year}/{before}/{after}", "MISSING_CALENDAR_DAY")
        trading = tuple(day for day in dates if days[day][0])
        decision_dates = tuple(day for day in dates if (year, day) in signals)
        require(len(trading) == 253 and trading[0] == dates[0] and trading[-1] == dates[-1], "calendar", year, "WRONG_TRADING_HORIZON")
        require(
            len(decision_dates) == 12 and decision_dates[0] == dates[0] and decision_dates == tuple(day for day in dates if days[day][2]),
            "calendar", year, "WRONG_SIGNAL_CALENDAR",
        )
        windows = {day: decision_dates[bisect_left(decision_dates, day) - 1] for day in trading[1:]}
        calendars[year] = Calendar(days, trading, decision_dates, windows)
    return calendars


def read_active(sources, calendars):
    by_key = {}
    for row in sources.rows(ACTIVE):
        year, signal, security = row["year"], row["signal"], row["security_id"]
        key = (year, signal, security)
        require(year in calendars and signal in calendars[year].signals and bool(security), "active", key_label(key), "UNEXPECTED_ACTIVE_KEY")
        ordinal = int_field(row["ordinal"], "active", key_label(key), "ordinal", 1)
        insert(by_key, key, ordinal, "active")
    active = {}
    for year, calendar in calendars.items():
        for signal in calendar.signals:
            members = sorted((i, security) for (y, s, security), i in by_key.items() if (y, s) == (year, signal))
            require([i for i, _ in members] == list(range(1, 17)), "active", f"{year}/{signal}", "WRONG_ACTIVE_ORDINALS")
            active[year, signal] = dict((security, i) for i, security in members)
    return active


def grid(calendars, active):
    expected = {}
    for year, calendar in calendars.items():
        union = set()
        for day, signal in calendar.day_window.items():
            current = active[year, signal]
            union.update(current)
            for security in sorted(union):
                expected[year, day, security] = (signal, current.get(security))
    return expected


def read_closes(sources, expected):
    closes = {}
    for year in YEARS:
        for row in sources.rows(PANEL / f"closes_{year}.csv"):
            key = row["year"], row["date"], row["security_id"]
            label = key_label(key)
            require(row["year"] == year and key in expected, "closes", label, "UNEXPECTED_DAILY_KEY")
            ordinal = int_field(row["ordinal"], "closes", label, "ordinal", 1) if row["ordinal"] else None
            require(expected[key] == (row["signal"], ordinal), "closes", label, "WRONG_WINDOW_OR_ORDINAL")
            num_rows = int_field(row["rows"], "closes", label, "rows", 0)
            count = int_field(row["event_rows"], "closes", label, "event_rows", 0)
            status, reason = row["status"], row["reason"]
            if status == CONDITIONAL:
                require(reason == "OK" and num_rows > 0, "closes", label, "INCONSISTENT_PRICE_STATUS")
                cents = int_field(row["cents"], "closes", label, "cents", 1)
            else:
                require(status == UNKNOWN and reason in ("ABSENT", "BASIS") and row["cents"] == "", "closes", label, "INCONSISTENT_PRICE_STATUS")
                cents = None
            insert(closes, key, Close(cents, status, reason, count), "closes")
    missing = expected.keys() - closes.keys()
    require(not missing, "closes", key_label(min(missing)) if missing else "", "MISSING_DAILY_KEY")
    return closes


def plan_close(calendar, origin, scheduled, label):
    if scheduled in (None, ""):
        return UNKNOWN, None, UNKNOWN, None, None
    if scheduled == OUTSIDE:
        return OUTSIDE, None, OUTSIDE, None, None
    valid_date(scheduled, "events", label)
    require(scheduled >= origin, "events", label, "PLANNED_DATE_PRECEDES_ENTITLEMENT")
    if scheduled > calendar.trading[-1]:
        return OUTSIDE, None, OUTSIDE, None, None
    require(scheduled in calendar.days, "calendar", label, "PLANNED_DATE_NOT_IN_CALENDAR")
    i = bisect_left(calendar.trading, scheduled)
    pay = calendar.trading[i]
    opened = calendar.trading[i + 1] if i + 1 < len(calendar.trading) else None
    return CONDITIONAL, pay, CONDITIONAL if opened else OUTSIDE, opened, not calendar.days[scheduled][0]


def event_record(row, calendar, label):
    kind, source_status = row["kind"], row["status"]
    scheduled = row["scheduled"] or None
    amount = None
    if kind == "dividends" and source_status == CONDITIONAL:
        try:
            amount = Fraction(row["cash_usd"])
        except (ValueError, ZeroDivisionError, TypeError):
            raise SourceStop("events", label, "INVALID_CONDITIONAL_RATE") from None
        require(amount >= 0, "events", label, "NEGATIVE_CONDITIONAL_RATE")
        classification = "ZERO_RATE" if amount == 0 else "POSITIVE_RATE"
        pay_status, pay, open_status, opened, nontrade = plan_close(calendar, row["date"], scheduled, label)
    else:
        require(source_status == "STOP", "events", label, "UNSUPPORTED_EVENT_STATUS")
        require(not row["cash_usd"] and not row["ratio"] and scheduled is None, "events", label, "UNSUPPORTED_EVENT_WITH_TERMS")
        classification = "UNKNOWN_RATE" if kind == "dividends" else "QUANTITY_CHANGE" if kind == "splits" else "UNSUPPORTED_EVENT"
        pay_status, pay, open_status, opened, nontrade = UNKNOWN, None, UNKNOWN, None, None

    pay_window = calendar.day_window[pay] if pay else None
    open_window = calendar.day_window[opened] if opened else None
    return {
        "year": row["year"], "signal": row["signal"], "date": row["date"], "security_id": row["security_id"],
        "kind": kind, "source_status": source_status, "event_class": classification, "cash_usd": amount,
        "rows": int_field(row["rows"], "events", label, "rows", 1), "scheduled": scheduled,
        "scheduled_nontrading": nontrade, "plan_close_status": pay_status, "plan_close": pay,
        "available_status": open_status, "available_open": opened,
        "pay_window_signal": pay_window, "open_window_signal": open_window,
        "pay_carried_to_later_window": pay_window != row["signal"] if pay_window else None,
        "open_carried_to_later_window": open_window != row["signal"] if open_window else None,
    }


def read_events(sources, calendars, expected, closes):
    events, entries = defaultdict(list), {}
    for row in sources.rows(EVENTS):
        key = row["year"], row["date"], row["security_id"]
        label = key_label(key)
        require(key in closes and bool(row["kind"]) and row["trading"] == "1", "events", label, "EVENT_WITHOUT_TRADING_COVERAGE")
        require(expected[key][0] == row["signal"], "events", label, "WRONG_EVENT_WINDOW")
        item_key = (*key, row["kind"])
        insert(entries, item_key, event_record(row, calendars[key[0]], label), "events")
        events[key].append(entries[item_key])
    for key, close in closes.items():
        require(sum(event["rows"] for event in events.get(key, ())) == close.event_rows, "events", key_label(key), "EVENT_COUNT_MISMATCH")
    return {key: tuple(sorted(group, key=lambda event: event["kind"])) for key, group in events.items()}


def load_study(root):
    sources = Sources(root)
    calendars = read_calendars(sources)
    active = read_active(sources, calendars)
    expected = grid(calendars, active)
    closes = read_closes(sources, expected)
    events = read_events(sources, calendars, expected, closes)
    return Study(calendars, active, closes, events), {
        "base_commit": BASE_SHA, "sha256": sources.hashes,
    }


def cutoff_result(status, day, exit_day):
    if status == CONDITIONAL:
        return day <= exit_day
    if status == OUTSIDE:
        return False
    return None


def cash_stages(entitled_events, exit_day):
    if any(event["source_status"] != CONDITIONAL or event["cash_usd"] is None for event in entitled_events):
        return None, None, None
    earned = sum((event["cash_usd"] for event in entitled_events), Fraction(0))
    totals = []
    for status_field, date_field in (("plan_close_status", "plan_close"), ("available_status", "available_open")):
        flags = [cutoff_result(event[status_field], event[date_field], exit_day) for event in entitled_events]
        if None in flags:
            totals.append(None)
        else:
            totals.append(sum((event["cash_usd"] for event, flag in zip(entitled_events, flags) if flag), Fraction(0)))
    return earned, *totals


def value_change(entry, exit_price, cash):
    return None if cash is None else exit_price - entry + cash


def basis_points(change, entry):
    return None if change is None else change * 10_000 / entry


def evaluate_interval(study, year, signal, security, ordinal, entry_idx, exit_idx):
    calendar = study.calendars[year]
    days = calendar.trading[entry_idx:exit_idx + 1]
    entry, exit_day = days[0], days[-1]
    quoted = [study.closes[year, day, security] for day in days]
    price_gaps = [{"date": day, "reason": close.reason} for day, close in zip(days, quoted) if close.status != CONDITIONAL]
    interval_key = {"year": year, "signal": signal, "ordinal": ordinal, "security_id": security}
    events = [event for day in days for event in study.events.get((year, day, security), ())]
    eligible = [event for event in events if event["date"] > entry]
    blocked = [
        {"date": event["date"], "kind": event["kind"], "status": event["source_status"], "reason": event["event_class"]}
        for event in eligible if event["source_status"] != CONDITIONAL
    ]
    accrued, paid, available = cash_stages(eligible, exit_day)
    p0, p1 = (Fraction(close.cents, 100) if close.cents is not None else None for close in (quoted[0], quoted[-1]))
    usable = not price_gaps and accrued is not None
    if usable:
        values = [value_change(p0, p1, cash) for cash in (accrued, paid, available)]
        returns = [basis_points(value, p0) for value in values]
        a_p = basis_points(accrued - paid, p0) if paid is not None else None
        p_f = basis_points(paid - available, p0) if paid is not None and available is not None else None
        a_f = basis_points(accrued - available, p0) if available is not None else None
    else:
        values = returns = [None] * 3
        a_p = p_f = a_f = None

    details = []
    for event in events:
        entitled = event["date"] > entry
        details.append({
            **interval_key, "entry": entry, "exit": exit_day, "event_date": event["date"], "kind": event["kind"],
            "event_class": event["event_class"], "source_status": event["source_status"],
            "eligibility": "INCLUDED" if entitled else "EXCLUDED_ENTRY",
            "cash_usd": event["cash_usd"], "scheduled": event["scheduled"],
            "plan_close_status": event["plan_close_status"], "plan_close": event["plan_close"],
            "available_status": event["available_status"], "available_open": event["available_open"],
            "paid_by_exit": cutoff_result(event["plan_close_status"], event["plan_close"], exit_day) if entitled else None,
            "available_by_exit_open": cutoff_result(event["available_status"], event["available_open"], exit_day) if entitled else None,
        })
    return {
        **interval_key, "entry": entry, "exit": exit_day, "sessions_inclusive": len(days),
        "status": CONDITIONAL if usable else UNKNOWN, "price_status": UNKNOWN if price_gaps else CONDITIONAL,
        "accrual_status": UNKNOWN if accrued is None else CONDITIONAL,
        "payment_status": UNKNOWN if paid is None else CONDITIONAL,
        "availability_status": UNKNOWN if available is None else CONDITIONAL,
        "entry_cents": quoted[0].cents, "exit_cents": quoted[-1].cents,
        "entry_event_rows": sum(event["rows"] for event in events if event["date"] == entry),
        "exit_event_rows": sum(event["rows"] for event in eligible if event["date"] == exit_day),
        "entitled_event_rows": sum(event["rows"] for event in eligible),
        "accrued_usd": accrued, "paid_by_exit_usd": paid, "available_at_exit_open_usd": available,
        "gross_accrued_usd": values[0], "gross_paid_usd": values[1], "gross_available_usd": values[2],
        "return_accrued_bp": returns[0], "return_paid_bp": returns[1], "return_available_bp": returns[2],
        "accrued_minus_paid_bp": a_p, "paid_minus_available_bp": p_f, "accrued_minus_available_bp": a_f,
        "price_gaps": price_gaps, "event_blockers": blocked,
    }, details


def evaluate(study):
    intervals, details = [], []
    for year, calendar in study.calendars.items():
        for i, signal in enumerate(calendar.signals):
            e = bisect_right(calendar.trading, signal)
            if i + 1 == len(calendar.signals):
                intervals.extend({
                    "year": year, "signal": signal, "ordinal": ordinal, "security_id": security,
                    "entry": calendar.trading[e], "exit": None, "status": "NO_HORIZON",
                    "price_gaps": [], "event_blockers": [],
                } for security, ordinal in study.active[year, signal].items())
                continue
            u = bisect_right(calendar.trading, calendar.signals[i + 1])
            for security, ordinal in study.active[year, signal].items():
                row, events = evaluate_interval(study, year, signal, security, ordinal, e, u)
                intervals.append(row)
                details.extend(events)
    return intervals, details


def event_list(study):
    return [event for key in sorted(study.events) for event in study.events[key]]


def statistics(intervals, events, n_daily, n_daily_with_events):
    full = [row for row in intervals if row["status"] != "NO_HORIZON"]
    valid = [row for row in full if row["status"] == CONDITIONAL]
    reported = Counter(event["event_class"] for event in events)
    return {
        "daily_keys": n_daily, "daily_keys_without_event": n_daily - n_daily_with_events,
        "event_rows": len(events),
        "underlying_event_rows": sum(event["rows"] for event in events),
        "event_classes": {key: reported[key] for key in ("POSITIVE_RATE", "ZERO_RATE", "UNKNOWN_RATE", "QUANTITY_CHANGE", "UNSUPPORTED_EVENT")},
        "known_events_scheduled_on_nontrading_day": sum(event["scheduled_nontrading"] is True for event in events),
        "distinct_nontrading_scheduled_dates": len({(event["year"], event["scheduled"]) for event in events if event["scheduled_nontrading"]}),
        "plan_close_outside": sum(event["plan_close_status"] == OUTSIDE for event in events),
        "availability_outside": sum(event["available_status"] == OUTSIDE for event in events),
        "plan_close_inside_availability_outside": sum(
            event["plan_close_status"] == CONDITIONAL and event["available_status"] == OUTSIDE for event in events
        ),
        "plan_close_carried_to_later_window": sum(event["pay_carried_to_later_window"] is True for event in events),
        "opening_carried_to_later_window": sum(event["open_carried_to_later_window"] is True for event in events),
        "full_keys": len(full), "full_signal_pairs": len({(row["year"], row["signal"]) for row in full}),
        "outcome_conditional_keys": len(valid), "outcome_unknown_keys": len(full) - len(valid),
        "unknown_with_priced_boundaries": sum(row["status"] == UNKNOWN and row["entry_cents"] is not None and row["exit_cents"] is not None for row in full),
        "no_horizon_keys": len(intervals) - len(full),
        "valid_keys_accrued_differs_from_paid": sum(row["accrued_minus_paid_bp"] not in (0, None) for row in valid),
        "valid_keys_paid_differs_from_available": sum(row["paid_minus_available_bp"] not in (0, None) for row in valid),
        "valid_keys_accrued_differs_from_available": sum(row["accrued_minus_available_bp"] not in (0, None) for row in valid),
        "keys_with_entry_event": sum(row["entry_event_rows"] > 0 for row in full),
        "keys_with_exit_event": sum(row["exit_event_rows"] > 0 for row in full),
    }


def summarize(study, intervals, details):
    events = event_list(study)
    summary = {
        "scope": "US_DEVELOPMENT_ONE_SHARE_FORECAST_INTERVAL",
        "claim_model": "PLAN_CLOSE",
        "actual_payment_date": UNKNOWN, "actual_payment_amount": UNKNOWN,
        "actual_spendability": UNKNOWN, "real_event_coverage": UNKNOWN,
        "source_stops": [],
        "by_year": {
            year: statistics(
                [row for row in intervals if row["year"] == year], [event for event in events if event["year"] == year],
                sum(key[0] == year for key in study.closes), sum(key[0] == year for key in study.events),
            )
            for year in YEARS
        },
        "total": statistics(intervals, events, len(study.closes), len(study.events)),
        "unknown_intervals": [row for row in intervals if row["status"] == UNKNOWN],
    }
    known = [row for row in intervals if row["status"] == CONDITIONAL]
    examples = {}
    for field in ("accrued_minus_paid_bp", "paid_minus_available_bp"):
        row = next((row for row in known if row[field] not in (0, None)), None)
        attached = [
            event for event in details
            if row is not None and all(event[key] == row[key] for key in ("year", "signal", "security_id"))
        ]
        examples[field] = {"interval": row, "events": attached} if row is not None else None
    examples["nontrading_scheduled"] = next((event for event in events if event["scheduled_nontrading"]), None)
    examples["pay_outside"] = next((event for event in events if event["plan_close_status"] == OUTSIDE), None)
    examples["opening_outside"] = next(
        (event for event in events if event["plan_close_status"] == CONDITIONAL and event["available_status"] == OUTSIDE),
        None,
    )
    by_boundary = Counter((event["year"], event["event_date"], event["security_id"]) for event in details if event["event_date"] in (event["entry"], event["exit"]))
    examples["adjacent_boundary"] = next((
        [event for event in details if (event["year"], event["event_date"], event["security_id"]) == key]
        for key in by_boundary if by_boundary[key] > 1
    ), None)
    summary["examples"] = examples
    return summary


def coverage_rows(study, year):
    for (start, day, security), close in sorted(study.closes.items()):
        if start != year:
            continue
        events = study.events.get((start, day, security), ())
        yield {
            "year": start, "signal": study.calendars[start].day_window[day], "date": day,
            "security_id": security, "source_event_rows": close.event_rows,
            "matched_event_rows": sum(event["rows"] for event in events),
            "event_class": "|".join(event["event_class"] for event in events) or "NO_EVENT",
            "event_source_status": "|".join(event["source_status"] for event in events) or "NO_RECORD",
            "price_status": close.status,
        }


def number(value, digits=4):
    return "UNKNOWN" if value is None else format(Fraction(value), f".{digits}f").replace(".", ",")


def md_row(fields):
    return "| " + " | ".join(map(str, fields)) + " |"


def section(result):
    if result["source_stops"]:
        issue = result["source_stops"][0]
        return (
            "## Права, условная выплата и доступность денег\n\n"
            f"Проверка остановлена на {issue['key']}. Код {issue['reason']}, зависимый результат UNKNOWN\n"
        )

    total, examples = result["total"], result["examples"]
    groups = [*result["by_year"].items(), ("Всего", total)]
    coverage = [
        md_row([
            label, row["daily_keys"], row["daily_keys_without_event"], row["event_classes"]["POSITIVE_RATE"],
            row["event_classes"]["ZERO_RATE"], row["event_classes"]["UNKNOWN_RATE"], row["event_classes"]["QUANTITY_CHANGE"],
        ])
        for label, row in groups
    ]
    timing = [
        md_row([
            label, row["known_events_scheduled_on_nontrading_day"], row["plan_close_carried_to_later_window"],
            row["opening_carried_to_later_window"], row["plan_close_outside"], row["plan_close_inside_availability_outside"],
        ])
        for label, row in groups
    ]
    compare = [
        md_row([
            label, row["full_keys"], row["outcome_conditional_keys"], row["outcome_unknown_keys"], row["no_horizon_keys"],
            row["valid_keys_accrued_differs_from_paid"], row["valid_keys_paid_differs_from_available"],
        ])
        for label, row in groups
    ]
    observed = [examples[field] for field in ("accrued_minus_paid_bp", "paid_minus_available_bp") if examples[field] is not None]
    amounts = [
        md_row([
            row["security_id"], row["entry"], row["exit"], number(Fraction(row["entry_cents"], 100), 2),
            *(number(row[field]) for field in ("accrued_usd", "paid_by_exit_usd", "available_at_exit_open_usd")),
            *(number(row[field]) for field in ("accrued_minus_paid_bp", "paid_minus_available_bp")),
        ])
        for witness in observed for row in [witness["interval"]]
    ]
    first_a, first_p = (witness["interval"] for witness in observed)
    event_a, event_p = (witness["events"][0] for witness in observed)
    weekend = examples["nontrading_scheduled"]
    pay_out = examples["pay_outside"]
    open_out = examples["opening_outside"]
    adjacent = examples["adjacent_boundary"]
    old, new = (
        next(event for event in adjacent if event["eligibility"] == status) for status in ("INCLUDED", "EXCLUDED_ENTRY")
    )
    bad = result["unknown_intervals"][0]
    return "\n".join([
        "## От права на одну акцию до условной доступности денег",
        "",
        "На трех отдельных американских стартах разработки 2019-2021 используются 36 сигналов по 16 исходных бумаг. "
        "Состав фиксируется на сигнале, в том числе для выпусков, выбывающих к следующему сигналу. "
        "Из полного календаря проверяется каждая торговая дата от первого закрытия после текущего сигнала "
        "до первого закрытия после следующего сигнала включительно",
        "",
        "### Покрытие календаря и событий",
        "",
        "На каждом дневном ключе сверено число исходных записей события и подтверждено наличие календарной строки торговой сессии. "
        "Отсутствие записи при полном покрытии означает отсутствие зарегистрированного события в модели. "
        "Нулевая ставка, неизвестная ставка и изменение количества ведутся отдельными состояниями",
        "",
        "| Старт | Дневные ключи | Без записи | Положительная ставка | Нулевая ставка | Неизвестная ставка | Изменение количества |",
        "|---|---:|---:|---:|---:|---:|---:|",
        *coverage,
        "",
        "Условное погашение PLAN_CLOSE происходит после торгов первой торговой сессии не ранее планового срока. "
        "Расчетная доступность наступает на первом торговом открытии строго позже погашения. "
        "По этим датам рассчитывается условная доступность на одну акцию",
        "",
        "| Старт | События с неторговым сроком | Погашение перенесено в другое окно | Открытие перенесено в другое окно | Погашение OUTSIDE | Погашение внутри, открытие OUTSIDE |",
        "|---|---:|---:|---:|---:|---:|",
        *timing,
        "",
        f"Например, у {weekend['security_id']} срок {weekend['scheduled']} приходится на неторговый день. "
        f"Право возникло в окне сигнала {weekend['signal']}, а погашение относится к закрытию "
        f"{weekend['plan_close']} в окне {weekend['pay_window_signal']}. "
        f"Доступность по модели наступает на открытии {weekend['available_open']}. "
        f"У {pay_out['security_id']} от {pay_out['date']} сам срок помечен OUTSIDE. "
        f"По {open_out['security_id']} право от {open_out['date']} условно погашается {open_out['plan_close']}, "
        "но открытие для использования денег уже OUTSIDE. Между стартами переносов нет",
        "",
        "### Разница между начислением, выплатой и доступностью",
        "",
        "Пусть $e$ и $u$ - закрытия входа и выхода, $a_j$ - валовая ставка на одну акцию, "
        "$d_j$ - дата права до торгов, $p_j$ - расчетное закрытие погашения, $o_j$ - следующее торговое открытие. "
        "Для акции, купленной на $e$ и удержанной до сделки на $u$, считаем",
        "",
        r"$$A=\sum_{e<d_j\le u} a_j,\qquad P=\sum_{e<d_j\le u,\ p_j\le u} a_j,"
        r"\qquad F=\sum_{e<d_j\le u,\ o_j\le u} a_j.$$",
        "",
        r"Суммы $A$, $P$ и $F$ заданы в USD на акцию. Валовой исход по начислению равен "
        r"$Y_A=(C_u-C_e+A)/C_e$. При замене прав погашениями разница $Y_A-Y_P$ составляет "
        r"$10\,000(A-P)/C_e$ б.п. от цены входа $C_e$. Разрыв между погашением и возможностью использовать "
        r"сумму к открытию выхода равен $10\,000(P-F)/C_e$ б.п. Дневные цены берутся из той версии окна, "
        "которой принадлежит дата. Неизвестное условие зависимого события оставляет денежный итог UNKNOWN",
        "",
        "| Старт | Полные ключи | Условный исход | UNKNOWN | NO_HORIZON | Начисление отличается от погашения | Погашение отличается от доступности |",
        "|---|---:|---:|---:|---:|---:|---:|",
        *compare,
        "",
        f"У всех {total['unknown_with_priced_boundaries']} неизвестных ключей есть цены входа и выхода. "
        f"Например, по {bad['security_id']} на {bad['price_gaps'][0]['date']} отсутствует допустимая внутренняя "
        "цена и неизвестна ставка права. Такие строки не включены в сравнение денежных стадий. "
        f"Последние {total['no_horizon_keys']} ключей относятся к последнему сигналу каждого старта, "
        "для них выхода следующего прогноза в пределах старта нет",
        "",
        "Первые примеры двух расхождений в порядке сигнала и выпуска. Суммы в USD на одну акцию, поправки в б.п. от цены входа",
        "",
        "| Выпуск | Вход | Выход | Цена входа, USD | Начислено | Погашено к выходу | Доступно к открытию выхода | A-P, б.п. | P-F, б.п. |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|",
        *amounts,
        "",
        f"У {first_a['security_id']} право от {event_a['event_date']} на {number(event_a['cash_usd'], 3)} USD "
        f"входит в стоимость на {first_a['exit']}. Плановое погашение {event_a['plan_close']} позже выхода. "
        f"У {first_p['security_id']} право от {event_p['event_date']} погашается условно на закрытии выхода "
        f"{first_p['exit']}. Открытие {event_p['available_open']} наступает позже, поэтому эта сумма не финансирует "
        "покупку в день выхода даже в условной модели",
        "",
        f"На общей границе {old['event_date']} право {old['security_id']} на {number(old['cash_usd'])} USD относится "
        f"к старой условной акции по сигналу {old['signal']}, поскольку она уже удерживалась до сделки. "
        f"Для новой условной акции по сигналу {new['signal']} это день входа, и право в ее исход не включается",
        "",
        "Суммы характеризуют валовой исход одной условной акции. Реальные выплаты, полнота событий и фактическая "
        "расходуемость UNKNOWN. Для их проверки нужны первичные условия события и подтвержденные время зачисления "
        "и свободный остаток на конкретном счете перед подачей",
        "",
    ])


KEY_FIELDS = ("year", "signal", "ordinal", "security_id")
INTERVAL_FIELDS = KEY_FIELDS + (
    "entry", "exit", "sessions_inclusive", "status", "price_status", "accrual_status", "payment_status", "availability_status",
    "entry_cents", "exit_cents", "entry_event_rows", "exit_event_rows", "entitled_event_rows",
    "accrued_usd", "paid_by_exit_usd", "available_at_exit_open_usd",
    "gross_accrued_usd", "gross_paid_usd", "gross_available_usd", "return_accrued_bp", "return_paid_bp", "return_available_bp",
    "accrued_minus_paid_bp", "paid_minus_available_bp", "accrued_minus_available_bp", "price_gaps", "event_blockers",
)
EVENT_FIELDS = (
    "year", "signal", "date", "security_id", "kind", "source_status", "event_class", "cash_usd", "rows", "scheduled",
    "scheduled_nontrading", "plan_close_status", "plan_close", "available_status", "available_open",
    "pay_window_signal", "open_window_signal", "pay_carried_to_later_window", "open_carried_to_later_window",
)
DETAIL_FIELDS = KEY_FIELDS + (
    "entry", "exit", "event_date", "kind", "event_class", "source_status", "eligibility", "cash_usd", "scheduled",
    "plan_close_status", "plan_close", "available_status", "available_open", "paid_by_exit", "available_by_exit_open",
)
COVERAGE_FIELDS = (
    "year", "signal", "date", "security_id", "source_event_rows", "matched_event_rows",
    "event_class", "event_source_status", "price_status",
)


def flattened_intervals(intervals):
    for row in intervals:
        yield {
            **row, "price_gaps": "|".join(f"{gap['date']}:{gap['reason']}" for gap in row["price_gaps"]),
            "event_blockers": "|".join(f"{gap['date']}:{gap['kind']}:{gap['reason']}" for gap in row["event_blockers"]),
        }


def write_csv(path, rows, fields):
    with path.open("w", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def encode_fraction(value):
    if isinstance(value, Fraction):
        return str(value)
    raise TypeError(type(value).__name__)


def write_json(path, value):
    body = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True, default=encode_fraction)
    path.write_text(body + "\n", encoding="utf-8", newline="\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    versions = {"base_commit": BASE_SHA, "sha256": {}}
    try:
        study, versions = load_study(args.root)
        intervals, details = evaluate(study)
        result = summarize(study, intervals, details)
    except SourceStop as exc:
        study, intervals, details = None, [], []
        result = {"source_stops": [exc.issue], "status": "STOP", "dependent_status": UNKNOWN, "actual_spendability": UNKNOWN}

    args.output.mkdir(parents=True, exist_ok=False)
    write_json(args.output / "input_versions.json", versions)
    write_json(args.output / "summary.json", result)
    write_csv(args.output / "intervals.csv", flattened_intervals(intervals), INTERVAL_FIELDS)
    write_csv(args.output / "interval_events.csv", details, DETAIL_FIELDS)
    write_csv(args.output / "events.csv", event_list(study) if study is not None else [], EVENT_FIELDS)
    for year in YEARS:
        write_csv(args.output / f"coverage_{year}.csv", coverage_rows(study, year) if study is not None else [], COVERAGE_FIELDS)
    (args.output / "section.md").write_text(section(result), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
