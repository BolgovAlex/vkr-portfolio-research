"""Входы на s и отдельные исходы на e. Без чтения ленты и отбора по результату"""

import sys
from datetime import date
from math import isfinite
from pathlib import Path

# При загрузке общей сборкой по файлу корень пакетов может отсутствовать
_home = str(Path(__file__).resolve().parents[3])
if _home not in sys.path:
    sys.path.insert(0, _home)

from r127 import feed
from r126.results.astra.api import assess
from r126.results.sol_1.api import identify


CLOSE = frozenset(feed.tape.FIELDS[:8])
VERSIONS = (*feed.NAMES, "s02")


def _date(value):
    try:
        d = date.fromisoformat(value)
        if d.isoformat() == value and value <= feed.END:
            return d
    except (ValueError, TypeError):
        pass
    raise ValueError("Дата границы R127")


def _check_pair(previous, current):
    if not isinstance(previous, dict) or not isinstance(current, dict):
        raise ValueError("Нужны два месячных среза")
    start, end = previous.get("day"), current.get("day")
    s, e = _date(start), _date(end)
    if current.get("start") != start or 12 * (e.year - s.year) + e.month - s.month != 1:
        raise ValueError(f"{start} - неверный соседний месяц {end}")
    if not date(1991, 12, 31) <= e <= date(2021, 10, 29):
        raise ValueError(f"{end} - вне области history")
    span = current.get("span")
    if (not isinstance(span, (list, tuple)) or len(span) < 2 or span[0] != start
            or span[-1] != end or any(_date(a) >= _date(b) for a, b in zip(span, span[1:]))):
        raise ValueError(f"{end} - границы или порядок сессий")
    return start, end


def _index(frame, group):
    if not isinstance(frame.get(group), list):
        raise ValueError(f"{frame['day']} - отсутствует {group}")
    index = {}
    for row in frame[group]:
        ticker = row.get("ticker") if isinstance(row, dict) else None
        if not isinstance(ticker, str) or not ticker.strip() or ticker in index:
            raise ValueError(f"{frame['day']} - пустой или повторный ключ {group}")
        if group == "base" and (row.get("day") != frame["day"] or type(row.get("observed")) is not bool):
            raise ValueError(f"{frame['day']} - неверная строка base")
        index[ticker] = row
    return index


def _answers(estimates, end):
    if (not isinstance(estimates, dict) or not estimates.keys() >= set(feed.NAMES)
            or not estimates.keys() <= set(VERSIONS)):
        raise ValueError(f"{end} - состав estimates")
    values, reasons = {}, {}
    for name in VERSIONS:
        if name not in estimates:
            continue
        item = estimates[name]
        if (not isinstance(item, dict) or "value" not in item
                or not isinstance(item.get("reason"), str) or not item["reason"].strip()):
            raise ValueError(f"{end} - ответ {name}")
        value = item["value"]
        if value is not None and (type(value) not in (int, float) or not isfinite(value)):
            raise ValueError(f"{end} - число {name}")
        if item["reason"] == "OK" and value is None:
            raise ValueError(f"{end} - пустой OK {name}")
        values[name], reasons[name] = value, item["reason"]
    return values, reasons


def examples(previous, current, sessions):
    """Вернуть все метки начала. Признаки и кандидат определяются только на s"""
    start, end = _check_pair(previous, current)
    features = assess(previous, sessions)
    identity = identify(previous)
    left = _index(previous, "base")
    right = _index(current, "base")
    observed = _index(current, "history")
    if observed.keys() != left.keys():
        raise ValueError(f"{start} - history не соответствует составу начала")
    result = {}
    for ticker, inputs in features.items():
        row = observed[ticker]
        if row.get("start") != start or row.get("end") != end:
            raise ValueError(f"{end} - неверные границы history")
        leaving = ticker not in right
        status = "OUTSIDE" if leaving else ("SEEN" if right[ticker]["observed"] else "NO_CLOSE")
        if row.get("end_status") != status or row.get("start_seen") is not left[ticker]["observed"]:
            raise ValueError(f"{end} - статус history не совпадает с base")
        values, reasons = _answers(row.get("estimates"), end)
        result[ticker] = {
            "eight": CLOSE.issubset(inputs["fields"]),
            "full": inputs["complete"],
            "identified": identity[ticker]["status"] == "OK",
            "cusip_candidate": identity[ticker]["cusip"] is not None,
            "leaving": leaving,
            "versions": values,
            "reasons": reasons,
            "fields": inputs["fields"],
            "key_reason": identity[ticker]["reason"],
            "start_seen": row["start_seen"],
            "end_status": status,
        }
    return result
