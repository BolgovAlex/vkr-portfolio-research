"""Однократный резерв затрат и независимый расчет на условных ценах"""

from fractions import Fraction
from math import fsum
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r137 import feed as previous
from r132 import feed as archive
from r130.results.sol_2.api import prepare_prices
from r131.results.sol_4.api import target_weights

RULES, DAYS, STRICT_END = previous.RULES, previous.DAYS, previous.STRICT_END
METHODS = ("simple", "retain", "radial")
BUY, SELL, FEE, SHIFT, TOL = (
    previous.BUY,
    previous.SELL,
    previous.FEE,
    previous.SHIFT,
    previous.TOL,
)
V = 100000
check = previous.check


def simple(c, e, w, *, exact=False):
    """Доли во входящем капитале, без использования выручки от продаж"""
    if exact:
        convert = lambda x: Fraction(str(x))
        c, w, e = tuple(map(convert, c)), tuple(map(convert, w)), convert(e)
        total = lambda values: sum(values, Fraction(0))
        cap, one = Fraction(4, 5), Fraction(1, 10)
        fee, shift = convert(FEE), convert(SHIFT)
        a, b = (1 + fee) * (1 + shift) - 1, 1 - (1 - fee) * (1 - shift)
    else:
        total = fsum
        cap, one, a, b = 0.8, 0.1, BUY, SELL
    check(len(c) == len(w) and all(0 <= x <= 1 for x in (*c, *w, e)), "Входные доли")
    Q = total((*c, e))
    Bmax = total(max(0, y - x) for x, y in zip(c, w, strict=True))
    A0 = 1 - a * Bmax - b * Q
    check(0 <= Q <= 1 and 0 <= A0 <= 1, "Капитал и резерв")
    L = tuple(min(y, one * A0) for y in w)
    h = tuple(min(x, y) for x, y in zip(c, L, strict=True))
    H = total(h)
    if H > cap * A0:
        v = tuple(x * (cap * A0) / H for x in h)
    else:
        gaps = tuple(y - x for x, y in zip(h, L, strict=True))
        need = total(gaps)
        amount = min(need, cap * A0 - H, (1 - Q) / (1 + a))
        v = tuple(
            x + (z * amount / need if need else 0) for x, z in zip(h, gaps, strict=True)
        )
    return dict(v=v, A0=A0, H=H, Bmax=Bmax, Q=Q)


def decision(row):
    source = previous.previous
    point = source.make(source.signal(row), source.BASE)
    return dict(
        day=point["day"],
        end=point["end"],
        ready=point["ready"],
        c=point["c"],
        e=point["e"],
        targets=point["weights"],
    )


def plans(c, e, w):
    out = previous.construct(c, e, w, "delayed")
    out.pop("matched")
    reserve = simple(c, e, w)
    p = previous.package(c, e, reserve["v"])
    check(
        p["F"] <= 0.8 * p["A"] + TOL
        and p["A"] + TOL >= reserve["A0"]
        and (1 + BUY) * p["B"] <= 1 - reserve["Q"] + TOL
        and all(
            0 <= x <= min(y, 0.1 * p["A"]) + TOL for x, y in zip(p["v"], w, strict=True)
        ),
        "Допустимость простого пакета",
    )
    out["simple"] = dict(p, **reserve)
    return out


def walk(root, on_signal, *, through=DAYS[-1]):
    """Сначала пять целей и три способа их уменьшения, затем месячный исход"""
    events = previous.previous.prior.events(root, with_close=True, through=through)
    for event, row in events:
        check(event == "signal", "Сигнал")
        s = decision(row)
        s["plans"] = {name: plans(s["c"], s["e"], s["targets"][name]) for name in RULES}
        answer = on_signal(s)
        event, close = next(events)
        check(
            event == "close" and (close["day"], close["end"]) == (s["day"], s["end"]),
            "Календарь проб",
        )
        yield s, answer, tuple(close["actual"])


def nominal(root, *, through=DAYS[-1]):
    """Условные цены для проверки целых пакетов после фиксации долей"""
    start = archive.LATE
    check(through in DAYS and through >= start, "Период номинальных цен")
    late = archive.CALENDAR[DAYS.index(start) + 1]
    end = archive.CALENDAR[DAYS.index(through) + 1]
    views = iter(archive.signals(root, first=start, through=through))
    frames = iter(archive.accounts(root, first=late, through=end))
    for row in previous.previous.prior.signals(root, through=through):
        job = row["job"]
        if job["day"] < start:
            continue
        s = decision(row)
        w = s["targets"]["robust"]
        v = simple(s["c"], s["e"], w, exact=True)["v"]
        signal, frame = next(views, None), next(frames, None)
        check(
            signal is not None
            and frame is not None
            and (frame["start"], frame["day"]) == (s["day"], s["end"]),
            "Календарь цен",
        )
        keys = job["keys"]
        check(len(keys) == len(w), "Порядок состава")
        # Ненулевые метки нужны и для цены полной продажи при нулевой цели
        lookup = target_weights(
            job, signal, (Fraction(1, len(keys)),) * len(keys) if keys else ()
        )
        _, entries = prepare_prices(signal, lookup, frame)
        prices = tuple(entries[key]["price"] for key in keys)
        yield dict(
            day=s["day"],
            end=s["end"],
            ready=s["ready"],
            c=s["c"],
            e=s["e"],
            w=w,
            v=v,
            prices=prices,
        )
    check(next(views, None) is None and next(frames, None) is None, "Лишние даты")
