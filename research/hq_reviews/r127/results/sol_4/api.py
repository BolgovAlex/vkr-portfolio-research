"""Архивное месячное изменение S02 на неизменном ключе выпуска."""

from collections import defaultdict
from datetime import date
from math import isfinite

from r126.results.sol_1.api import identify


def _day(raw, source):
    if not isinstance(raw, str):
        raise ValueError(f"{source}: нужна дата ISO")
    try:
        day = date.fromisoformat(raw)
    except ValueError as exc:
        raise ValueError(f"{source}: неверная дата") from exc
    if day.isoformat() != raw:
        raise ValueError(f"{source}: неверная дата ISO")
    return day


def _rows(frame, name):
    rows = frame.get(name)
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError(f"{name}: ожидается список словарей")
    return rows


def _literal(value):
    return isinstance(value, str) and bool(value.strip())


def _span(previous, current):
    s = _day(previous.get("day"), "previous.day")
    e = _day(current.get("day"), "current.day")
    if (e.year - s.year) * 12 + e.month - s.month != 1 or current.get("start") != previous["day"]:
        raise ValueError("frames: нужны соседние месячные закрытия")
    span = current.get("span")
    if not isinstance(span, list) or len(span) < 2:
        raise ValueError("span: нужны обе границы XNYS")
    days = [_day(day, "span") for day in span]
    if days[0] != s or days[-1] != e or any(a >= b for a, b in zip(days, days[1:])):
        raise ValueError("span: неверная граница или порядок сессий")
    return span


def _observed(frame):
    seen = {}
    for row in _rows(frame, "base"):
        ticker, observed = row.get("ticker"), row.get("observed")
        if not _literal(ticker) or row.get("day") != frame["day"] or ticker in seen or type(observed) is not bool:
            raise ValueError("base: неверный ключ, дата, повтор или observed")
        seen[ticker] = observed
    return seen


def _key(row, origin):
    key = tuple(row.get(field) for field in ("ticker", "security_id", "provider_ticker"))
    if not all(_literal(part) for part in key):
        raise ValueError(f"{origin}: нужен буквальный ключ ticker, security_id, provider_ticker")
    return key


def _funds(frame):
    ids = identify(frame)
    keys, chosen = set(), {}
    owners = defaultdict(set)
    for row in _rows(frame, "funds"):
        key = _key(row, "funds")
        ticker, security, provider = key
        if key in keys:
            raise ValueError("funds: повтор ключа")
        keys.add(key)
        owners[provider].add((ticker, security))
        if ticker in ids and ids[ticker]["cusip"] == security:
            chosen[ticker] = key
    return ids, chosen, {provider for provider, entries in owners.items() if len(entries) > 1}, keys


def _adjusted(frame, fund_keys, size):
    windows = {}
    for row in _rows(frame, "adjusted"):
        key = _key(row, "adjusted")
        if key in windows or key not in fund_keys:
            raise ValueError("adjusted: повтор или чужой ключ окна")
        bars = row.get("bars")
        if not isinstance(bars, list) or len(bars) != size:
            raise ValueError("adjusted: число позиций должно совпадать со span")
        windows[key] = bars
    return windows


def _affected(previous, current):
    keys = set()
    for frame in (previous, current):
        for row in _rows(frame, "events"):
            day, ticker = row.get("day"), row.get("ticker")
            _day(day, "events.day")
            if not _literal(ticker) or day > frame["day"]:
                raise ValueError("events: неверная метка или событие позже кадра")
            if previous["day"] <= day <= current["day"]:
                keys.add(ticker)
    return keys


def _cusip_issue(left, right):
    a = left["reason"].split("|CUSIP:", 1)[1]
    b = right["reason"].split("|CUSIP:", 1)[1]
    for side, issue in (("START", a), ("END", b)):
        if "SHARED_ID" in issue:
            return f"SHARED_CUSIP_{side}"
        if issue == "AMBIGUOUS":
            return f"AMBIGUOUS_CUSIP_{side}"
    if a == b == "NO_SOURCE":
        return "NO_CUSIP_BOTH"
    if a == "NO_SOURCE":
        return "NO_START_CUSIP"
    if b == "NO_SOURCE":
        return "CUSIP_DISAPPEARED"
    if left["cusip"] != right["cusip"]:
        return "CUSIP_CHANGED"
    return None


def _positive(value):
    try:
        return type(value) in (float, int) and value > 0 and isfinite(value)
    except OverflowError:
        return False


def _answer(blockers=(), value=None):
    return {"value": value, "reason": blockers[0] if blockers else "OK", "blockers": list(blockers)}


def _check_window(bars):
    blockers, suppliers = set(), set()
    for index, bar in enumerate(bars):
        if bar is None:
            blockers.add("NO_LEFT_PRICE" if index == 0 else
                         "NO_RIGHT_PRICE" if index == len(bars) - 1 else "MISSING_INTERIOR_PRICE")
            continue
        if not isinstance(bar, (list, tuple)) or len(bar) != 3:
            raise ValueError("adjusted.bars: нужны цена, источник и признак доступности")
        price, source, available = bar
        if not _positive(price):
            blockers.add("INVALID_ADJUSTED_PRICE")
        if _literal(source):
            suppliers.add(source)
        else:
            blockers.add("UNKNOWN_SOURCE")
        if available is None:
            blockers.add("UNKNOWN_CONDITIONAL_TIME")
        elif available is False:
            blockers.add("OUTSIDE_CONDITIONAL_TIME")
        elif available is not True:
            raise ValueError("adjusted.bars: неверный признак доступности")
    if len(suppliers) > 1:
        blockers.add("SOURCE_CHANGED")
    priority = (
        "NO_LEFT_PRICE", "NO_RIGHT_PRICE", "MISSING_INTERIOR_PRICE", "INVALID_ADJUSTED_PRICE",
        "UNKNOWN_SOURCE", "SOURCE_CHANGED", "OUTSIDE_CONDITIONAL_TIME", "UNKNOWN_CONDITIONAL_TIME",
    )
    if blockers:
        return _answer([reason for reason in priority if reason in blockers])
    ratio = bars[-1][0] / bars[0][0]
    if not _positive(ratio):
        return _answer(("INVALID_RATIO",))
    return _answer(value=ratio - 1.0)


def changes(previous, current):
    """Вернуть по меткам старта только изменение отдельной версии S02."""
    if not isinstance(previous, dict) or not isinstance(current, dict):
        raise ValueError("frames: нужны два словаря")
    span = _span(previous, current)
    starts, ends = _observed(previous), _observed(current)
    start_ids, left, shared_left, _ = _funds(previous)
    end_ids, right, shared_right, keys = _funds(current)
    windows = _adjusted(current, keys, len(span))
    affected = _affected(previous, current)
    result = {}
    for ticker, observed in starts.items():
        reasons = []
        if not observed:
            reasons.append("START_NO_CLOSE")
        if ticker in affected:
            reasons.append("EVENT_CROSSING")
        if ticker not in ends:
            result[ticker] = _answer((*reasons, "END_OUTSIDE"))
            continue
        if not ends[ticker]:
            reasons.append("END_NO_CLOSE")
        issue = _cusip_issue(start_ids[ticker], end_ids[ticker])
        if issue:
            result[ticker] = _answer((*reasons, issue))
            continue
        p, q = left[ticker][2], right[ticker][2]
        shared = p in shared_left or q in shared_right
        if shared:
            reasons.append("SHARED_PROVIDER_TICKER")
        if p != q:
            reasons.append("PROVIDER_TICKER_CHANGED")
        if shared or p != q:
            result[ticker] = _answer(reasons)
            continue
        bars = windows.get(right[ticker])
        if bars is None:
            result[ticker] = _answer((*reasons, "NO_ADJUSTED_WINDOW"))
            continue
        verdict = _check_window(bars)
        result[ticker] = _answer((*reasons, *verdict["blockers"])) if reasons else verdict
    return result
