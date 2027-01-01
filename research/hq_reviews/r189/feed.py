"""Замкнутые окна общей истории M03 R2, без повторного запуска стратегий."""

from pathlib import Path
from r188 import feed as previous

HERE = Path(__file__).resolve().parent
BOOKS = ("H", "M1", "M3", "M10")
BASE = "research/hq_reviews/r188/"
INPUTS = (BASE + "feed.py",) + tuple(
    BASE + "shared/M03-" + book + ".csv" for book in BOOKS
)
FIELDS = ("window", "lo", "hi", "start", "end", "days", "steps")


def paths():
    return previous.paths("M03")


def windows():
    rows = previous.read(HERE / "shared/windows.csv")
    if len(rows) != 13 or any(tuple(row) != FIELDS for row in rows):
        raise ValueError("STOP calendar")
    return [
        {k: v if k in ("start", "end") else int(v) for k, v in row.items()}
        for row in rows
    ]


def section(rows, window):
    lo, hi = window["lo"], window["hi"]
    i = window["window"]
    if not (
        0 <= i <= 12
        and 0 < lo < hi < len(rows)
        and rows[lo]["date"] == window["start"]
        and rows[hi]["date"] == window["end"]
        and rows[lo]["point"] == i
        and rows[hi]["point"] == i + 12
        and hi - lo == window["steps"]
    ):
        raise ValueError("STOP bounds")
    return rows[lo : hi + 1]
