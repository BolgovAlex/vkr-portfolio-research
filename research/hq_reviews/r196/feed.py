"""Остатки TEST, продажи без запаса и точные ограничения на послеоперационную оценку"""

from pathlib import Path
from r195 import feed as previous
from r195.results.sol_2.api import project
from r195.feed import CENT, USD, FEE_BP, RULES, require, integer, sells, cost, quote

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
FILE = HERE / "shared" / "controls.json"
INPUTS = tuple(
    "research/hq_reviews/" + n
    for n in (
        "r184/feed.py",
        "r195/feed.py",
        "r195/shared/accounts.json",
        "r195/results/sol_2/api.py",
        "r195/acceptance/output/choices.csv",
    )
)
BAND = 10
DEN = 10000
RADII = (100, 0, 10, 500)


def validate(s, rule, r, deposit=0):
    previous.validate(s)
    require(rule is not None, "нет режима", "UNKNOWN")
    require(rule in RULES, "режим")
    require(integer(r) < DEN, "радиус")
    require(integer(deposit) % CENT == 0, "взнос")


def required(s, rule):
    return {
        k: q
        for k, q in sorted(s["old"].items())
        if rule == "exit" and k not in s["active"]
    }


def evaluate(s, rule, r, x, deposit=0):
    """Точные запасы в миллионных USD, умноженные на DEN"""
    validate(s, rule, r, deposit)
    p = project(s, rule, BAND, x, deposit)
    require(p["status"] == "PASS" and p["residual"] == 0 and p["nav"] > 0, "расчет")
    nav, e = p["nav"], p["equity"]
    values = {k: q * s["marks"][k] * CENT for k, q in p["held"].items()}
    margins = {k: DEN * (nav - 10 * v) - r * (e + 8 * v) for k, v in values.items()}
    margins["TOTAL"] = DEN * (4 * nav - 5 * e) - r * e
    return dict(
        nav=nav,
        equity=e,
        values=values,
        margins=margins,
        turnover=p["turnover"],
        loss=p["slippage"] + p["fee"],
        exit_ok=p["exit_ok"],
        ok=p["exit_ok"] and min(margins.values()) >= 0,
    )


def objective(s, x):
    sells(s, x)
    keys = sorted(s["old"])
    return (
        sum(s["marks"][k] * CENT * q for k, q in x.items()),
        sum(cost(s["marks"][k], BAND) * q for k, q in x.items()),
        tuple(x.get(k, 0) for k in keys),
    )


def cases():
    accounts = previous.accounts()
    controls = previous.account.read(FILE)
    previous.account.exact(
        controls, [f"{path}/{rule}" for path in accounts for rule in RULES]
    )
    for path, s in accounts.items():
        for rule in RULES:
            name = f"{path}/{rule}"
            base = controls[name]
            sells(s, base)
            for r in RADII:
                yield f"{name}/{r}", s, rule, r, base
