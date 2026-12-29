"""Датированный снимок признаков и независимая диагностика после сигнала"""

from collections import Counter, defaultdict
import csv
from dataclasses import dataclass
from datetime import date
import gzip


HISTORY = ("history_close", "history_adj", "history_bars")
GROUPS = ("mom21_group", "mom252_group", "vol63_group")
SAMPLES = ("1996-12", "2020-01", "2021-11")


@dataclass(frozen=True)
class Key:
    signal: str
    series: str
    spell: str
    history_close: int | None
    history_adj: int | None
    history_bars: int | None
    sources253: int | None
    conflict: int | None
    mom21_group: int | None
    mom252_group: int | None
    vol63_group: int | None

    @property
    def p_status(self):
        if self.conflict == 1:
            return "STOP"
        if self.history_adj is None or self.conflict is None:
            return "UNKNOWN"
        return "P" if self.history_adj == 253 else "INSUFFICIENT_HISTORY"

    @property
    def reasons(self):
        issues = ["ISSUE_IDENTITY_UNCONFIRMED", "ASOF_VERSION_UNCONFIRMED"]
        if self.p_status != "P":
            issues.append("SOURCE_CONFLICT" if self.conflict == 1 else self.p_status)
        if self.sources253 is None:
            issues.append("SOURCE_COUNT_UNKNOWN")
        elif self.sources253 > 1:
            issues.append("MULTIPLE_SOURCES")
        if any(getattr(self, name) is None for name in GROUPS):
            issues.append("GROUP_MISSING")
        return tuple(issues)

    @property
    def order_allowed(self):
        # В проекции нет датированного свидетельства об идентичности выпуска
        return False


@dataclass(frozen=True)
class Snapshot:
    signal: str
    status: str
    reason: str | None
    rows: int | None
    keys: tuple[Key, ...]


def fail(condition, key):
    if not condition:
        raise ValueError(f"{key} - нарушен формат проекции")


def iso(value):
    fail(date.fromisoformat(value).isoformat() == value, value)
    return value


def optional(row, name, admissible):
    text = row[name]
    if text == "":
        return None
    value = int(text)
    fail(value in admissible, (name, value))
    return value


def key_row(row):
    fields = {name: optional(row, name, range(254)) for name in HISTORY}
    fields.update({name: optional(row, name, range(1, 6)) for name in GROUPS})
    fields.update(sources253=optional(row, "sources253", range(254)), conflict=optional(row, "conflict", (0, 1)))
    fail(bool(row["series"]) and bool(row["spell"]), "series/spell")
    return Key(row["signal"], row["series"], row["spell"], **fields)


def as_of(signal, rows, expected=None):
    """Точный срез одной даты. Внешние даты читаются только как ключ отбора"""
    iso(signal)
    current = {}
    for row in rows:
        if row["signal"] != signal:
            continue
        if row["series"] in current:
            return Snapshot(signal, "STOP", "DUPLICATE_SERIES", None, ())
        key = key_row(row)
        current[key.series] = key
    if not current and expected != 0:
        return Snapshot(signal, "UNKNOWN", "SNAPSHOT_MISSING", None, ())
    if expected is not None and len(current) != expected:
        return Snapshot(signal, "UNKNOWN", "COUNT_UNCONFIRMED", len(current), tuple(current.values()))
    return Snapshot(signal, "OK", None, len(current), tuple(current.values()))


def for_orders(snapshot):
    """Торговый контур получает только допущенные ключи, в этой версии набор пуст"""
    return tuple(key for key in snapshot.keys if key.order_allowed) if snapshot.status == "OK" else ()


def read_rows(path):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8", newline="") as stream:
        yield from csv.DictReader(stream)


def calendar(path):
    result = {}
    for row in read_rows(path):
        signal = iso(row["signal"])
        month = signal[:7]
        fail(month not in result, (month, "calendar/duplicate"))
        result[month] = (signal, optional(row, "intervals", range(100_000)))
    return result


def frozen_views(cal, rows):
    groups = defaultdict(list)
    dates = {signal for signal, _ in cal.values()}
    for row in rows:
        fail(row["signal"] in dates, (row["signal"], "calendar"))
        groups[row["signal"]].append(row)
    return {signal: as_of(signal, groups[signal], count) for signal, count in cal.values()}


def after_index(views, rows):
    """Только для уже сформированных снимков, с отказом зависимой даты"""
    groups, bad = defaultdict(dict), {}
    keys = {signal: {r.series for r in view.keys} for signal, view in views.items()}
    for row in rows:
        signal, series = iso(row["signal"]), row["series"]
        if signal not in keys:
            fail(False, (signal, "after/calendar"))
        if views[signal].status == "STOP":
            continue
        if series not in keys[signal]:
            bad[signal] = "AFTER_WITHOUT_SIGNAL_KEY"
            continue
        if series in groups[signal]:
            bad[signal] = "AFTER_DUPLICATE"
            continue
        groups[signal][series] = row
    return groups, bad


def after_metrics(snapshot, rows, bad, expected_end):
    p_keys = [row for row in snapshot.keys if row.p_status == "P"]
    counts = dict(confirmed_next=None, unknown_next=None, missing_next=len(p_keys) if snapshot.rows is not None else None,
                  next_session=None, after_month_end=None, after_status="UNKNOWN", after_reason=bad)
    if bad or snapshot.status == "STOP":
        return dict(counts, after_status="STOP", after_reason=bad or snapshot.reason)
    if expected_end is None or not rows:
        return dict(counts, after_reason="AFTER_NOT_GIVEN")
    dates, flags = set(), Counter()
    for key in snapshot.keys:
        row = rows.get(key.series)
        next_session, month_end = (row["next_session"], row["month_end"]) if row else ("", "")
        if row and next_session and month_end:
            try:
                valid = snapshot.signal < iso(next_session) <= iso(month_end) == expected_end
            except ValueError:
                valid = False
            if not valid or next_session[:7] != month_end[:7]:
                return dict(counts, after_status="STOP", after_reason="AFTER_DATE_CONFLICT")
            dates.add((next_session, month_end))
        if key.p_status == "P":
            observed = optional(row, "close_next", (0, 1)) if row and next_session and month_end else None
            flags[observed] += 1
    if len(dates) > 1:
        return dict(counts, after_status="STOP", after_reason="AFTER_DATE_AMBIGUITY")
    dt, end = next(iter(dates), (None, None))
    return dict(confirmed_next=flags[1], unknown_next=flags[0], missing_next=flags[None],
                next_session=dt, after_month_end=end,
                after_status="UNKNOWN" if flags[None] or not dates or snapshot.status != "OK" else "OK",
                after_reason="AFTER_EVIDENCE_INCOMPLETE" if flags[None] or not dates else None)
