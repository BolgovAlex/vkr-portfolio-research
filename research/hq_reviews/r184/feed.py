"""Общий формат вымышленного счета. История и ответы хранятся отдельно"""

import json
from pathlib import Path
import re

HERE = Path(__file__).resolve().parent
VERSION = "TEST-184"
CENT = 10_000
USD = 1_000_000
FEE_BP = 3
BAND_BP = 10
INPUTS = (
    "r113/learn.py",
    "r105/results/astra/kelly.py",
    "r105/results/sol_1/markowitz.py",
    "r105/results/sol_4/execution.py",
)
ISSUE = re.compile(r"TEST_[A-Z0-9_]+")
CLAIM = re.compile(r"(0|[1-9][0-9]*)/[DS]/(TEST_[A-Z0-9_]+)")


def require(ok, label, kind="STOP"):
    if not ok:
        raise ValueError(kind + " " + label)


def integer(value, minimum=0):
    require(value is not None, "нет числа", "UNKNOWN")
    require(type(value) is int and value >= minimum, "диапазон целого")
    return value


def unique(items):
    result = {}
    for k, v in items:
        require(k not in result, "повтор поля")
        result[k] = v
    return result


def _invalid(_):
    raise ValueError("STOP нецелое число")


def read(path):
    try:
        return json.loads(
            Path(path).read_text(encoding="utf-8"),
            object_pairs_hook=unique,
            parse_float=_invalid,
            parse_constant=_invalid,
        )
    except FileNotFoundError:
        raise ValueError("UNKNOWN нет документа") from None
    except (OSError, UnicodeError, json.JSONDecodeError):
        raise ValueError("STOP чтение документа") from None


def exact(obj, keys):
    require(obj is not None, "нет документа", "UNKNOWN")
    require(type(obj) is dict, "объект")
    require(set(keys) <= obj.keys(), "неполные поля", "UNKNOWN")
    require(set(keys) == obj.keys(), "дополнительные поля")


def check_bar(bar, t, universe=None):
    exact(bar, ("step", "active", "marks"))
    require(integer(bar["step"]) == t, "порядок срезов")
    marks = bar["marks"]
    active = bar["active"]
    require(marks is not None and active is not None, "срез", "UNKNOWN")
    require(type(marks) is dict and type(active) is list, "формат среза")
    for k, v in marks.items():
        require(isinstance(k, str) and ISSUE.fullmatch(k), "ключ TEST")
        integer(v, 1)
    if universe is not None:
        exact(marks, universe)
    require(
        all(isinstance(k, str) and ISSUE.fullmatch(k) for k in active), "состав TEST"
    )
    require(len(set(active)) == len(active), "повтор в составе")
    require(set(active) <= marks.keys(), "цены состава", "UNKNOWN")


def check_state(step, cash, old, claims, marks):
    integer(step, 72)
    integer(cash)
    require(old is not None and claims is not None, "остатки", "UNKNOWN")
    require(type(old) is dict and type(claims) is dict, "позиции и требования")
    require(old.keys() <= marks.keys(), "цена позиции", "UNKNOWN")
    for q in old.values():
        integer(q, 1)
    for k, v in claims.items():
        token = CLAIM.fullmatch(k) if isinstance(k, str) else None
        require(
            token and int(token[1]) < step and token[2] in marks, "источник требования"
        )
        integer(v, 1)
    nav = cash + sum(claims.values()) + sum(q * marks[k] * CENT for k, q in old.items())
    return integer(nav, 1)


def snapshot(book):
    exact(book, ("schema", "step", "cash", "old", "claims", "history"))
    require(book["schema"] == VERSION, "версия счета")
    t = integer(book["step"], 72)
    bars = book["history"]
    require(bars is not None, "история", "UNKNOWN")
    require(type(bars) is list, "тип истории")
    require(len(bars) >= 73, "короткая история", "UNKNOWN")
    require(len(bars) == 73, "длина истории")
    universe = None
    for i, bar in enumerate(bars, t - 72):
        check_bar(bar, i, universe)
        universe = bar["marks"].keys()
    cash, old, claims, marks = (
        book["cash"],
        book["old"],
        book["claims"],
        bars[-1]["marks"],
    )
    nav = check_state(t, cash, old, claims, marks)
    return dict(
        step=t,
        cash=cash,
        old=old.copy(),
        claims=claims.copy(),
        marks=marks.copy(),
        nav=nav,
    )


def initial():
    return read(HERE / "shared" / "open.json")


def example():
    return read(HERE / "shared" / "orders.json")


def closing():
    return read(HERE / "shared" / "close.json")
