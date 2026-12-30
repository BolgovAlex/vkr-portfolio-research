"""Дополнение к календарю R124, только месячные интервалы, завершенные до сигнала"""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
OLD = HERE.parent / "r124"
sys.path.insert(0, str(OLD))
import tape

FIRST = "1996-12-31"
LAST = "2021-11-30"
COLUMNS = ("ticker", "start_seen", "end_status", "left", "right", "crossing", "factor")
SOURCES = ("yahoo", "tiingo", "wiki")


def signals():
    return [day for day in tape.dates(LAST) if day >= FIRST]


def span(asof):
    days = tape.dates(asof)
    if not FIRST <= asof <= LAST or not days or days[-1] != asof:
        raise ValueError("Нужна дата закрытия из календаря решений R124")
    dates = days[22:-2]
    if not dates or dates[0] != "1991-11-29":
        raise ValueError("Не хватает начала истории")
    return dates


def blocks(asof, root, *, only_window=False):
    """От более ранних стартов к поздним, на входе только локальная проекция"""
    days = span(asof)
    if only_window:
        days = days[-60:]
    keys = set(days)
    cal = {
        r["start"]: r for r in tape.read(HERE / "calendar.csv") if r["start"] in keys
    }
    ends = [cal[d]["end"] for d in days]
    actual = tape.dates(asof)
    if ends != actual[-len(days) - 1 : -1]:
        raise ValueError("Некорректный конечный месяц")
    for item, (day, base, _) in zip(
        tape.blocks("pairs", days, root), tape.months(ends), strict=True
    ):
        s, e = item["day"], item["end"]
        if e != day or not s < e < asof:
            raise ValueError("Граница интервала")
        endpoint = {r["ticker"]: r["values"]["momentum_21"] for r in base}
        n = int(cal[s]["sessions"])
        rows = [
            dict(
                zip(COLUMNS, row, strict=True),
                start=s,
                end=e,
                sessions=n,
                endpoint=endpoint.get(row[0]),
            )
            for row in item["rows"]
        ]
        yield s, e, rows, item["events"]
