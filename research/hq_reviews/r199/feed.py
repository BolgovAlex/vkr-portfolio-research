"""Ограничение очереди после продаж, до ответов на покупки и следующего среза"""

from fractions import Fraction as Q
from pathlib import Path
from r184.feed import read, integer, require, exact, CENT, USD, FEE_BP, snapshot, ISSUE
from r184.results.sol_1.api import guard

HERE = Path(__file__).resolve().parent
FILE = HERE / "shared" / "pending.json"
INPUTS = tuple(
    "research/hq_reviews/" + n
    for n in (
        "r184/feed.py",
        "r184/shared/open.json",
        "r185/feed.py",
        "r185/shared/plan.json",
        "r185/shared/sales.json",
        "r105/results/sol_1/markowitz.py",
        "r184/results/sol_1/api.py",
    )
)
MODELS = ("H", "B", "M")
MODES = ("full", "half", "none")
RADII = (100, 0, 10, 500)
DEN = 10000


def ratio(q):
    require(type(q) in (int, Q), "точность числа")
    return str(q)


def validate(s, r, deposit=0):
    exact(s, ("step", "cash", "old", "claims", "marks", "nav", "buys"))
    integer(s["step"], 72)
    require(integer(r) < DEN and integer(deposit) % CENT == 0, "радиус или взнос")
    for k in ("marks", "old", "buys"):
        require(s[k] is not None, "нет сведений", "UNKNOWN")
        require(type(s[k]) is dict, "состав")
    require(
        (s["old"].keys() | s["buys"].keys()) <= s["marks"].keys(), "нет цены", "UNKNOWN"
    )
    for n, p in s["marks"].items():
        require(type(n) is str and ISSUE.fullmatch(n), "имя")
        integer(p, 1)
    amount = sum(integer(q, 1) * s["marks"][k] * CENT for k, q in s["old"].items())
    require(
        integer(s["nav"], 1) == amount + integer(s["cash"]) + integer(s["claims"]),
        "капитал",
    )
    for k, v in s["buys"].items():
        require(type(v) is list and len(v) == 2, "строка покупки")
        integer(v[0], 1)
        require(integer(v[1], 1) >= s["marks"][k], "лимит ниже отметки")


def extract(state):
    require(
        "sales" in state and "buys" not in state and "close" not in state,
        "нужен этап после продаж",
    )
    t = snapshot(state["book"])
    packet = state["sales"]
    orders = state["choices"][state["model"]]["ticket"]
    verified = guard(t, orders, packet["sales"])
    require(verified == packet["guard"], "очередь")
    held = t["old"].copy()
    claims = sum(t["claims"].values())
    for name, row in packet["sales"].items():
        held[name] += row["qty"]
        claims += row["net"]
    s = dict(
        t,
        old={k: v for k, v in held.items() if v},
        claims=claims,
        nav=verified["nav_sales"],
        buys=verified["buys"],
    )
    validate(s, 0)
    return s


def initial(s):
    return {k: v[0] for k, v in s["buys"].items()}


def quantities(s, x):
    require(x is not None, "нет количеств", "UNKNOWN")
    require(type(x) is dict and x.keys() <= s["buys"].keys(), "покупки")
    for name, n in x.items():
        require(integer(n, 1) <= s["buys"][name][0], "количество")


def objective(s, x):
    quantities(s, x)
    v = sum(q * s["marks"][k] * CENT for k, q in x.items())
    reserve = sum(q * s["buys"][k][1] * (CENT + FEE_BP) for k, q in x.items())
    return -v, reserve, tuple(x.get(k, 0) for k in sorted(s["buys"]))


def evaluate(s, r, x, deposit=0):
    """Полное получение по лимитам и независимое изменение отметок остатка"""
    validate(s, r, deposit)
    minus, reserve, _ = objective(s, x)
    held = s["old"].copy()
    for name, q in x.items():
        held[name] = held.get(name, 0) + q
    v = {k: q * s["marks"][k] * CENT for k, q in held.items()}
    equity = sum(v.values())
    cash = s["cash"] + deposit - reserve
    nav = s["nav"] + deposit - reserve - minus
    margins = {
        k: DEN * (nav - 10 * val) - r * (equity + 8 * val) for k, val in v.items()
    }
    margins["TOTAL"] = DEN * (4 * nav - 5 * equity) - r * equity
    require(nav == equity + cash + s["claims"], "проверка счета")
    return dict(
        ok=cash >= 0 and nav > 0 and min(margins.values()) >= 0,
        nav=nav,
        values=v,
        equity=equity,
        margins=margins,
        free=cash,
        reserve=reserve,
        turnover=-minus,
    )


def cases():
    cases = read(FILE)
    exact(cases, [f"{m}/{mode}" for m in MODELS for mode in MODES])
    for key, s in cases.items():
        for r in RADII:
            validate(s, r)
            yield f"{key}/{r}", s, r
