"""Связь состава на сигнале с назначениями S04 на первую сессию"""

from collections import Counter, defaultdict
from datetime import date
from itertools import pairwise
from math import isfinite

from r126.results.sol_1.api import identify

CONDITIONAL_QUOTE = "conditional_nominal_vendor_close"


def _date(value):
    if not isinstance(value, str):
        raise ValueError("Нужна дата YYYY-MM-DD")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("Нужна дата YYYY-MM-DD") from exc
    if parsed.isoformat() != value:
        raise ValueError("Нужна дата YYYY-MM-DD")
    return parsed


def _phase(previous, current):
    if not isinstance(previous, dict) or not isinstance(current, dict):
        raise ValueError("Нужны два кадра в виде словарей")
    start = _date(previous.get("day"))
    end = _date(current.get("day"))
    if current.get("start") != start.isoformat() or (
        (end.year - start.year) * 12 + end.month - start.month != 1
    ):
        raise ValueError("Кадры должны быть соседними закрытиями")
    span = current.get("span")
    if not isinstance(span, (list, tuple)) or len(span) < 2:
        raise ValueError("Нужны обе границы и первая сессия")
    if span[0] != start.isoformat() or span[-1] != end.isoformat():
        raise ValueError("span: пропала начальная или конечная граница")
    days = [_date(value) for value in span]
    if any(left >= right for left, right in pairwise(days)):
        raise ValueError("span: даты должны строго возрастать")
    return span[0], span[1]


def _entries(current):
    nominal = current.get("nominal")
    if not isinstance(nominal, list):
        raise ValueError("nominal: требуется список наблюдений")
    for row in nominal:
        if not isinstance(row, dict):
            raise ValueError("nominal: повреждена строка")
        if row.get("kind") == "entry":
            yield row


def _id(row):
    identifier = row.get("security_id")
    if not isinstance(identifier, str) or not identifier.strip():
        raise ValueError("entry: нужен непустой security_id")
    return identifier


def _price(row):
    if row.get("quote") != CONDITIONAL_QUOTE:
        return None
    value = row.get("price")
    if type(value) not in (int, float) or value <= 0:
        return None
    if type(value) is float and not isfinite(value):
        return None
    return value


def _entry_result(identifier, entry, reason):
    if entry is None:
        return {
            "security_id": identifier, "scheduled": False, "price": None, "event": None, "reason": reason,
        }
    price = _price(entry)
    quote = entry.get("quote")
    if price is not None:
        reason = "CONDITIONAL"
    elif quote == "unresolved_price_basis":
        reason = "UNRESOLVED_BASIS"
    elif quote != CONDITIONAL_QUOTE:
        reason = "QUOTE_UNKNOWN"
    else:
        reason = "PRICE_UNKNOWN"
    return {
        "security_id": identifier, "scheduled": True, "price": price,
        "event": entry.get("event"), "reason": reason,
    }


def _match(previous, current):
    anchor, session = _phase(previous, current)
    candidates = identify(previous)
    scheduled = {}
    for entry in _entries(current):
        if entry.get("anchor") != anchor or entry.get("date") != session:
            continue
        identifier = _id(entry)
        if identifier in scheduled:
            raise ValueError(f"{anchor} {session}: повтор строки назначения")
        scheduled[identifier] = entry

    result = {}
    for ticker, choice in candidates.items():
        identifier = choice["cusip"]
        reason = choice["reason"].split("|")[1] if identifier is None else "NO_ASSIGNMENT"
        result[ticker] = _entry_result(identifier, scheduled.get(identifier), reason)
    return result, anchor, session


def link(previous, current) -> dict:
    """Сохранить каждую метку сигнала и вернуть ее условное назначение"""
    linked, _, _ = _match(previous, current)
    return linked


def _fund_labels(frame):
    funds = frame.get("funds")
    if not isinstance(funds, list):
        raise ValueError("funds: требуется список строк")
    day = _date(frame["day"])
    by_key = defaultdict(list)
    by_label = Counter()
    for row in funds:
        if not isinstance(row, dict):
            raise ValueError("funds: повреждена строка")
        if row.get("day", frame["day"]) != frame["day"]:
            raise ValueError("funds: строка принадлежит другой дате среза")
        label = row.get("ticker")
        identifier = row.get("security_id")
        if (
            not isinstance(label, str) or not label.strip()
            or not isinstance(identifier, str) or not identifier.strip()
        ):
            raise ValueError("funds: недопустимая метка или ключ")
        if row.get("first_session") is not None and _date(row["first_session"]) > day:
            raise ValueError("funds: начало окна позже даты среза")
        by_key[identifier].append(label)
        by_label[label] += 1
    return {
        identifier: labels[0]
        for identifier, labels in by_key.items()
        if len(labels) == 1 and by_label[labels[0]] == 1
    }


def audit_pair(previous, current):
    """Вернуть связь и отдельную диагностику несопоставленных назначений"""
    linked, anchor, session = _match(previous, current)
    attached = {row["security_id"] for row in linked.values() if row["scheduled"]}
    start_labels = _fund_labels(previous)
    end_labels = _fund_labels(current)
    unmatched = {}
    seen = set()
    for row in _entries(current):
        identifier = _id(row)
        row_anchor, row_day = row.get("anchor"), row.get("date")
        for value in (row_anchor, row_day):
            if value is not None:
                _date(value)
        key = (row_anchor, identifier, row_day)
        if key in seen:
            raise ValueError(f"{anchor}: повтор ключа строки назначения")
        seen.add(key)
        if key[0] != anchor or key[2] != session:
            unmatched[key] = {"reason": "OFF_PHASE", "end_label_state": None, "conditional_price": False}
            continue
        if identifier in attached:
            continue

        start = start_labels.get(identifier)
        end = end_labels.get(identifier)
        if start is None or end is None:
            end_state = "UNKNOWN"
        elif start != end:
            end_state = "CHANGED"
        else:
            end_state = "SAME"
        if end_state == "CHANGED":
            reason = "LABEL_CHANGE"
        elif start is not None and start not in linked:
            reason = "OUTSIDE_START"
        else:
            reason = "UNPROVEN_LINK"
        unmatched[key] = {
            "reason": reason,
            "end_label_state": end_state,
            "conditional_price": _price(row) is not None,
        }
    return linked, unmatched
