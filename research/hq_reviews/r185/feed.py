"""Подготовленные этапы TEST. Данные будущей стадии открываются только по запросу"""

from pathlib import Path
from r184 import feed as source
from r184.feed import CENT, USD, require, integer, read, exact, snapshot

HERE = Path(__file__).resolve().parent
VERSION = "TEST-185"
MODELS = ("H", "B", "M")
MODES = ("full", "half", "none")
INPUTS = (
    *source.INPUTS,
    "r184/feed.py",
    "r184/acceptance/app.py",
    *(
        f"r184/results/{role}/api.py"
        for role in ("astra", "sol_1", "sol_2", "sol_3", "sol_4")
    ),
    "r184/shared/open.json",
    "r184/shared/close.json",
    "r184/acceptance/output/paths.csv",
)


def _doc(name):
    return read(HERE / "shared" / (name + ".json"))


def plan(model):
    require(model in MODELS, "метод")
    return dict(book=source.initial(), model=model, **_doc("plan"))


def sold(model, mode):
    require(mode in MODES, "исполнение")
    return dict(**plan(model), sales=_doc("sales")[model][mode])


def traded(model, mode):
    return dict(**sold(model, mode), buys=_doc("buys")[model][mode])


def closed(model, mode):
    data = traded(model, mode)
    close = _doc("close")[model][mode]
    result = close["result"]
    result["book"]["history"] = [
        *data["book"]["history"][1:],
        close["reply"]["data"]["next"],
    ]
    return dict(**data, close=close)


def stage(state):
    return next((k for k in ("close", "buys", "sales") if k in state), "plan")


def choice(state):
    return state["choices"][state["model"]]
