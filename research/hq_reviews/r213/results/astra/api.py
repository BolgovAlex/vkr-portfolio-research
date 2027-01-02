"""Относительный рост после продажи по двум счетам с общим сдвигом цены"""

from decimal import Decimal as D, ROUND_CEILING, ROUND_FLOOR, localcontext
from pathlib import Path
import sys

REVIEWS = str(Path(__file__).resolve().parents[3])
if REVIEWS not in sys.path:
    sys.path.insert(0, REVIEWS)
from r213 import feed


def _outward(lo, hi, places=12):
    unit = D(1).scaleb(-places)
    return {
        "low": format(lo.quantize(unit, rounding=ROUND_FLOOR), "f"),
        "high": format(hi.quantize(unit, rounding=ROUND_CEILING), "f"),
    }


def _gaps(left, right, cap):
    """Знаки отклонений нижнего и верхнего отношений от единицы и от порога"""
    l0, l1 = left
    r0, r1 = right
    return l0 - r1, l1 - r0, l0 - cap * r1, l1 - cap * r0


def _verdict(lo_one, hi_one, lo_cap, hi_cap):
    if hi_one <= 0:
        return {"decision": "FAIL", "position": "NO_LEAD"}
    if lo_cap >= 0:
        return {"decision": "FAIL", "position": "AT_OR_ABOVE_CAP"}
    if lo_one > 0 and hi_cap < 0:
        return {"decision": "PASS", "position": "BETWEEN"}
    return {
        "decision": "UNKNOWN",
        "position": "BOTH" if lo_one <= 0 and hi_cap >= 0 else
                    "SIGN" if lo_one <= 0 else "CAP",
        "reason": "Внешние границы не определяют одну сторону порога",
    }


def _growth(left, right, months, gaps):
    lo = (left[0] / right[1]).ln() / months
    hi = (left[1] / right[0]).ln() / months
    return {
        "mean_bp": _outward(lo * feed.BP, hi * feed.BP),
        "year_pct": _outward(100 * ((12 * lo).exp() - 1), 100 * ((12 * hi).exp() - 1)),
        **_verdict(*gaps),
    }


def _regions(start, end, stop, undefined_end=False):
    """Знаки четырех прямых на замкнутом отрезке, включая отдельные корни"""
    roots = {}
    points = {D(0), stop}
    for i, (a, b) in enumerate(zip(start, end)):
        if a * b < 0:
            roots[i] = stop * a / (a - b)
            points.add(roots[i])

    regions = []

    def append(lo, hi, closed):
        x = lo if closed else (lo + hi) / 2
        if undefined_end and x == stop:
            state = {"decision": "UNKNOWN", "position": "UNDEFINED",
                     "reason": "При нулевом капитале логарифм не определен"}
        else:
            # В точке корня знак равен нулю даже после деления с округлением
            state = _verdict(*(0 if roots.get(i) == x else a * (stop - x) + b * x
                               for i, (a, b) in enumerate(zip(start, end))))
        if regions and regions[-1]["position"] == state["position"]:
            regions[-1].update(to_bp=format(hi, "f"), include_to=closed)
        else:
            regions.append(dict(from_bp=format(lo, "f"), to_bp=format(hi, "f"),
                                include_from=closed, include_to=closed, **state))

    last = D(0)
    for x in sorted(points):
        if last < x:
            append(last, x, False)
        append(x, x, True)
        last = x
    return regions


def _rate(c, rate, cap):
    # Общий положительный знаменатель исключает округление самих долей
    l, r = (D(c[side]["nav3_usd"]) for side in ("left", "right"))
    cl, cr = (D(c[side]["cash3_usd"]) for side in ("left", "right"))
    level = c["levels"][str(rate)]
    left, right = feed.bounds(level["left_usd"]), feed.bounds(level["right_usd"])

    def gaps(bp):
        net = (feed.BP - rate) * (feed.BP - bp)
        al = r * (cl * feed.BP ** 2 + (l - cl) * net)
        ar = l * (cr * feed.BP ** 2 + (r - cr) * net)
        return _gaps([x * al for x in left], [x * ar for x in right], cap)

    # Логарифмы по feed.close, строгие сравнения до деления на NAV
    grid = {}
    for slip in feed.SLIPS:
        after_l, after_r = (feed.close(c, side, rate, slip)["after_usd"]
                            for side in ("left", "right"))
        grid[str(slip)] = _growth(after_l, after_r, c["months"], gaps(slip))

    direction = cl * r - cr * l
    start = gaps(0)
    result = {
        "direction": "UP" if direction > 0 else "DOWN" if direction < 0 else "CONSTANT",
        "regions": _regions(start, gaps(100), D(100)),
    }
    if c["pair"] == "H-M":
        extended = _regions(start, gaps(feed.BP), feed.BP, cl == 0 or cr == 0)
        first = next((p for p in extended
                      if p["position"] not in ("BETWEEN", "UNDEFINED")), None)
        extension = {
            "scope": "0-10000 б.п., свыше 100 б.п. только математическое продолжение",
            "first_possible_bp": first["from_bp"] if first else None,
            "event": first["position"] if first else "NONE",
        }
        if cl > 0 and cr > 0:
            extension["at_10000"] = _growth(
                [x * cl * r for x in left], [x * cr * l for x in right], c["months"], gaps(feed.BP))
        else:
            extension["at_10000"] = extended[-1]
        result["math_extension"] = extension
    return grid, result


def frontier(c):
    """Сопоставление на сетке и непрерывные области общего ухудшения"""
    levels, extra = {}, {}
    with localcontext() as ctx:
        ctx.prec = 140
        months = c["months"]
        feed.require(months > 0, "горизонт")
        cap = D("1.005") ** (D(months) / 12)
        for rate in feed.RATES:
            levels[str(rate)], extra[str(rate)] = _rate(c, rate, cap)
    return {"status": "OK", "levels": levels, "extra": extra}


def _show(bounds):
    low, high = _outward(*feed.bounds(bounds), places=5).values()
    return f"от {low} до {high}".replace(".", ",")


def study():
    cases = {c["id"]: frontier(c) for c in feed.cases()}
    primary = cases["STRICT/H-M"]
    main = primary["levels"]["10"]["0"]
    summary = {
        "id": "STRICT/H-M", "months": 270, "rate_bp": 10, "slip_bp": 0, **main,
        "stress_regions": primary["extra"]["10"]["regions"],
        "unchanged_0_100": sum(len(e["regions"]) == 1 for c in cases.values()
                               for e in c["extra"].values()),
        "comparisons": len(cases) * len(feed.RATES),
    }
    labels = {"NO_LEAD": "Слева не выше", "AT_OR_ABOVE_CAP": "От 0,5% в год",
              "BETWEEN": "Строго между 0 и 0,5%"}
    rows = []
    for period in feed.PERIODS:
        for pair in feed.PAIRS:
            row = cases[f"{period}/{pair}"]["levels"]["10"]["0"]
            rows.append([period, pair, _show(row["mean_bp"]), _show(row["year_pct"]),
                         labels.get(row["position"], "Неопределенно")])
    panel = {
        "title": "Сохраняется ли преимущество H над M после полной продажи?",
        "answer": ("За 270 месяцев по 28.06.2019 относительный рост H к M составил "
                   + _show(main["year_pct"]) + "% в год при ставке 10 б.п. на сторону"),
        "columns": ["Окно", "Пара", "Логарифм, б.п./мес.", "Относительный рост, %/год",
                    "Положение"],
        "rows": rows,
        "note": ("Продажа по отметке, комиссия 10 б.п. Отношение итогов слева и справа "
                 "за все месяцы с 31.12.1996. STRICT охватывает 270 месяцев, FLAT - 300 "
                 "по 31.12.2021 с условной заменой пропусков. Срок получения денег неизвестен"),
    }
    return {"cases": cases, "summary": summary, "panel": panel}
