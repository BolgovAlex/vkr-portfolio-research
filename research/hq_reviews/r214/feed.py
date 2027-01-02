"""R214. Опубликованные оценки квантилей и совместные счетчики побед"""

import json
from decimal import Decimal as D, localcontext
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
INPUTS = tuple(
    "research/hq_reviews/r134/results/astra/output/" + name + ".csv"
    for name in ("quality", "mass", "directions", "capital", "ranks")
)
PERIODS = {
    "STRICT": (270, 205, "2019-06-28"),
    "LATE": (30, 30, "2021-12-31"),
    "ALL": (300, 235, "2021-12-31"),
}
WEIGHTS = ("EQUAL", "H", "B")
MODELS = ("H", "B", "MID")
QUANTILES = (1, 5, 10, 25, 50, 75, 90, 95, 99)
GROUPS = {"THREE": (5, 50, 95), "OTHER_SIX": (1, 10, 25, 75, 90, 99), "NINE": QUANTILES}
LABELS = ("B", "H", "tie")
CONTROL = (D("0.4"), D("0.6"))
TOL = D("1e-9")


def require(ok, why):
    if not ok:
        raise ValueError("STOP " + why)


def cases():
    return json.loads((HERE / "shared/forecasts.json").read_bytes())


def losses(c, group="NINE"):
    """Равная масса уровней по опубликованным одиночным значениям"""
    levels = GROUPS[group]
    with localcontext() as ctx:
        ctx.prec = 55
        return {
            m: sum(D(c["nodes"][str(q)][m + "_bp"]) for q in levels) / len(levels)
            for m in MODELS
        }


def chord(values, alpha):
    """Верхняя граница средней потери линейной комбинации одноименных квантилей"""
    a = D(alpha)
    require(a.is_finite() and 0 <= a <= 1, "доля B")
    h, b, mid = (D(values[k]) for k in MODELS)
    with localcontext() as ctx:
        ctx.prec = 55
        require(min(h, b, mid) >= 0 and mid <= (h + b) / 2 + TOL, "выпуклость")
        if a <= D("0.5"):
            return (1 - 2 * a) * h + 2 * a * mid
        return (2 * a - 1) * b + 2 * (1 - a) * mid
