"""Срезы для выпуска R133. Используются пакеты R132 без копирования"""

from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from r132 import feed as source

BOOKS, DAYS, CALENDAR = source.BOOKS, source.DAYS, source.CALENDAR
FIRST, LATE, LAST, END = source.FIRST, source.LATE, source.LAST, source.END
records, signals, outcomes, actual = (
    source.records,
    source.signals,
    source.outcomes,
    source.actual,
)
historical, scenarios, sessions = source.historical, source.scenarios, source.sessions


def edge(frame):
    """Второй кадр содержит только записи первой общей сессии и календарь"""
    if frame is None:
        return None
    d = frame["span"][1]
    return dict(
        frame,
        nominal=[r for r in frame["nominal"] if r["date"] == d],
        actions=[r for r in frame["actions"] if r["day"] == d],
    )


def lots(job, orders, signal, frame):
    """Отдельные покупки без старых позиций по условной цене первой сессии"""
    return {
        k: source.size_at(job, signal, orders[k]["x"], orders[k]["nav"], frame, 0)
        for k in BOOKS
    }


def cuts(root, *, first=LATE, through=LAST):
    """Только для последующей диагностики. Старт и стоп по сигналу"""
    if first not in DAYS or through not in DAYS or first < LATE or first > through:
        raise ValueError("Нет среза в акциях на этом интервале")
    frames = source.accounts(
        root,
        first=CALENDAR[DAYS.index(first) + 1],
        through=CALENDAR[min(DAYS.index(through) + 2, len(DAYS))],
    )
    frame = next(frames)
    for (job, orders, _), signal in zip(
        records(root, first=first, through=through),
        signals(root, first=first, through=through),
        strict=True,
    ):
        if not (
            job["day"] == signal["day"] == frame["start"] and job["end"] == frame["day"]
        ):
            raise ValueError("Разрыв срезов")
        sizes = lots(job, orders, signal, frame)
        following = next(frames, None)
        if (following is None) != (job["end"] == END) or (
            following is not None and following["start"] != job["end"]
        ):
            raise ValueError("Нет ожидаемой границы")
        yield job, orders, signal, frame, edge(following), sizes
        frame = following
    if next(frames, None) is not None:
        raise ValueError("Лишний кадр")
