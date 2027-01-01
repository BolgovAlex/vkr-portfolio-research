"""Четыре книги M03 R2, только сохраненные решения и результаты."""

from decimal import Decimal
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
PREFIX = "research/completion/m03_s01_monthly_replay_r2/"
INPUTS = ("research/hq_reviews/r180/feed.py",) + tuple(
    PREFIX + n
    for n in (
        "comparison.json",
        "gamma_1.json.gz",
        "gamma_3.json.gz",
        "gamma_10.json.gz",
    )
)
SHARED = HERE / "shared" / "accounts.json"
BOOKS = ("H", "M1", "M3", "M10")
CONTROLS = BOOKS[1:]
START = Decimal("100000")
FEE = Decimal("0.001")


def parse(raw):
    result = json.loads(raw)
    if set(result) != set(BOOKS):
        raise ValueError("STOP books")
    for book in result.values():
        book["nav"] = {k: Decimal(v) for k, v in book["nav"].items()}
        book["end"] = {k: Decimal(v) for k, v in book["end"].items()}
        for s in book["signals"]:
            s["alpha"] = Decimal(s["alpha"])
            for name in ("target", "weights"):
                s[name] = {k: Decimal(v) for k, v in s[name].items()}
            for name in ("orders", "fills"):
                s[name] = {
                    k: (int(v[0]), *map(Decimal, v[1:])) for k, v in s[name].items()
                }
    return result


def books():
    return parse(SHARED.read_bytes())


def intervals(book):
    dates = [s["execution"] for s in book["signals"]]
    return list(zip(dates, dates[1:]))
