"""R203. Один сигнал, исполнения и последующий учет в архиве целых акций"""

from fractions import Fraction as Q
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
INPUTS = tuple(
    f"research/hq_reviews/r179/acceptance/output/{file}.csv"
    for file in ("positions", "periods", "journal")
)
USD = 1000000
CENT = 10000
BOOKS = ("H", "B", "M")
PAIRS = (("B", "H"), ("H", "M"), ("B", "M"))
FIRST_SCENARIO = "2020-06-12"
PASS, UNKNOWN = "PASS", "UNKNOWN"


def require(ok, why):
    if not ok:
        raise ValueError("STOP " + why)


def bp(amount, capital):
    require(type(capital) is int and capital > 0, "начальный капитал")
    return Q(amount * 10000, capital)


def _load(stage):
    return json.loads((HERE / "shared" / (stage + ".json")).read_text(encoding="utf-8"))


def plans():
    """Только сведения на сигнале, без следующей цены и исполнения"""
    return _load("plans")


def replies():
    """Исполнения, отказы и комиссии для поданных заявок"""
    return _load("replies")


def endings():
    """Проводки периода и доступные отметки его конца"""
    return _load("endings")


def combine(p, r, z):
    require(p["id"] == r["id"] == z["id"], "разные пакеты")
    require(p["signal"] < r["execution"] <= z["end"], "последовательность")
    require(
        {k for k, v in p["positions"].items() if v["sent"]} == set(r["fills"]), "ответы"
    )
    require(set(p["positions"]) == set(z["marks"]), "ключи отметок")
    return dict(p, **{k: v for t in (r, z) for k, v in t.items() if k != "id"})


def cases():
    ps, rs, zs = plans(), replies(), endings()
    require(len(ps) == 36 and ps.keys() == rs.keys() == zs.keys(), "состав")
    for key in sorted(ps):
        require(key == ps[key]["id"], "ключ")
        yield combine(ps[key], rs[key], zs[key])


def lines(c):
    """Положительное количество для покупки. Цена пропуска не подставляется"""
    for name, p in sorted(c["positions"].items()):
        v = c["fills"].get(name)
        require((v is not None) == bool(p["sent"]), "полнота подачи")
        yield dict(
            p,
            security=name,
            n=p["target"] - p["held"],
            q=v["q"] if v else 0,
            price=v["price"] if v else None,
            fee=v["fee"] if v else 0,
            v=c["marks"][name],
        )
