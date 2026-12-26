"""Только описи, разрешенные таблицы и метод R42"""
import csv
from fractions import Fraction as Q
from hashlib import sha256
from importlib import import_module
import io
from itertools import product
import json
import sys

from model import BOOKS, PAIRS, Book, require

HQ = "research/hq_reviews/"
PREV = HQ+"r42/"
ASTRA = HQ+"r40/results/astra/output/"
HERE = HQ+"r43/"
PIN = "0d5806182e49a00553f84dc4c32e5cd374e6872e8ecb910df4da7df544976ec8"
MODES = ("separate", "once")


def digest(raw):
    return sha256(raw).hexdigest()


def rows(raw):
    return list(csv.DictReader(io.StringIO(raw.decode()), strict=True))


def checked(root):
    raw = (root/HERE/"results/astra/inputs.json").read_bytes()
    require(digest(raw) == PIN, "inputs.json")
    spec = json.loads(raw)
    data = {}
    for name, pin in spec["sha256"].items():
        file = root/name
        require(file.is_file() and not file.is_symlink(), name)
        data[name] = file.read_bytes()
        require(digest(data[name]) == pin, name+" SHA-256")
    require(json.loads(data[HERE+"inputs.json"])["roles"]["astra"] == spec["astra"], "R42")
    handoff = {n: v for v, n in (s.split() for s in data[HERE+"inputs/handoff.sha256"].decode().splitlines())}
    kit = {r["path"]: r["sha256"] for r in rows(data[HERE+"inputs/kit.csv"])}
    for name, pin in spec["sha256"].items():
        if name.startswith(HERE+"inputs/") and not name.endswith(".sha256"):
            require(handoff[name] == pin, "handoff "+name)
        if not name.startswith(HERE):
            require(kit[name] == pin, "kit "+name)
    return spec, data


def method(root):
    folder = root/PREV/"results/astra"
    sys.path.insert(0, str(folder))
    try:
        api, signs = import_module("inputs"), import_module("signs")
        for mod in (api, signs):
            require(mod.__file__ == str(folder/(mod.__name__+".py")), "R42 import")
        return api, signs
    finally:
        sys.path.pop(0)


def budgets(data, api):
    limits = api.index(rows(data[HQ+"r40/inputs/combined.csv"]), "model")
    accounts = api.index(rows(data[ASTRA+"books.csv"]), "portfolio")
    require(set(limits) == set(accounts) == {(m,) for m in BOOKS}, "books")
    result = {}
    for m in BOOKS:
        c, b = limits[m,], accounts[m,]
        turnover = Q(c["turnover_usd"])
        after = Q(b["nav_after_usd"])
        cap, f80, f10 = (Q(c[k+"_usd"]) for k in ("loss_cap", "floor80", "floor10"))
        require(Q(b["buys_usd"])+Q(b["sells_usd"]) == turnover == 1000*cap
                and Q(b["nav_before_usd"])-after == turnover*Q("0.0003")
                and Q(4, 5)*(after-cap)-Q(b["equity_usd"]) == f80
                and (Q(c["loss_to_10_usd"])-cap)/10 == f10
                and min(cap, f80, f10) > 0 and c["guarantee_full_within_cap"] == "YES", "floors")
        result[m] = Book(cap, f80, f10)
    return result


def inputs(data, api):
    cases = api.index(rows(data[HERE+"inputs/cases.csv"]), "interpolation", "forecast", "pair",
                      "security_id", "trade_side")
    grid, sizes = {}, {}
    for row in rows(data[PREV+"inputs/common.csv"]):
        k = row["security_id"], row["trade_side"]
        d, unit = int(row["depth_shares"]), Q(row["unit_loss_usd"])
        group = grid.setdefault(k, {})
        qty = {m: int(row[m+"_shares"]) for m in BOOKS}
        require(d not in group and sizes.setdefault(k, (qty, unit)) == (qty, unit)
                and min(qty.values()) >= 0 and unit > 0, "depth key")
        group[d] = {m: Q(row[m+"_loss_usd"]) for m in BOOKS}
        require(all(group[d][m] == unit*max(qty[m]-d, 0) for m in BOOKS), "loss")
    require(len(grid) == len({k[0] for k in grid}) == 19 and sum(map(len, grid.values())) == 1681
            and sum(q > 0 for s, _ in sizes.values() for q in s.values()) == 41, "grid size")
    for k, group in grid.items():
        require(set(group) == set(range(1+max(sizes[k][0].values()))), "depth range")
    require(len(cases) == 228, "cases")
    for mode, forecast, pair in product(MODES, "HB", PAIRS):
        a, b = pair.split("-")
        for k in grid:
            r = cases[mode, forecast, pair, *k]
            require(int(r["max_depth"]) == max(grid[k]) and int(r["left_shares"]) == sizes[k][0][a]
                    and int(r["right_shares"]) == sizes[k][0][b], "case sizes")
    return {k: dict(sorted(v.items())) for k, v in sorted(grid.items())}, cases
