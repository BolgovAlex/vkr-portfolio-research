"""Локальный запрос S04 по якорю, выпуску и сессии"""

import argparse
import json
import sys
from pathlib import Path


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from api import daily
from r127 import feed


INCLUDE = ("nominal",)


def grid():
    months, sessions = feed.dates(), feed.sessions()
    months = months[months.index(feed.FIRST):]
    positions = {day: index for index, day in enumerate(sessions)}
    return {
        anchor: (end, sessions[positions[anchor] + 1:positions[end] + 2])
        for anchor, end in zip(months, months[1:])
    }


def group_rows(frame, windows, *, through=None):
    """Проверить границы полученного блока, отсечь его поздние строки до полей"""
    span = frame["span"][1:]
    expected = set(span)
    if not span or span[-1] != frame["day"] or frame["span"][0] != frame["start"]:
        raise ValueError(f"Неверные границы месячного блока {frame['day']}")
    groups = {}
    keys = set()
    for row in frame["nominal"]:
        day = row["date"]
        if through is not None and day > through:
            continue
        anchor, issue, kind = row["anchor"], row["security_id"], row["kind"]
        if day not in expected or anchor not in windows or day not in windows[anchor][1]:
            raise ValueError(f"Запись вне окна якоря или блока {day}")
        if not isinstance(issue, str) or not issue or kind not in ("entry", "path"):
            raise ValueError(f"Некорректный ключ записи на {day}")
        if kind == "entry" and day != windows[anchor][1][0]:
            raise ValueError(f"Назначение вне первой сессии {day}")
        key = anchor, issue, day, kind
        if key in keys:
            raise ValueError(f"Повтор строки S04 {anchor} {day} {kind}")
        keys.add(key)
        groups.setdefault(anchor, {}).setdefault(issue, []).append(row)
    return groups


def query(root, anchor, security_id, day):
    windows = grid()
    if anchor not in windows or day not in windows[anchor][1]:
        raise ValueError("Запрошенная сессия вне календарного окна якоря")
    first_block, span = windows[anchor]
    cutoff = next(end for end, _ in windows.values() if end >= day)
    selected = span[:span.index(day) + 1]
    observed = set(selected)
    rows = []
    supplied_on_date = None
    for frame in feed.frames(cutoff, root, include=INCLUDE, first=first_block):
        groups = group_rows(frame, windows, through=day)
        for group in groups.values():
            rows.extend(row for row in group.get(security_id, []) if row["date"] in observed)
        if frame["day"] == cutoff:
            supplied_on_date = bool(groups)
    if supplied_on_date is None:
        raise ValueError("Нет месячного блока для даты запроса")
    result = daily(anchor, security_id, selected, rows)[day]
    if result["price"] is not None:
        coverage = "CONDITIONAL_ONLY"
    else:
        coverage = "LOCAL_GAP" if supplied_on_date else "NO_S04_SUPPLY"
    return dict(result, block_close=cutoff, coverage=coverage, historical_availability="UNKNOWN")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path)
    parser.add_argument("anchor")
    parser.add_argument("security_id")
    parser.add_argument("day")
    args = parser.parse_args()
    try:
        result = query(args.data, args.anchor, args.security_id, args.day)
    except OSError:
        raise SystemExit("STOP - нет доступа к подготовленным блокам") from None
    except ValueError as error:
        raise SystemExit(f"STOP - {error}") from None
    visible = {key: value for key, value in result.items() if key != "price"}
    visible["conditional_price_status"] = "OK" if result["price"] is not None else "UNKNOWN"
    print(json.dumps(visible, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
