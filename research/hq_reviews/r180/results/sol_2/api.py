"""Сравнение двух сохраненных книг M03 R2 по общим закрытиям"""

from bisect import bisect_left
from dataclasses import dataclass
from fractions import Fraction
from itertools import groupby

from r180 import feed


_ARTICLES = ("cash", "sales", "rights", "equity")
_FIELDS = (*_ARTICLES, "nav")


@dataclass(frozen=True)
class _Difference:
    date: str
    amounts: dict[str, Fraction]

    @property
    def opposite(self):
        return self.amounts["nav"] * self.amounts["cash"] < 0

    @property
    def gap(self):
        return self.amounts["nav"] - self.amounts["cash"]


def _calendar(p):
    days = tuple(row.date for row in p.h.daily)
    if (
        len(days) != 503
        or days[0] != feed.START
        or days[-1] != feed.END
        or any(a >= b for a, b in zip(days, days[1:]))
        or days != tuple(row.date for row in p.m.daily)
    ):
        raise ValueError("Несовместимый календарь закрытий")
    return days


def _compare(h, m):
    for row in (h, m):
        if row.nav <= 0 or row.nav != sum(getattr(row, name) for name in _ARTICLES):
            raise ValueError("Несовместимый состав NAV")
    amounts = {name: getattr(h, name) - getattr(m, name) for name in _FIELDS}
    return _Difference(h.date, amounts)


def _usd(amounts):
    return {f"{name}_usd": feed.fmt(value, digits=6) for name, value in amounts.items()}


def _sign(value):
    return (value > 0) - (value < 0)


def _row(diff):
    return {
        "date": diff.date,
        **_usd(diff.amounts),
        "nav_sign": _sign(diff.amounts["nav"]),
        "cash_sign": _sign(diff.amounts["cash"]),
        "opposite": diff.opposite,
    }


def _account(book, index):
    balance = book.daily[index]
    return {"key": book.key, **_usd({name: getattr(balance, name) for name in _FIELDS})}


def _point(p, index, diff):
    return {**_row(diff), "h": _account(p.h, index), "m": _account(p.m, index)}


def point(p: feed.Pair, day: str) -> dict:
    """Вернуть разность H минус M и обе книги на одном архивном закрытии"""
    days = _calendar(p)
    if not isinstance(day, str):
        raise ValueError("Дата нужна в формате ISO")
    index = bisect_left(days, day)
    if index == len(days) or days[index] != day:
        raise ValueError("Нет общего закрытия на эту дату")
    diff = _compare(p.h.daily[index], p.m.daily[index])
    return _point(p, index, diff)


def _witness(rows):
    row = max(rows, key=lambda x: abs(x.gap), default=None)
    if row is None:
        return None
    amounts = {"gap": row.gap, "nav": row.amounts["nav"], "cash": row.amounts["cash"]}
    return {
        "date": row.date,
        **_usd(amounts),
        **{f"{name}_exact": feed.exact(value) for name, value in amounts.items()},
    }


def _summarize(rows):
    opposite = [row for row in rows if row.opposite]
    result = {
        "dates": len(rows),
        "opposite": len(opposite),
        "first": opposite[0].date if opposite else None,
        "last": opposite[-1].date if opposite else None,
        "ties": {
            "nav": [row.date for row in rows if row.amounts["nav"] == 0],
            "cash": [row.date for row in rows if row.amounts["cash"] == 0],
        },
        "max_gap": _witness(rows),
        "max_opposite_gap": _witness(opposite),
    }
    if not opposite:
        result["opposite_reason"] = "NO_OPPOSITE_SIGNS"
    return result


def _runs(rows):
    runs = []
    for opposite, group in groupby(rows, key=lambda row: row.opposite):
        if opposite:
            members = tuple(group)
            runs.append({
                "start": members[0].date,
                "end": members[-1].date,
                "dates": len(members),
            })
    return runs


def _execution_rows(p, rows):
    schedule = p.h.schedule
    if len(schedule) != 24 or schedule != p.m.schedule:
        raise ValueError("Несовместимый календарь исполнения")
    days = tuple(start for start, _ in schedule) + (schedule[-1][1],)
    if any(end != day for (_, end), day in zip(schedule, days[1:], strict=True)):
        raise ValueError("Разрыв между интервалами исполнения")
    by_day = {row.date: row for row in rows}
    if days != tuple(sorted(set(days))) or not all(day in by_day for day in days):
        raise ValueError("Нет общего закрытия на дату исполнения")
    return tuple(by_day[day] for day in days)


def path(p: feed.Pair) -> dict:
    """Сравнить книги по 503 общим закрытиям, включая 25 дней исполнения"""
    _calendar(p)
    diffs = tuple(_compare(h, m) for h, m in zip(p.h.daily, p.m.daily, strict=True))
    runs = _runs(diffs)
    execution = _execution_rows(p, diffs)
    growth_diff = diffs[-1].amounts["nav"] - diffs[0].amounts["nav"]
    return {
        **_summarize(diffs),
        "longest": max(runs, key=lambda run: run["dates"], default=None),
        "opposite_runs": runs,
        "execution": {
            **_summarize(execution),
            "calendar": [row.date for row in execution],
            "opposite_dates": [row.date for row in execution if row.opposite],
        },
        "opening": _point(p, 0, diffs[0]),
        "terminal": _point(p, -1, diffs[-1]),
        "nav_growth_diff_usd": feed.fmt(growth_diff, digits=6),
        "rows": [_row(diff) for diff in diffs],
    }


def study() -> dict:
    return {"cases": [{"pair": p.key, "result": path(p)} for p in feed.cases()]}
