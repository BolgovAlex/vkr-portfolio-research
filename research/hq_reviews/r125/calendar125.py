"""Сверка границ месячных срезов с XNYS"""

import csv
import sys
from importlib.metadata import version
from pathlib import Path

import exchange_calendars as xcals

sys.path.insert(0, str(Path(__file__).resolve().parent))
import itertools

import pairs


def count(days, sessions):
    pos = {d: i for i, d in enumerate(sessions)}
    months = {}
    for d in sessions:
        months.setdefault(d[:7], []).append(d)
    if len(days) != 360 or any(months[d[:7]][-1] != d for d in days):
        raise ValueError("Границы календаря")
    for s, e in itertools.pairwise(days):
        delta = pos[e] - pos[s]
        if delta != len(months[e[:7]]):
            raise ValueError("Переход между месяцами")
        yield s, e, delta


if __name__ == "__main__":
    if version("exchange_calendars") != "4.13.3":
        raise ValueError("Версия календаря")
    cal = xcals.get_calendar("XNYS", start="1990-01-01", end="2021-12-31")
    sessions = cal.sessions.strftime("%Y-%m-%d").tolist()
    results = list(count(pairs.tape.dates("2021-10-29")[22:], sessions))
    with Path(sys.argv[1]).open("x", encoding="utf-8", newline="") as out:
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow(("start", "end", "sessions"))
        writer.writerows(results)
