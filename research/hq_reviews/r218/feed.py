"""Два равномерных календаря для одного и того же входа R217"""

from pathlib import Path
from collections import Counter
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from r217 import feed as previous

INPUTS = (
    "research/hq_reviews/r217/feed.py",
    "research/hq_reviews/r217/shared/identity.json",
)
BOOKS = previous.BOOKS
PAIRS = previous.PAIRS
UNIT, TOL, LIMIT, DELTA = previous.UNIT, previous.TOL, previous.LIMIT, previous.DELTA
sign, require = previous.sign, previous.require
WINDOWS, WIDTH = previous.WINDOWS, previous.WIDTH
SIZE = 21
SCHEMES = {"EVEN": (37, 3), "RUN": (259, 21)}


def design(name):
    """Индексы начала. Данные не читаются"""
    if name == "EVEN":
        return tuple(tuple((37 * j + s) // 3 for j in range(SIZE)) for s in range(37))
    if name == "RUN":
        return tuple(
            tuple(sorted((s + WIDTH * j) % WINDOWS for j in range(SIZE)))
            for s in range(WINDOWS)
        )
    raise ValueError("STOP схема")


def validate(name, sets):
    n, copies = SCHEMES[name]
    require(len(sets) == len(set(sets)) == n, "повтор набора")
    for row in sets:
        require(
            len(row) == SIZE
            and 0 <= row[0] <= row[-1] < WINDOWS
            and all(v - u >= WIDTH for u, v in zip(row, row[1:])),
            "пересечение",
        )
    freq = Counter(i for row in sets for i in row)
    require(freq == Counter({i: copies for i in range(WINDOWS)}), "кратность")


def cases():
    (x,) = previous.cases()
    require(
        x["id"] == "STRICT"
        and set(x["books"]) == set(BOOKS)
        and len(x["ready"]) == WINDOWS,
        "вход R217",
    )
    out = []
    for name, (n, copies) in SCHEMES.items():
        sets = design(name)
        validate(name, sets)
        out.append(
            dict(
                id=name,
                n=n,
                copies=copies,
                sets=sets,
                books=x["books"],
                ready=x["ready"],
            )
        )
    return out
