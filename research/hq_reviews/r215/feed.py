"""R215. Сопоставимые счета США, опубликованные оценки и связи пар"""

import json
from decimal import Decimal as D, localcontext
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
INPUTS = tuple(
    "research/hq_reviews/" + n
    for n in (
        "r133/results/sol_2/output/horizons.csv",
        "r133/results/sol_2/output/years.csv",
        "r132/results/sol_1/output/accounts.csv",
        "r134/results/sol_2/output/intervals.csv",
        "r134/results/sol_2/output/decomposition.csv",
        "r212/acceptance/output/summary.csv",
    )
)
PERIODS = {"STRICT": (270, 205, "2019-06-28"), "FLAT": (300, 235, "2021-12-31")}
BOOKS = ("H", "B", "M", "E")
DIRECT = ("B-H", "H-M", "H-E")
ROUTES = {
    "B-M": {"B-H": 1, "H-M": 1},
    "H-M": {"H-M": 1},
    "B-H": {"B-H": 1},
    "H-E": {"H-E": 1},
    "B-E": {"B-H": 1, "H-E": 1},
    "M-E": {"H-E": 1, "H-M": -1},
}
PAIRS = tuple(ROUTES)
SLIPS = (0, 1, 5, 10, 25, 50, 100)
BLOCKS = (6, 3, 12)
START = "1996-12-31"
BP = D(10000)
with localcontext() as ctx:
    ctx.prec = 55
    DELTA = D("1.005").ln() * BP / 12


def require(ok, why):
    if not ok:
        raise ValueError("STOP " + why)


def cases():
    return json.loads((HERE / "shared/history.json").read_bytes())


def relative(left, right, months):
    """Отношение двух счетов с одинаковым началом на одном сроке"""
    with localcontext() as ctx:
        ctx.prec = 55
        a, b = D(left), D(right)
        require(min(a, b) > 0 and months > 0, "область сравнения")
        log_ratio = (a / b).ln()
        return dict(
            delta_usd=a - b,
            total_log_bp=log_ratio * BP,
            mean_bp=log_ratio * BP / months,
            year_pct=((log_ratio * 12 / months).exp() - 1) * 100,
        )


def compare(c, pair):
    """Разности по трем численным критериям на исходной ставке 3 б.п."""
    require(pair in PAIRS, "пара")
    with localcontext() as ctx:
        ctx.prec = 55
        a, b = (c["books"][k] for k in pair.split("-"))
        return dict(
            relative(a["nav_usd"], b["nav_usd"], c["months"]),
            turn_pp=(D(a["turnover"]) - D(b["turnover"])) * 1200 / c["months"],
            dd_pp=100 * (D(a["max_drawdown"]) - D(b["max_drawdown"])),
        )
