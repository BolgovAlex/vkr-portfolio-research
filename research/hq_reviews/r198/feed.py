"""Данные учебного шага только после закрытия, без выбора новых сделок"""

from pathlib import Path
from fractions import Fraction as Q
from r184.feed import (
    read,
    integer,
    require,
    exact,
    CENT,
    USD,
    FEE_BP,
    check_state,
    check_bar,
    snapshot,
)

HERE = Path(__file__).resolve().parent
FILE = HERE / "shared" / "closed.json"
INPUTS = tuple(
    "research/hq_reviews/" + n
    for n in (
        "r184/feed.py",
        "r184/shared/open.json",
        "r185/feed.py",
        "r185/shared/plan.json",
        "r185/shared/sales.json",
        "r185/shared/buys.json",
        "r185/shared/close.json",
    )
)
STAGES = ("HOLD", "SALES", "DONE")
MODELS = ("H", "B", "M")
MODES = ("full", "half", "none")


def ratio(q):
    require(type(q) in (int, Q), "точность числа")
    return str(q)


def validate(s):
    exact(
        s,
        (
            "step",
            "cash",
            "old",
            "claims",
            "marks",
            "nav",
            "active",
            "next",
            "credits",
            "dividends",
            "sales",
            "buys",
        ),
    )
    old = s["old"]
    require(
        check_state(s["step"], s["cash"], old, s["claims"], s["marks"])
        == integer(s["nav"], 1),
        "капитал",
    )
    check_bar({k: s[k] for k in ("step", "active", "marks")}, s["step"])
    check_bar(s["next"], s["step"] + 1, s["marks"].keys())
    exact(s["credits"], s["claims"])
    exact(s["dividends"], old)
    for value in s["credits"].values():
        require(value is not None, "погашение", "UNKNOWN")
        require(type(value) is bool, "признак выплаты")
    for value in s["dividends"].values():
        integer(value)
    for field in ("sales", "buys"):
        rows = s[field]
        require(rows is not None, "нет стороны", "UNKNOWN")
        require(type(rows) is dict and rows.keys() <= s["marks"].keys(), "выпуск")
        for name, line in rows.items():
            exact(line, ("qty", "price", "net", "fee"))
            q = line["qty"]
            require(q is not None, "количество", "UNKNOWN")
            require(
                type(q) is int
                and (q > 0 if field == "buys" else -old.get(name, 0) <= q < 0),
                "объем",
            )
            nominal = q * integer(line["price"], 1)
            fee = FEE_BP * abs(nominal)
            require(
                integer(line["fee"]) == fee
                and type(line["net"]) is int
                and line["net"] == -nominal * CENT - fee,
                "сумма сделки",
            )
    require(s["sales"].keys().isdisjoint(s["buys"]), "оборот по одному имени")
    require(
        s["cash"] + sum(v["net"] for v in s["buys"].values()) >= 0,
        "покупки из свободных денег",
    )


def extract(state):
    """Получает проверенное закрытие от программы, пропускает строки с явным отказом"""
    require("close" in state, "нужно закрытие", "UNKNOWN")
    book = state["book"]
    s = snapshot(book)
    s["active"] = book["history"][-1]["active"]
    data = state["close"]["reply"]["data"]
    require(data["step"] == s["step"], "шаг проводок")
    for k in ("next", "credits", "dividends"):
        s[k] = data[k]
    for side in ("sales", "buys"):
        rows = state[side][side]
        s[side] = {k: v for k, v in rows.items() if v["qty"] != 0}
    validate(s)
    return s


def trades(s, stage):
    require(stage in STAGES, "вариант")
    if stage == "HOLD":
        return {}
    if stage == "SALES":
        return dict(s["sales"])
    return s["sales"] | s["buys"]


def positions(s, stage):
    held = s["old"].copy()
    for name, row in trades(s, stage).items():
        held[name] = held.get(name, 0) + row["qty"]
    return {k: v for k, v in held.items() if v}


def reduced(s, kept):
    """Зафиксировать меньшие покупки по прежним ценам. Отсутствие имени означает ноль"""
    validate(s)
    require(isinstance(kept, dict) and kept.keys() <= s["buys"].keys(), "имена покупок")
    buys = {}
    for name, q in kept.items():
        row = s["buys"][name]
        require(integer(q) <= row["qty"], "размер покупки")
        if q:
            nominal = q * row["price"]
            fee = FEE_BP * nominal
            buys[name] = dict(
                qty=q, price=row["price"], fee=fee, net=-nominal * CENT - fee
            )
    result = dict(s, buys=buys)
    validate(result)
    return result


def cases():
    cases = read(FILE)
    exact(cases, [f"{m}/{mode}" for m in MODELS for mode in MODES])
    for key, s in cases.items():
        validate(s)
        yield key, s
