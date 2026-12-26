"""Пять входов штаба и фиксированные вложения в миллионных USD"""

import csv
import hashlib
import io
import json
import math
from dataclasses import dataclass
from fractions import Fraction as F
from pathlib import Path

PIN = "a58bfc32727eba83a8abc2fafa5e63148fb66b8af7c43a2dc64e220bebce3c1f"
SCOPE = "PREFIX_R25_R33"
SIGNAL, START, JAN, END = "2019-12-31", "2020-01-02", "2020-01-31", "2020-02-03"
FORECASTS = ("HIST", "ML")
METHODS = ("once", "separate")
BOOKS = ("H", "B", "M", "I")
CASES = ("y", "p", "jan")
V = 100000 * 1000000
SIZE = 16
N = 60


def check(ok, label):
    if not ok:
        raise ValueError(f"STOP: {label}")


def read(root):
    data = Path(__file__).with_name("inputs.json").read_bytes()
    check(hashlib.sha256(data).hexdigest() == PIN, "inputs.json")
    tables = {}
    for path, digest in json.loads(data)["inputs"].items():
        f = root / path
        raw = f.read_bytes()
        check(hashlib.sha256(raw).hexdigest() == digest, path)
        if f.suffix == ".csv":
            tables[f.stem] = list(csv.DictReader(io.StringIO(raw.decode("utf-8"))))
        elif f.stem == "forecast":
            forecast = json.loads(raw)
            tables["ids"] = forecast["ids"]
            tables["forecasts"] = forecast["forecasts"]
        else:
            tables[f.parent.name[0]] = {k: v["rows"] for k, v in json.loads(raw).items()}
    return tables


def exact(rows, shape):
    check(len(rows) == shape[0] and all(len(r) == shape[1] for r in rows), shape)
    check(all(type(x) in (float, int) and math.isfinite(x) for r in rows for x in r), "binary64")
    return tuple(tuple(F.from_float(float(x)) for x in r) for r in rows)


@dataclass(frozen=True)
class Book:
    amounts: tuple[int, ...]
    fees: tuple[int, ...]

    def rate(self, vector):
        return F(sum(e*r for e, r in zip(self.amounts, vector, strict=True))-sum(self.fees), V)

    def weights(self):
        return tuple(F(e, sum(self.amounts)) for e in self.amounts)


@dataclass(frozen=True)
class Sample:
    ids: tuple[str, ...]
    symbols: tuple[str, ...]
    observed: dict
    books: dict[str, Book]
    nodes: dict
    matrices: dict


def returns(row, day, rights):
    price = int(row["jan_cents"] if day == JAN else row["end_cents"])
    entry = int(row["entry_cents"])
    amount = int(row["amount_micro"]) if rights and START < row["ex"] <= day else 0
    check(price > 0 and entry > 0 and amount >= 0, row["security_id"])
    return F((price-entry)*10000+amount, entry*10000)


def prepare(tables):
    ids = tuple(tables["ids"])
    assets = sorted(tables["assets"], key=lambda r: int(r["index0"]))
    positions = {(r["model"], int(r["index0"])): r for r in tables["portfolio"]}
    check(len(ids) == len(set(ids)) == len(assets) == SIZE, "ids")
    check(len(positions) == len(tables["portfolio"]) == 3*SIZE, "portfolio")
    for j, a in enumerate(assets):
        check((int(a["index0"]), a["security_id"], a["scope"]) == (j, ids[j], SCOPE), j)
        check(bool(a["ex"]) == bool(a["amount_micro"]) == bool(a["scheduled"]), ("event", j))
    symbols = tuple(a["symbol"] for a in assets)
    check(len(set(symbols)) == SIZE, "symbols")
    observed = {c: tuple(returns(a, JAN if c == "jan" else END, c != "p") for a in assets)
                for c in CASES}
    books = {}
    for m in BOOKS[:3]:
        amounts, fees = [], []
        for j, asset in enumerate(assets):
            row = positions[m, j]
            check(row["security_id"] == ids[j] and row["scope"] == SCOPE, (m, j))
            q, price, fee = int(row["shares"]), int(asset["entry_cents"]), int(row["fee_micro"])
            check(q >= 0 and 3*q*price == fee and (not q or price <= int(row["limit_cents"])), (m, j))
            amounts.append(q*price*10000)
            fees.append(fee)
        check(0 < sum(amounts) <= V-sum(fees), m)
        books[m] = Book(tuple(amounts), tuple(fees))
    books["I"] = Book((5000000000,)*SIZE, (0,)*SIZE)
    matrices, nodes = {}, {}
    for name, code, key in (("HIST", "H", "history"), ("ML", "B", "boosted_market")):
        nodes[name] = exact(tables["forecasts"][key], (SIZE, 3))
        check(all(a <= b <= c for a, b, c in nodes[name]), name)
        for method in METHODS:
            matrices[method, name] = exact(tables[code][method], (N, SIZE))
    return Sample(ids, symbols, observed, books, nodes, matrices)
