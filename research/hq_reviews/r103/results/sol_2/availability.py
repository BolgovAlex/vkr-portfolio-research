"""Доступность на сигнале и календарь для отдельного показа"""

from collections import Counter, defaultdict
import csv
from dataclasses import dataclass
from datetime import date
import gzip


HORIZONS = (25, 35, 40, 50)
WIDTH = 16


@dataclass(frozen=True)
class Calendar:
    signal: str
    intervals: int | None
    first253: str | None
    full_mask: bool | None


@dataclass(frozen=True)
class Snapshot:
    rows: int | None
    p: dict
    status: str
    reason: str | None = None
    keys: frozenset = frozenset()


@dataclass(frozen=True)
class History:
    month_end: str | None
    supported: frozenset
    status: str
    reason: str | None = None


def require(condition, key):
    if not condition:
        raise ValueError(f"STOP {key}")


def shift(month, delta):
    y, m = map(int, month.split("-"))
    require(month == f"{y:04d}-{m:02d}" and 1 <= m <= 12, month)
    y, m = divmod(y*12+m-1+delta, 12)
    return f"{y:04d}-{m+1:02d}"


def as_date(text):
    require(date.fromisoformat(text).isoformat() == text, text)
    return text


def number(text):
    if text == "":
        return None
    n = int(text)
    require(n >= 0, text)
    return n


def flag(text):
    require(text in ("0", "1", ""), text)
    return None if text == "" else text == "1"


def rows(path):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8", newline="") as stream:
        yield from csv.DictReader(stream)


def calendar_index(records):
    result = {}
    for row in records:
        signal = as_date(row["signal"])
        month = signal[:7]
        require(month not in result, (month, "calendar/duplicate"))
        begin = as_date(row["first253"]) if row["first253"] else None
        require(begin is None or begin <= signal, (month, "calendar/first253"))
        result[month] = Calendar(signal, number(row["intervals"]), begin, flag(row["mask1990"]))
    for previous, following in zip(sorted(result), sorted(result)[1:]):
        require(shift(previous, 1) == following, (previous, following, "calendar/gap"))
    return result


def snapshots(records, calendar, through):
    """Индекс P до даты включительно. У более поздних строк читается только дата"""
    seen, p, problems = defaultdict(set), defaultdict(dict), {}
    for row in records:
        signal = row["signal"]
        if signal > through:
            continue
        as_date(signal)
        current = calendar.get(signal[:7])
        require(current is not None and current.signal == signal, (signal, "series/calendar"))
        series, spell = row["series"], row["spell"]
        if not series or not spell:
            problems[signal] = ("STOP", "SERIES_KEY_UNKNOWN")
            continue
        if series in seen[signal]:
            problems[signal] = ("STOP", "SERIES_DUPLICATE")
            continue
        seen[signal].add(series)
        depth, conflict = number(row["history_adj"]), flag(row["conflict"])
        require(depth is None or depth <= 253, (signal, series, "history_adj"))
        if depth is None or conflict is None:
            problems.setdefault(signal, ("UNKNOWN", "P_INPUT_MISSING"))
        elif depth == 253 and not conflict:
            p[signal][series] = spell
    result = {}
    for item in calendar.values():
        day = item.signal
        if day > through:
            continue
        n = len(seen[day])
        if day in problems:
            status, reason = problems[day]
        elif item.intervals is None or n != item.intervals:
            status, reason = "UNKNOWN", "MEMBERSHIP_MISSING_OR_INCOMPLETE"
        else:
            status, reason = "OK", None
        result[day] = Snapshot(n if n or item.intervals == 0 else None, p[day], status, reason, frozenset(seen[day]))
    return result


def time_pair(row, calendar):
    signal, first, end = row["signal"], row["next_session"], row["month_end"]
    current, following = calendar.get(signal[:7]), calendar.get(shift(signal[:7], 1))
    if not (current and following and signal == current.signal and first and end and first[:7] == end[:7]):
        return None
    try:
        valid = signal < as_date(first) <= as_date(end) == following.signal
    except ValueError:
        return None
    return (first, end) if valid else None


def calendar_schedule(records, calendar):
    """Только календарные поля для экрана, вне расчета готовности"""
    timing, bad = defaultdict(set), set()
    for row in records:
        signal = row["signal"]
        pair = time_pair(row, calendar)
        if pair is None:
            bad.add(signal)
        else:
            timing[signal].add(pair)
    return {signal: next(iter(dates)) for signal, dates in timing.items()
            if len(dates) == 1 and signal not in bad}


def completed_history(records, calendar, frozen, through):
    """Читать только исторические концы, предшествующие заданному сигналу"""
    latest = shift(through[:7], -2)
    timing, known, seen, errors = defaultdict(set), defaultdict(set), defaultdict(set), {}
    unknown_flags = set()
    for row in records:
        signal = row["signal"]
        if signal[:7] > latest:
            continue
        pair = time_pair(row, calendar)
        if pair is None:
            errors[signal] = "AFTER_DATE_CONFLICT"
            continue
        end = pair[1]
        if end >= through:
            continue
        timing[signal].add(end)
        key = row["series"]
        if key in seen[signal]:
            errors[signal] = "AFTER_DUPLICATE"
            continue
        seen[signal].add(key)
        snap = frozen.get(signal)
        if snap is None or snap.status != "OK":
            continue
        if key not in snap.keys:
            errors[signal] = "AFTER_WITHOUT_SIGNAL_KEY"
            continue
        spell = snap.p.get(key)
        if spell is not None:
            adj, member = flag(row["adj_end"]), flag(row["member_end"])
            if adj and member:
                known[signal].add((key, spell))
            elif False not in (adj, member):
                unknown_flags.add(signal)
    histories = {}
    for signal in timing.keys() | errors.keys():
        ends = timing[signal]
        if len(ends) != 1 or signal in errors:
            histories[signal] = History(None, frozenset(), "STOP", errors.get(signal, "AFTER_AMBIGUOUS"))
            continue
        end = next(iter(ends))
        snap = frozen.get(signal)
        if snap is None or snap.status != "OK" or seen[signal] != snap.keys or signal in unknown_flags:
            histories[signal] = History(end, frozenset(), "UNKNOWN", "HISTORY_ENDS_MISSING")
        else:
            histories[signal] = History(end, frozenset(known[signal]), "OK")
    return histories


def threshold(n):
    return int(n >= WIDTH) if n is not None else None


def nested_mask(calendar, month):
    items = [calendar.get(shift(month, d)) for d in range(-61, 1)]
    if any(item is not None and item.full_mask is False for item in items):
        return False
    return True if all(item is not None and item.full_mask is True for item in items) else None


def readiness(signal, calendar, frozen, histories):
    """Использовать признаки на сигнале и исходы строго завершенного прошлого"""
    month = signal[:7]
    item = calendar.get(month)
    require(item is not None and item.signal == signal, (signal, "signal/calendar"))
    current = frozen.get(signal)
    rows_n = current.rows if current is not None else None
    p = len(current.p) if current is not None and current.status == "OK" else None
    p_reason = current.reason if current is not None else "CURRENT_SNAPSHOT_MISSING"
    before = [calendar.get(shift(month, d)) for d in range(-61, -1)]
    first_missing, reason, history_status = None, None, "UNKNOWN"
    h60 = None
    if p is not None:
        candidates = set(current.p.items())
        for distance, previous in zip(range(-61, -1), before, strict=True):
            snapshot = frozen.get(previous.signal) if previous is not None else None
            if snapshot is None or snapshot.status != "OK":
                first_missing = shift(month, distance)
                reason = "PAST_MEMBERSHIP_MISSING"
                if snapshot is not None and snapshot.status == "STOP":
                    reason, history_status = snapshot.reason, "STOP"
                break
            past = histories.get(previous.signal)
            if past is None or past.status != "OK":
                first_missing = shift(month, distance)
                reason = past.reason if past is not None else "HISTORY_ENDS_MISSING"
                history_status = past.status if past is not None else "UNKNOWN"
                break
            if not past.month_end or past.month_end >= signal:
                first_missing, reason = shift(month, distance), "END_NOT_BEFORE_SIGNAL"
                break
            candidates.intersection_update(past.supported)
        else:
            h60 = len(candidates)
            history_status = "OK"
    else:
        reason = "CURRENT_P_UNKNOWN"
        if current is not None and current.status == "STOP":
            history_status = "STOP"
    mask = nested_mask(calendar, month)
    ready_p, ready_h60 = threshold(p), threshold(h60)
    ready_mask = ready_h60 if mask else (0 if mask is False else None)
    if p_reason is None and ready_p == 0:
        p_reason = "P_BELOW_16"
    if reason is None and ready_h60 == 0:
        reason = "H60_BELOW_16"
    mask_reason = "OUTSIDE_FULL_MASK" if mask is False else (
        "MASK_UNKNOWN" if mask is None else reason)
    return dict(signal=signal, return_month=shift(month,1), rows=rows_n, p=p, h60=h60,
                ready_p=ready_p, ready_h60=ready_h60, ready_mask=ready_mask,
                full_mask=int(mask) if mask is not None else None,
                p_status=current.status if current is not None else "UNKNOWN", h60_status=history_status,
                reason_p=p_reason, reason_h60=reason, reason_mask=mask_reason,
                first_missing_history_month=first_missing, required_history_first=shift(month,-61),
                required_history_last=shift(month,-2), trading_status="STOP")


def span(table, mode):
    best = []
    streak = []
    valid = [row for row in table if row[mode] == 1]
    first = valid[0]["signal"] if valid else None
    before = [r["signal"] for r in table if first is None or r["signal"] < first]
    for row in valid:
        if streak and row["return_month"] != shift(streak[-1]["return_month"],1):
            streak = []
        streak.append(row)
        if len(streak) > len(best):
            best = streak.copy()
    years = Counter(r["return_month"][:4] for r in valid)
    return dict(ready=len(valid), first_ready=first,
                first_gap=next((r["signal"] for r in table if r[mode] != 1),None),
                last_before_first=before[-1] if before else None,
                unknown=sum(r[mode] is None for r in table), longest=len(best),
                range_first=best[0]["signal"] if best else None, range_last=best[-1]["signal"] if best else None,
                full_years=sum(n == 12 for n in years.values()))
