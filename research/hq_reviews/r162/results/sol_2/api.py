"""Капитал и просадки четырех книг на фиксированных долях R162"""

from heapq import heappush, heapreplace
from itertools import accumulate
from math import exp, expm1, fsum, isclose, isfinite, log
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r162 import feed

MODES = ((3, 10), (10, 10))
METRICS = ("nav_base", "nav_low", "dd_base", "dd_low", "dd_worst")
CALENDAR = tuple(zip(feed.DAYS[:-1], feed.DAYS[1:], strict=True))


def drawdown(logs):
    """Логарифм отношения дна к пику и полуинтервал переходов между ними"""
    peak = 0.0
    peak_index = 0
    depth, start, end = 0.0, 0, 0
    for i, current in enumerate(accumulate(logs, initial=0.0)):
        if current - peak < depth:
            depth, start, end = current - peak, peak_index, i
        if current > peak:
            peak, peak_index = current, i
    return fsum(logs[start:end]), start, end


def worst(logs, stressed, k):
    """Минимум логарифма дно/пик и достигающий его календарь"""
    prefix = tuple(accumulate(logs, initial=0.0))
    drops = tuple(a - b for a, b in zip(logs, stressed, strict=True))
    best = 0.0
    dates = ()
    for start in range(len(logs)):
        chosen = []
        for i in range(start, len(logs)):
            if k and drops[i] > 0:
                cut = (drops[i], -i)
                if len(chosen) < k:
                    heappush(chosen, cut)
                elif cut > chosen[0]:
                    heapreplace(chosen, cut)
            depth = fsum((prefix[i + 1], -prefix[start],
                          -fsum(drop for drop, _ in chosen)))
            if depth < best:
                best = depth
                dates = tuple(sorted(-index for _, index in chosen))
    return best, dates


def _direct(rows, book, f, s, dates):
    """Независимая сверка накоплением множителей в USD"""
    stressed = set(dates)
    value = peak = feed.START
    dd = 0.0
    for i, row in enumerate(rows):
        item = row["books"][book]
        g = item["G"]
        a = item["points"][f, s if i in stressed else 0]["A"]
        feed.require(isfinite(g) and g > 0 and isfinite(a) and 0 < a <= 1,
                     "Множитель учета")
        value *= a * g
        peak = max(peak, value)
        dd = max(dd, 1 - value / peak)
    feed.require(isfinite(value) and value > 0, "Конечный капитал")
    return value, dd


def interval(logs, start, end):
    return (0.0,) * start + logs[start:end] + (0.0,) * (len(logs) - end)


def details(rows):
    """Полные значения и их помесячная опора для проверки перед выпуском"""
    rows = tuple(rows)
    feed.require(tuple((r["day"], r["end"]) for r in rows) == CALENDAR,
                 "Неполный или несогласованный календарь R162")
    result, traces = {}, {}
    for f, s in MODES:
        key = f"{f}/{s}"
        common = feed.calendar(rows, "HM", f, s, k=feed.K, side="low", exact=False)
        result[key], traces[key] = {}, {}
        for book in feed.BOOKS:
            base = feed.logs(rows, book, f, s)
            low = feed.logs(rows, book, f, s, common)
            hot = feed.logs(rows, book, f, s, tuple(range(len(rows))))
            feed.require(all(isfinite(z) and z <= x + 1e-12
                             for x, z in zip(base, hot, strict=True)),
                         "Множитель при смещении")
            depth, dates = worst(base, hot, feed.K)
            witness = feed.logs(rows, book, f, s, dates)
            values, monthly = {}, {}
            result[key][book] = values
            traces[key][book] = monthly
            for name, logs, used in (("base", base, ()), ("low", low, common),
                                     ("worst", witness, dates)):
                nav = feed.START * exp(fsum(logs))
                decline, start, end = drawdown(logs)
                dd = -expm1(decline) if decline < 0 else 0.0
                nav_check, dd_check = _direct(rows, book, f, s, used)
                feed.require(isclose(nav, nav_check, rel_tol=1e-9, abs_tol=0.0)
                             and isclose(dd, dd_check, rel_tol=0.0, abs_tol=1e-10),
                             "Траектория не совпала с прямым накоплением")
                values[f"dd_{name}"] = dd
                monthly[f"dd_{name}"] = interval(logs, start, end)
                if name != "worst":
                    values[f"nav_{name}"] = nav
                    monthly[f"nav_{name}"] = logs
            feed.require(isclose(decline, depth, rel_tol=0.0, abs_tol=1e-10)
                         and values["dd_worst"] + feed.EPS >=
                         max(values["dd_base"], values["dd_low"]),
                         "Календарь не достигает границы просадки")
        for name, dates in (("base", ()), ("low", common)):
            h, m = (result[key][b][f"nav_{name}"] for b in "HM")
            feed.require(isclose(log(h / m), feed.gap(rows, "HM", f, s, dates),
                                 rel_tol=0.0, abs_tol=1e-10),
                         "Разность капиталов H/M")
    return result, traces


def paths(rows):
    """Интерфейс общей сборки R162"""
    return details(rows)[0]
