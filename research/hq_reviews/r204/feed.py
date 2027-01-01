"""R204. Отделение плана TEST от разрешенной очереди, исполнений и закрытия"""

from fractions import Fraction as Q
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
USD, CENT, FEE_BP = 1000000, 10000, 3
MODELS = ("H", "B", "M")
MODES = ("full", "half", "none", "guard", "guard_half", "guard_none")
ROLES = ("astra", "sol_1", "sol_2", "sol_3", "sol_4")
INPUTS = tuple(
    "research/hq_reviews/" + f
    for f in (
        "r113/learn.py",
        "r105/results/astra/kelly.py",
        "r105/results/sol_1/markowitz.py",
        "r105/results/sol_4/execution.py",
        *(f"r{i}/feed.py" for i in (184, 185, 199)),
        *(f"r{i}/results/{r}/api.py" for i in (184, 199) for r in ROLES),
        "r184/acceptance/app.py",
        "r184/shared/open.json",
        "r199/acceptance/app.py",
        *(f"r185/shared/{step}.json" for step in ("plan", "sales", "buys", "close")),
        "r200/shared/buys.json",
        "r200/shared/close.json",
    )
)


def require(ok, why):
    if not ok:
        raise ValueError("STOP " + why)


def bp(amount, capital):
    require(type(capital) is int and capital > 0, "начальный капитал")
    return Q(amount * 10000, capital)


def _load(stage):
    return json.loads((HERE / "shared" / (stage + ".json")).read_text(encoding="utf-8"))


def plans():
    return _load("plans")


def queues():
    return _load("queues")


def responses():
    return _load("responses")


def endings():
    return _load("endings")


def combine(p, g, r, z):
    require(
        p["model"] == g["model"] and g["queue"] == r["queue"] and r["id"] == z["id"],
        "связь ответов",
    )
    require(p["step"] + 1 == z["next_step"], "порядок")
    require(set(p["orders"]) == set(g["approved"]) == set(r["fills"]), "состав")
    require(
        all(r["fills"][k] == v for k, v in g["sales"].items()), "подтверждение продажи"
    )
    return {**p, **g, **r, **z}


def cases():
    ps, gs, rs, zs = plans(), queues(), responses(), endings()
    require(
        len(ps) == 3 and len(gs) == 12 and len(rs) == 18 and set(rs) == set(zs),
        "панель",
    )
    for key in sorted(rs):
        r = rs[key]
        g = gs[r["queue"]]
        yield combine(ps[g["model"]], g, r, zs[key])


def lines(c):
    for k, o in sorted(c["orders"].items()):
        yield dict(
            security=k, **o, **c["approved"][k], **c["fills"][k], v=c["marks"].get(k)
        )
