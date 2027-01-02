"""Порядок оценок уже принятых счетов разработки. Индивидуальные ряды остаются локально"""

from pathlib import Path
from hashlib import sha256
import json
import os

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
INPUTS = tuple(
    "research/hq_reviews/" + n
    for n in (
        "r132/local.sha256",
        "r133/results/sol_2/output/horizons.csv",
        "r190/shared/months.csv",
        "r215/acceptance/output/marks.csv",
    )
)
BOOKS = ("H", "B", "M", "E")
PAIRS = ("B-M", "H-M", "B-H", "H-E", "B-E", "M-E")
MONTHS = 270
MARKS = tuple(range(0, MONTHS + 1, 12)) + (MONTHS,)
HORIZONS = (12, 36, 60)


def require(ok, why):
    if not ok:
        raise ValueError("STOP " + why)


def ranks(values):
    order = {x: i for i, x in enumerate(sorted(set(values)))}
    return tuple(order[x] for x in values)


def validate(c):
    require(c["id"] == "STRICT" and c["months"] == MONTHS, "горизонт")
    require(tuple(c["marks"]) == MARKS, "календарь")
    ready = c["ready"]
    require(
        len(ready) == MONTHS
        and all(type(v) is int and v in (0, 1) for v in ready)
        and sum(ready) == 205,
        "допуск месяцев",
    )
    for field, keys in (("net", BOOKS), ("gross", BOOKS), ("relative", PAIRS)):
        require(set(c[field]) == set(keys), "состав")
        for r in c[field].values():
            require(
                len(r) == MONTHS + 1
                and all(type(x) is int for x in r)
                and ranks(r) == tuple(r),
                "уровни",
            )


def decode(data, expected):
    require(sha256(data).hexdigest() == expected, "версия входа")
    c = json.loads(data)
    validate(c)
    for field in ("net", "gross", "relative"):
        c[field] = {k: tuple(v) for k, v in c[field].items()}
    c["ready"] = tuple(c["ready"])
    c["marks"] = tuple(c["marks"])
    return (c,)


def cases():
    source = os.getenv("R219_DATA")
    require(source, "нет локального входа R219_DATA")
    try:
        expected = json.loads((HERE / "shared/identity.json").read_bytes())["sha256"]
        return decode(Path(source).read_bytes(), expected)
    except OSError:
        raise ValueError("STOP нет доступа к входу") from None
