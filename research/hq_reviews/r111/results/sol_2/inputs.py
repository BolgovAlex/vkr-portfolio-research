"""Чтение четырех закрепленных проекций R111."""

import csv
from datetime import date, datetime, timezone
import gzip


CALENDAR_FIELDS = ("t", "month", "return_month", "signal", "cutoff", "status",
                   "price7", "price2", "market", "full", "overlap")
POOL_FIELDS = ("t", "status", "price7", "price2", "market", "full", "overlap")
FEATURE_FIELDS = ("t", "key", "rank", "price7", "price2", "bars2", "cfo")
TIMING_FIELDS = ("s", "key", "end", "available")
MEMBER_FIELDS = ("t", "group", "slot", "key")
FIRST, LAST = 300, 599


def _rows(path, fields):
    opener = gzip.open if path.suffix == ".gz" else open
    try:
        with opener(path, "rt", encoding="utf-8", newline="") as stream:
            reader = csv.DictReader(stream)
            if tuple(reader.fieldnames or ()) != fields:
                raise ValueError(f"STOP {path.name}/fields")
            yield from reader
    except FileNotFoundError as error:
        raise ValueError(f"UNKNOWN {path.name}") from error


def _integer(raw, location):
    if raw is None or not raw.isascii() or not raw.isdecimal():
        raise ValueError(f"STOP {location}")
    return int(raw)


def _timestamp(raw):
    value = datetime.fromisoformat(raw)
    if value.utcoffset() is None:
        raise ValueError("STOP timestamp requires timezone")
    return value.astimezone(timezone.utc)


def _signal(raw):
    return date.fromisoformat(raw)


def _shape(row, location):
    if None in row or any(value is None for value in row.values()):
        raise ValueError(f"STOP {location}/fields")


def calendar(path, through=LAST, expected=False):
    result = {}
    for row in _rows(path, CALENDAR_FIELDS):
        t = _integer(row["t"], "calendar/t")
        if t > through:
            continue
        _shape(row, f"calendar/{t}")
        if t in result or not FIRST <= t <= LAST:
            raise ValueError(f"STOP calendar/{t}/key")
        signal = _signal(row["signal"]) if row["signal"] else None
        cutoff = _timestamp(row["cutoff"]) if row["cutoff"] else None
        if (signal is None) != (cutoff is None):
            raise ValueError(f"STOP calendar/{t}/time")
        cell = dict(t=t, month=row["month"], return_month=row["return_month"], signal=signal, cutoff=cutoff)
        if expected:
            cell["expected"] = dict(t=t, status=row["status"], **{
                field: _integer(row[field], f"calendar/{t}/{field}") if row[field] else None
                for field in POOL_FIELDS[2:]
            })
        result[t] = cell
    missing = next((t for t in range(FIRST, through + 1) if t not in result), None)
    if missing is not None:
        raise ValueError(f"UNKNOWN calendar/{missing}")
    return result


def features(path, months=None):
    result = {}
    for row in _rows(path, FEATURE_FIELDS):
        t = _integer(row["t"], "features/t")
        if months is not None and t not in months:
            continue
        key = row["key"]
        label = f"features/{t}/{key}"
        _shape(row, label)
        month = result.setdefault(t, {})
        if not key or key in month or not FIRST <= t <= LAST:
            raise ValueError(f"STOP {label}/key")
        fields = {field: _integer(row[field], f"{label}/{field}") for field in FEATURE_FIELDS[2:]}
        if any(fields[field] not in (0, 1) for field in FEATURE_FIELDS[3:]):
            raise ValueError(f"STOP {label}/flag")
        month[key] = fields
    return result


def timing(path, dates, months=None, cutoff=None):
    result = {}
    for row in _rows(path, TIMING_FIELDS):
        s = _integer(row["s"], "timing/s")
        if months is not None and s not in months:
            continue
        _shape(row, f"timing/{s}")
        available = _timestamp(row["available"])
        if cutoff is not None and available >= cutoff:
            continue
        key = row["key"]
        identity = (s, key)
        label = f"timing/{s}/{key}"
        if not key or identity in result or s not in dates:
            raise ValueError(f"STOP {label}/key")
        end = _signal(row["end"])
        following = dates.get(s + 1)
        if following is None or following["signal"] is None:
            raise ValueError(f"UNKNOWN {label}/next_signal")
        if end != following["signal"] or available.date() < end:
            raise ValueError(f"STOP {label}/end")
        result[identity] = available
    return result


def members(path):
    result = {}
    for row in _rows(path, MEMBER_FIELDS):
        t = _integer(row["t"], "members/t")
        _shape(row, f"members/{t}")
        group = row["group"]
        slot = _integer(row["slot"], f"members/{t}/{group}/slot")
        location = (t, group, slot)
        if not FIRST <= t <= LAST or group not in ("FIRST", "LAST") or not 0 <= slot < 16:
            raise ValueError(f"STOP members/{location}/key")
        if location in result or not row["key"]:
            raise ValueError(f"STOP members/{location}/duplicate")
        result[location] = row["key"]
    return result
