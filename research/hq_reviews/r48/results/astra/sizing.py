"""Размеры до чтения оценок. Касса и дополнительный расход в миллионных USD"""

import csv
import hashlib
import importlib.util
import io
import json
from bisect import bisect_left
from dataclasses import dataclass
from fractions import Fraction as F
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODELS = "HBM"
PAYOUTS = ("PLAN", "DELAY_ALL")
PAIRS = ("H-B", "H-M", "B-M")
UNIT = 1_000_000
SCOPE = "FIXED_R21_SIZE"


def check(ok, label):
    if not ok:
        raise ValueError(f"STOP: {label}")


def micro(x):
    amount = F(x) * UNIT
    check(amount.denominator == 1, x)
    return amount.numerator


def read(root, pins, key):
    file, digest = pins[key]
    data = (root / file).read_bytes()
    check(hashlib.sha256(data).hexdigest() == digest, key)
    return list(csv.DictReader(io.StringIO(data.decode("utf-8"))))


def allocator(root, pins):
    file, digest = pins["allocate"]
    path = root / file
    check(hashlib.sha256(path.read_bytes()).hexdigest() == digest, file)
    spec = importlib.util.spec_from_file_location("hq_allocate", path)
    if not spec or not spec.loader:
        raise ImportError(file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.allocate


@dataclass(frozen=True)
class Cell:
    lo: F
    hi: F
    strict: bool
    sizes: tuple[int, ...]


def partition(cash, orders, end):
    reserve = sum(q * cents * 10003 for _, q, cents in orders)
    check(cash >= end >= 0 and reserve > 0, "cash")
    cuts = {F(end)}
    for _, q, _ in orders:
        for j in range(1, q + 1):
            x = cash - F(j * reserve, q)
            if 0 <= x < end:
                cuts.add(x)
    low = F(0)
    cells = []
    for high in sorted(cuts):
        sizes = tuple(min(q, (cash - high) * q // reserve) for _, q, _ in orders)
        cells.append(Cell(low, high, bool(cells), sizes))
        low = high
    return cells


@dataclass
class Plan:
    weights: tuple[int, ...]
    orders: list[tuple[str, int, int]]
    cash: int
    cells: list[Cell]
    corners: list[tuple[int, tuple[int, ...]]]


def make_plan(weights, orders, cash, allocate):
    cells = partition(cash, orders, sum(weights))
    ends = [c.hi for c in cells]
    corners = []
    for mask in range(1 << len(weights)):
        bit = mask & -mask
        x = corners[mask ^ bit][0] + weights[bit.bit_length()-1] if mask else 0
        q = allocate(cash - x, orders, "FLOOR")
        sizes = tuple(q[s] for s, _, _ in orders)
        check(sizes == cells[bisect_left(ends, x)].sizes, mask)
        corners.append((x, sizes))
    return Plan(weights, orders, cash, cells, corners)


def size_all(root, pins):
    allocate = allocator(root, pins)
    shocks = sorted(read(root, pins, "shocks"), key=lambda r: int(r["bit"]))
    buys = read(root, pins, "buys")
    room = {(r["model"], r["payout"]): r for r in read(root, pins, "headroom")}
    check([int(r["bit"]) for r in shocks] == list(range(14)), "bits")
    check(len(buys) == 20 and len(room) == 6, "book keys")
    plans = {}
    for m in MODELS:
        weights = tuple((int(r["limit_cents"]) - int(r["archive_cents"])) *
                        int(r[m + "_qty"]) * 10003 for r in shocks)
        orders = sorted((r["security_id"], int(r["quantity"]), int(r["limit_cents"]))
                        for r in buys if r["model"] == m)
        for p in PAYOUTS:
            row = room[m, p]
            cash = 100000 * UNIT - micro(row["debit1_usd"]) + micro(row["paid_usd"])
            check(min(weights) >= 0 and sum(weights) == micro(row["room_to_limit_usd"]), m)
            check(sum(q * l * 10003 for _, q, l in orders) == micro(row["reserve2_usd"]), m)
            plans[m, p] = make_plan(weights, orders, cash, allocate)
    return plans


def load_pins():
    data = (HERE / "inputs.json").read_bytes()
    check(hashlib.sha256(data).hexdigest() ==
          "b66876c6c2d03d25be5731298525d110445d75b13db3cd75b769cd98b3044794", "pins")
    return json.loads(data)["inputs"]
