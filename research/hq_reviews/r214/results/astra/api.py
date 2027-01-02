"""Гарантия по трем опубликованным потерям одноименных квантилей"""

from decimal import Decimal as D, ROUND_FLOOR, localcontext
from fractions import Fraction
from pathlib import Path
import sys

REVIEWS = str(Path(__file__).resolve().parents[3])
if REVIEWS not in sys.path:
    sys.path.insert(0, REVIEWS)
from r214 import feed


def _decimal(value):
    with localcontext() as ctx:
        ctx.prec = 60
        return format(D(value.numerator) / value.denominator, "f")


def _interval(low=None, high=None):
    if low is None or high is None or low >= high:
        return {"empty": True, "low": None, "high": None, "width": "0"}
    return {
        "empty": False,
        "low": _decimal(low), "high": _decimal(high),
        "include_low": False, "include_high": False,
        "low_exact": str(low), "high_exact": str(high),
        "width": _decimal(high - low),
    }


def _group(nodes, levels):
    # Суммируем до деления на число уровней, чтобы сохранить точные корни
    totals = {m: sum(nodes[q][m] for q in levels) for m in feed.MODELS}
    h, b, mid = (Fraction(totals[m]) for m in ("H", "B", "MID"))
    best = min(h, b)
    if mid < best:
        low = (h - best) / (2 * (h - mid))
        high = 1 - (b - best) / (2 * (b - mid))
        interval = _interval(low, high)
    else:
        interval = _interval()

    # Обе хорды однородны по потерям, знаменатель для всех моделей общий
    bounds = {str(a): Fraction(feed.chord(totals, a)) for a in feed.CONTROL}
    worst = max(bounds.values())
    margin = (best - worst) / len(levels)
    return {
        "interval": interval,
        "mid_gain_bp": _decimal((best - mid) / len(levels)),
        "control_margin_bp": _decimal(margin),
        "limiting_alpha": [a for a, bound in bounds.items() if bound == worst],
        "decision": "PASS" if margin > 0 else "NO_GUARANTEE",
    }


def certificate(c):
    """Положительный запас гарантирует выигрыш на всем контрольном отрезке"""
    with localcontext() as ctx:
        ctx.prec = 70
        nodes = {}
        for q in feed.QUANTILES:
            v = {m: D(c["nodes"][str(q)][m + "_bp"]) for m in feed.MODELS}
            feed.require(all(x.is_finite() and x >= 0 for x in v.values())
                         and 2 * v["MID"] <= v["H"] + v["B"], "потеря уровня")
            nodes[q] = v
        groups = {name: _group(nodes, levels) for name, levels in feed.GROUPS.items()}
    return {"status": "OK", "groups": groups}


def _intersection(by_weight):
    intervals = {w: g["interval"] for w, g in by_weight.items()}
    empty = [w for w, i in intervals.items() if i["empty"]]
    if empty:
        area = _interval()
        limits = {"empty_weights": empty}
    else:
        lo = {w: Fraction(i["low_exact"]) for w, i in intervals.items()}
        hi = {w: Fraction(i["high_exact"]) for w, i in intervals.items()}
        left, right = max(lo.values()), min(hi.values())
        area = _interval(left, right)
        limits = {
            "low_weights": [w for w in lo if lo[w] == left],
            "high_weights": [w for w in hi if hi[w] == right],
        }

    margin = min(D(g["control_margin_bp"]) for g in by_weight.values())
    controls = {w: g["limiting_alpha"] for w, g in by_weight.items()
                if D(g["control_margin_bp"]) == margin}
    return {
        "interval": area, **limits,
        "control_margin_bp": format(margin, "f"), "control_limits": controls,
        "decision": "PASS" if margin > 0 else "NO_GUARANTEE",
    }


def _display(value, scale=1, floor=False):
    with localcontext() as ctx:
        ctx.prec = 70
        if floor:
            ctx.rounding = ROUND_FLOOR
        return format(D(value) * scale, ".4f").replace(".", ",")


def _panel(results):
    names = {"NINE": "Все 9", "THREE": "5, 50, 95%", "OTHER_SIX": "Остальные 6"}
    rows = []
    for period, groups in results.items():
        for name, label in names.items():
            group = groups[name]
            area = group["interval"]
            span = "Пусто" if area["empty"] else (
                _display(area["low"], 100) + " - " + _display(area["high"], 100))
            rows.append([f"{period}, {feed.PERIODS[period][1]}", label, span,
                         _display(area["width"], 100), _display(group["control_margin_bp"], floor=True)])
    minimum = _display(results["STRICT"]["NINE"]["control_margin_bp"], floor=True)
    return {
        "title": "При какой доле бустинга смесь точнее обоих прогнозов?",
        "answer": ("На 205 активных месяцах по 28.06.2019 при доле B от 40 до 60% "
                   f"гарантированное снижение потери девяти квантилей - не менее {minimum} б.п."),
        "columns": ["Окно, активных мес.", "Квантили", "Границы доли B, %",
                    "Ширина, п.п.", "Запас при 40-60%, б.п."],
        "rows": rows,
        "note": ("Общая область для трех схем весов. Границы округлены и исключены. "
                 "Активные месяцы имеют равный вес, пропуски исключены. Отрицательный запас означает "
                 "отсутствие гарантии. Рост счета смеси неизвестен"),
    }


def study():
    cases = {}
    for c in feed.cases():
        key = c["id"]
        period, weight = c["period"], c["weight"]
        feed.require(period in feed.PERIODS and weight in feed.WEIGHTS
                     and key == f"{period}/{weight}" and key not in cases
                     and (c["months"], c["active"], c["end"]) == feed.PERIODS[period],
                     "схема и окно")
        cases[key] = certificate(c)
    feed.require(len(cases) == len(feed.PERIODS) * len(feed.WEIGHTS), "полнота")
    intersections = {
        p: {g: _intersection({w: cases[f"{p}/{w}"]["groups"][g] for w in feed.WEIGHTS})
            for g in feed.GROUPS}
        for p in feed.PERIODS
    }
    summary = {
        "primary": "STRICT/NINE",
        "intersections": intersections,
        "late": "За 30 поздних месяцев веса бумаг пересчитаны по известным исходам",
        "all": "В 235 активных месяцев ALL входят оба окна, независимой проверки нет",
        "mixture_growth": {"status": "UNKNOWN",
                           "reason": "Сочетание квантилей не задает торговую историю"},
    }
    return {"cases": cases, "summary": summary, "panel": _panel(intersections)}
