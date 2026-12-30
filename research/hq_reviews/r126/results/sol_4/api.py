"""Месячный исход отдельной архивной версии на точном интервале XNYS."""

from collections import defaultdict
from datetime import date
from math import isfinite

SOURCES = ("kibot", "yahoo")
HISTORY = 253


def _day(text, origin):
    if not isinstance(text, str):
        raise ValueError(f"{origin}: нужна строка даты ISO")
    try:
        day = date.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"{origin}: некорректная дата") from exc
    if day.isoformat() != text:
        raise ValueError(f"{origin}: некорректная дата ISO")
    return day


def _rows(frame, name):
    rows = frame.get(name)
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError(f"{name}: ожидается список словарей")
    return rows


def _ticker(row, origin):
    ticker = row.get("ticker")
    if not isinstance(ticker, str) or not ticker:
        raise ValueError(f"{origin}: отсутствует точная архивная метка")
    return ticker


def _calendar(start, end, sessions):
    s, e = _day(start, "previous.day"), _day(end, "current.day")
    if 12 * (e.year - s.year) + e.month - s.month != 1:
        raise ValueError("frames: ожидались соседние месячные закрытия")
    if not isinstance(sessions, (list, tuple)) or len(sessions) < HISTORY or sessions[-1] != end:
        raise ValueError("sessions: нужен календарный префикс 253 и более сессий до current")
    for day in sessions:
        _day(day, "sessions")
    if any(a >= b for a, b in zip(sessions, sessions[1:])):
        raise ValueError("sessions: повтор или нарушен порядок")
    recent = sessions[-HISTORY:]
    if start not in recent:
        raise ValueError("sessions: previous не входит в окно текущего закрытия")
    offset = recent.index(start)
    if recent[offset + 1][:7] != end[:7]:
        raise ValueError("sessions: previous не является последней сессией месяца")
    return recent[0], offset


def _membership(frame):
    members = {}
    for row in _rows(frame, "base"):
        ticker = _ticker(row, "base")
        observed = row.get("observed")
        if row.get("day") != frame["day"] or ticker in members or type(observed) is not bool:
            raise ValueError(f"base: чужая дата, повтор ключа или признак {frame['day']}")
        members[ticker] = observed
    return members


def _identities(frame, members):
    found = defaultdict(set)
    owners = defaultdict(set)
    for row in _rows(frame, "extra"):
        ticker = _ticker(row, "extra")
        if ticker not in members or row.get("day") != frame["day"] or "id" not in row:
            raise ValueError(f"extra: чужой ключ или отсутствует идентификатор {frame['day']}")
        key = row["id"]
        if key is not None:
            if not isinstance(key, str) or not key:
                raise ValueError("extra: некорректный PERMNO")
            found[ticker].add(key)
            owners[key].add(ticker)
    shared = {
        ticker for tickers in owners.values() if len(tickers) > 1
        for ticker in tickers
    }
    return found, shared


def _event_tickers(previous, current):
    affected = set()
    for frame in (previous, current):
        for row in _rows(frame, "events"):
            ticker = _ticker(row, "events")
            day = row.get("day")
            _day(day, "events.day")
            if day > frame["day"]:
                raise ValueError("events: событие позже даты своего среза")
            if previous["day"] <= day <= current["day"]:
                affected.add(ticker)
    return affected


def _price_windows(frame, members, first_session):
    windows = defaultdict(list)
    for row in _rows(frame, "prices"):
        ticker = _ticker(row, "prices")
        source = row.get("source")
        if ticker not in members or source not in SOURCES:
            raise ValueError("prices: чужой ключ или поставщик")
        if any(key not in row for key in ("permno", "first_session", "bars", "agrees", "count")):
            raise ValueError("prices: неполная структура окна")
        if not isinstance(row["permno"], str) or not row["permno"]:
            raise ValueError("prices: некорректный PERMNO")
        if row["first_session"] != first_session:
            raise ValueError("prices.first_session: окно не выровнено с XNYS")
        if not isinstance(row["bars"], list) or len(row["bars"]) != HISTORY:
            raise ValueError("prices.bars: ожидались 253 позиции XNYS")
        if type(row["count"]) is not int or not 0 <= row["count"] <= HISTORY:
            raise ValueError("prices.count: недопустимое число положительных пар")
        if row["agrees"] is not None and type(row["agrees"]) is not bool:
            raise ValueError("prices.agrees: требуется логический признак")
        windows[ticker, source].append(row)
    return windows


def _unknown(reason):
    return {"value": None, "reason": reason}


def _positive(value):
    try:
        return type(value) in (int, float) and value > 0 and isfinite(value)
    except OverflowError:
        return False


def _estimate(rows, identity, offset):
    if not rows:
        return _unknown("NO_SOURCE_WINDOW")
    if len(rows) > 1:
        return _unknown("MULTIPLE_CANDIDATES")
    row = rows[0]
    if row["permno"] != identity:
        return _unknown("WINDOW_PERMNO_MISMATCH")
    if row["count"] != HISTORY:
        return _unknown("INCOMPLETE_253")
    if row["agrees"] is not True:
        return _unknown("NO_S03_AGREEMENT")
    period = row["bars"][offset:]
    for bar in period:
        if bar is None:
            return _unknown("MISSING_INTERVAL_PRICE")
        if not isinstance(bar, (list, tuple)) or len(bar) != 2:
            raise ValueError("prices.bars: ожидались close и adjusted на сессию")
        if not all(_positive(value) for value in bar):
            return _unknown("INVALID_INTERVAL_PRICE")
    ratio = period[-1][1] / period[0][1]
    if not _positive(ratio):
        return _unknown("INVALID_RATIO")
    return {"value": ratio - 1.0, "reason": "OK"}


def _shared_reason(ticker, starts, ends, affected, start_ids, end_ids):
    if not starts[ticker]:
        return "START_NO_CLOSE"
    if ticker not in ends:
        return "END_OUTSIDE"
    if not ends[ticker]:
        return "END_NO_CLOSE"
    if ticker in affected:
        return "EVENT_CROSSING"
    if not end_ids:
        return "NO_END_PERMNO"
    if len(end_ids) > 1:
        return "AMBIGUOUS_END_PERMNO"
    if start_ids - end_ids:
        return "CONFLICTING_START_PERMNO"
    return None


def changes(previous, current, sessions):
    """Вернуть по метке старта раздельные ответы Kibot и Yahoo."""
    if not isinstance(previous, dict) or not isinstance(current, dict):
        raise ValueError("frames: ожидаются два словаря срезов")
    first_session, offset = _calendar(previous.get("day"), current.get("day"), sessions)
    starts, ends = _membership(previous), _membership(current)
    ids_at_start, shared_at_start = _identities(previous, starts)
    ids_at_end, shared_at_end = _identities(current, ends)
    shared = shared_at_start | shared_at_end
    affected = _event_tickers(previous, current)
    windows = _price_windows(current, ends, first_session)
    result = {}
    for ticker in sorted(starts):
        end_ids = ids_at_end[ticker]
        if ticker in shared:
            reason = "SHARED_ID"
        else:
            reason = _shared_reason(ticker, starts, ends, affected, ids_at_start[ticker], end_ids)
        if reason is not None:
            result[ticker] = {source: _unknown(reason) for source in SOURCES}
            continue
        identity = next(iter(end_ids))
        result[ticker] = {source: _estimate(windows[ticker, source], identity, offset) for source in SOURCES}
    return result
