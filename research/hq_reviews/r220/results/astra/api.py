"""R220. Квантильная потеря и рост двух исходных счетов"""

import sys
from decimal import Decimal as D, localcontext
from fractions import Fraction as F
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r220 import feed

WEIGHTS = ("EQUAL", "H", "B")
GROUPS = ("NINE", "THREE", "OTHER_SIX")
PERIOD = {"STRICT": "STRICT", "FLAT": "ALL"}
HALF = F(1, 2)


def _text(x):
    with localcontext() as ctx:
        ctx.prec = 80
        return format(D(x.numerator) / x.denominator, ".18f")


def _scores(ref, period):
    sample = {"STRICT": (270, 205), "ALL": (300, 235), "LATE": (30, 30)}
    values = {}
    for z in ref["forecast"]:
        if z["period"] != period:
            continue
        feed.require(
            (int(z["months"]), int(z["active"])) == sample[period], "срок прогноза"
        )
        key = z["weight"], z["group"]
        feed.require(key not in values, "повтор оценки")
        values[key] = tuple(F(D(z[k])) for k in ("H_bp", "B_bp", "MID_bp"))
    return values


def _gaps(triple):
    h, b, mid = triple
    feed.require(0 <= 2 * mid <= h + b and min(h, b) >= 0, "потеря")
    return min(h, b) - mid, max(h, b) - mid


def _band(ref, period):
    scores = _scores(ref, period)
    radii = {}
    for w in WEIGHTS:
        gain, span = _gaps(scores[w, "NINE"])
        # При нулевом выигрыше даже центр не проходит строгую проверку
        radii[w] = gain / (2 * span) if gain > 0 else F(0)
    r = min(radii.values())
    return {
        "empty": r == 0,
        "radius_num": r.numerator,
        "radius_den": r.denominator,
        "radius": _text(r),
        "open_low": _text(HALF - r),
        "open_high": _text(HALF + r),
        "limiting_weights": [w for w in WEIGHTS if radii[w] == r],
    }


def _weights(ref, period):
    scores = _scores(ref, period)
    weights, margins = {}, {}
    for w in WEIGHTS:
        triple = scores[w, "NINE"]
        h, b, _ = triple
        gain, span = _gaps(triple)
        margins[w] = gain - span / 5
        weights[w] = {
            "best_single": "H" if h < b else "B" if b < h else "TIE",
            "b_minus_h_bp": _text(b - h),
            "mid_gain_bp": _text(gain),
            "margin_bp": _text(margins[w]),
            "b_better_groups": sum(
                scores[w, g][1] < scores[w, g][0] for g in GROUPS
            ),
        }
    return weights, margins


def forecast(c, ref):
    """Сравнение на девяти уровнях при неизменных весах каждой схемы"""
    period = PERIOD[c["id"]]
    end, months, ready, _ = feed.SPECS[c["id"]]
    feed.require(
        (c["start"], c["end"], c["months"], c["ready"], c["fee_bp"])
        == (feed.START, end, months, ready, 3),
        "срок и тариф",
    )
    weights, margins = _weights(ref, period)
    winners = {v["best_single"] for v in weights.values()} - {"TIE"}
    best = "MIXED" if len(winners) > 1 else next(iter(winners), "TIE")
    least = min(margins.values())
    pair = c["pairs"]["B-H"]
    year = D(pair["year_pct"])
    return {
        "status": "OK",
        "months": months,
        "active": ready,
        "period": period,
        "weights": weights,
        "best_single": best,
        "min_margin_bp": _text(least),
        "min_margin_weights": [w for w in WEIGHTS if margins[w] == least],
        "pairs": {
            "B-H": {
                "year_pct": format(year, "f"),
                "delta_usd": format(D(pair["delta_usd"]), "f"),
                "lower_loss_worse_growth": sum(
                    v["best_single"] == "B" and year < 0 for v in weights.values()
                ),
            }
        },
    }


def _ru(x, digits):
    return format(D(x), f".{digits}f").replace(".", ",")


def _panel(cases, bands, late):
    rows = []
    for label, period, scores in (
        ("Основной, 205/270", "STRICT", cases["STRICT"]["weights"]),
        ("Последние 30/30", "LATE", late),
        ("С подстановками, 235/300", "ALL", cases["FLAT"]["weights"]),
    ):
        band = bands[period]
        lo, hi = (D(band[k]) * 100 for k in ("open_low", "open_high"))
        rows.append([
            label,
            str(sum(s["best_single"] == "B" for s in scores.values())),
            _ru(min(D(s["mid_gain_bp"]) for s in scores.values()), 4),
            _ru(min(D(s["margin_bp"]) for s in scores.values()), 4),
            "Пусто" if band["empty"] else f"{_ru(lo, 4)} - {_ru(hi, 4)}",
        ])
    pair = cases["STRICT"]["pairs"]["B-H"]
    return {
        "title": "Снижение ошибки прогноза и рост капитала",
        "answer": (
            f"За 270 месяцев B точнее H при {rows[0][1]} из 3 схем взвешивания. "
            f"Относительный рост B к H составил {_ru(pair['year_pct'], 3)}% в год. "
            "Капитал смеси не рассчитан"
        ),
        "columns": [
            "Выбор / все месяцы", "B точнее H, из 3", "Выигрыш 50/50, б.п.",
            "Запас 40-60%, б.п.", "Границы доли B, %",
        ],
        "rows": rows,
        "note": (
            "Ошибка по 9 квантилям за месяцы выбора акций. Выигрыш у лучшего из H и B "
            "и запас на отрезке показаны по минимуму из трех схем. Границы открытой "
            "полосы округлены. Последние 30 месяцев входят в 300 и оценены по известным исходам"
        ),
    }


def study():
    ref = feed.reference()
    cases = {c["id"]: forecast(c, ref) for c in feed.cases()}
    bands = {p: _band(ref, p) for p in ("STRICT", "LATE", "ALL")}
    late, _ = _weights(ref, "LATE")
    strict = cases["STRICT"]
    return {
        "cases": cases,
        "bridge": {"periods": bands, "late_weights": late, "mid_nav_usd": "UNKNOWN"},
        "summary": {
            "scope": "US_DEVELOPMENT_STRICT",
            "schemes": len(WEIGHTS),
            "min_margin_bp": strict["min_margin_bp"],
            "B-H": strict["pairs"]["B-H"],
            "late_empty": bands["LATE"]["empty"],
            "mid_nav_usd": "UNKNOWN",
        },
        "panel": _panel(cases, bands, late),
    }
