"""R213. Условная продажа остатка акций на последней отметке"""

from decimal import Decimal as D, localcontext
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
INPUTS = (
    "research/hq_reviews/r133/results/sol_2/output/horizons.csv",
    "research/hq_reviews/r212/acceptance/output/summary.csv",
)
PERIODS = {"STRICT": (270, "2019-06-28", 205), "FLAT": (300, "2021-12-31", 235)}
PAIRS = ("H-M", "B-H", "H-E")
RATES = (0, 3, 5, 10, 25, 50)
SLIPS = (0, 1, 5, 10, 25, 50, 100)
WITHDRAWALS = (50, 80, 100)
BP = D(10000)
with localcontext() as ctx:
    ctx.prec = 55
    DELTA = D("1.005").ln() * BP / 12


def require(ok, why):
    if not ok:
        raise ValueError("STOP " + why)


def cases():
    return json.loads((HERE / "shared/close.json").read_bytes())


def bounds(b):
    lo, hi = D(b["low"]), D(b["high"])
    require(lo.is_finite() and hi.is_finite() and lo <= hi, "границы")
    return lo, hi


def delta(left, right):
    return left[0] - right[1], left[1] - right[0]


def close(c, side, rate, slip):
    """Диапазоны USD при общем масштабе капитала внутри счета"""
    require(side in ("left", "right") and rate in RATES and slip in SLIPS, "сетка")
    with localcontext() as ctx:
        ctx.prec = 55
        account = c[side]
        v, cash = D(account["nav3_usd"]), D(account["cash3_usd"])
        bounds_usd = bounds(c["levels"][str(rate)][side + "_usd"])
        require(v > 0 and 0 <= cash <= v and bounds_usd[0] > 0, "заключительная оценка")
        weight = (v - cash) / v
        f, s = D(rate) / BP, D(slip) / BP
        sold = weight * (1 - s)
        due = sold * (1 - f)
        factor = 1 - weight + due
        require(0 < factor <= 1, "остаток после продажи")

        def usd(mult):
            return tuple(x * mult for x in bounds_usd)

        return dict(
            weight=weight,
            factor=factor,
            nav_usd=bounds_usd,
            cash_usd=usd(1 - weight),
            stocks_usd=usd(weight),
            sale_usd=usd(sold),
            slip_usd=usd(weight * s),
            fee_usd=usd(sold * f),
            due_usd=usd(due),
            loss_usd=usd(1 - factor),
            after_usd=usd(factor),
        )
