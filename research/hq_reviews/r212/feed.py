"""R212. Внешние границы по опубликованному обороту при неизменных долях после затрат"""

import json
from pathlib import Path
from decimal import Decimal as D, localcontext

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
INPUTS = tuple(
    "research/hq_reviews/" + n
    for n in (
        "r133/results/sol_2/output/horizons.csv",
        "r132/results/sol_1/output/accounts.csv",
        "r134/results/sol_2/output/intervals.csv",
    )
)
RATES = (0, 3, 5, 10, 25, 50)
PAIRS = ("H-M", "B-H", "H-E")
PERIODS = {"STRICT": (270, "2019-06-28", 205), "FLAT": (300, "2021-12-31", 235)}
BP = D(10000)
G = D("0.0003")
PAD = D("1e-8")
with localcontext() as ctx:
    ctx.prec = 55
    DELTA = D("1.005").ln() * BP / 12


def require(ok, why):
    if not ok:
        raise ValueError("STOP " + why)


def cases():
    return json.loads((HERE / "shared/fee.json").read_bytes())


def limit(flow, n, fee_bp, base_bp=3):
    """Границы суммы ln(A_f/A_g) и нормированного оборота при новой комиссии"""
    require(
        type(n) is int
        and n > 0
        and 0 <= flow <= 2 * n
        and 0 <= fee_bp <= 50
        and 0 <= base_bp <= 50,
        "область оборота",
    )
    with localcontext() as ctx:
        ctx.prec = 55
        f, g = D(fee_bp) / BP, D(base_bp) / BP
        a, b = sorted(((g - f) / (1 + f), (g - f) / ((1 - f) * (1 - 2 * g))))
        lower = flow / 2 * (1 + 2 * a).ln()
        upper = D(n) * (1 + b * flow / n).ln()
        width = abs(g - f) / (1 - f)
        require(lower <= upper, "граница логарифма")
        return {
            "lo": lower,
            "hi": upper,
            "turn_lo": flow * (1 - width),
            "turn_hi": flow * (1 + width),
        }


def band(account, n, fee_bp):
    """Охват исходных округлений отдельно от неопределенности помесячных оборотов"""
    with localcontext() as ctx:
        ctx.prec = 55
        v, t = D(account["nav"]), D(account["turnover"])
        require(v > 0, "положительный капитал")
        r = limit(t, n, fee_bp)
        return dict(
            nav_lo=v * (r["lo"] - PAD).exp(),
            nav_hi=v * (r["hi"] + PAD).exp(),
            turn_lo=max(D(0), r["turn_lo"] - PAD),
            turn_hi=min(D(2 * n), r["turn_hi"] + PAD),
        )
