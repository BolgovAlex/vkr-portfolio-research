"""Проверка закрепленных таблиц, без пересборки сетки штаба"""
import csv
from hashlib import sha256
import io
from itertools import product
import json

from signs import require, units

HQ = "research/hq_reviews/"
PREV = HQ+"r41/"
ASTRA = HQ+"r40/results/astra/output/"
HERE = HQ+"r42/"
PIN = "b679cc4d071357830bc990f3ca03213e6e4b9910a80f9f9e43ab099f83f497b6"
MODES = ("separate", "once")
PAIRS = ("B-H", "B-M", "H-M")
BOOKS = "HBM"


def digest(raw):
    return sha256(raw).hexdigest()


def rows(raw):
    return list(csv.DictReader(io.StringIO(raw.decode()), strict=True))


def index(records, *fields):
    result = {}
    for row in records:
        key = tuple(row[k] for k in fields)
        require(all(key) and key not in result, f"key {key}")
        result[key] = row
    return result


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
    require(json.loads(data[HERE+"inputs.json"])["roles"]["astra"] == spec["astra"], "R41")
    handoff = {n: v for v, n in (s.split() for s in data[HERE+"inputs/handoff.sha256"].decode().splitlines())}
    kit = {r["path"]: r["sha256"] for r in rows(data[HERE+"inputs/kit.csv"])}
    for name, pin in spec["sha256"].items():
        if name.startswith(HERE+"inputs/") and not name.endswith(".sha256"):
            require(handoff[name] == pin, "handoff "+name)
        if not name.startswith(HERE) and not name.endswith("/PROOF.md"):
            require(kit[name] == pin, "kit "+name)
    return spec, data


def grid(data):
    orders = index(rows(data[PREV+"results/sol_4/output/shocks.csv"]), "security_id", "trade_side", "model")
    sizes = {}
    for (sid, side, model), row in orders.items():
        qty, loss = int(row["quantity"]), units(row["unit_loss_usd"])
        require(side in ("BUY", "SELL") and model in set(BOOKS) and qty > 0 and loss > 0
                and loss*qty == units(row["max_loss_usd"]), "order")
        sizes.setdefault((sid, side), {})[model] = (qty, loss)
    require(len(orders) == 41 and len(sizes) == 19 and sum(len(q)>1 for q in sizes.values()) == 13,
            "changes")
    points = {}
    for row in rows(data[HERE+"inputs/common.csv"]):
        k = row["security_id"], row["trade_side"]
        d = int(row["depth_shares"])
        group = points.setdefault(k, {})
        require(k in sizes and d >= 0 and d not in group, f"depth {k} {d}")
        unit = units(row["unit_loss_usd"])
        losses = {}
        for m in BOOKS:
            qty, cost = sizes[k].get(m, (0, unit))
            x = units(row[m+"_loss_usd"])
            require(qty == int(row[m+"_shares"]) and unit == cost
                    and x == max(0, qty-d)*cost, "common loss")
            losses[m] = x
        group[d] = losses
    require(sizes.keys() == points.keys() and sum(map(len, points.values())) == 1681, "grid")
    for k, group in points.items():
        require(set(group) == set(range(1+max(q for q, _ in sizes[k].values()))), "depth coverage")
    return {k: [group[d] for d in range(len(group))] for k, group in sorted(points.items())}


def samples(data):
    values = index(rows(data[ASTRA+"scenarios.csv"]), "interpolation", "forecast", "portfolio", "scenario")
    keys = list(product(MODES, "HB", BOOKS))
    require(set(values) == {(*k, str(i)) for k in keys for i in range(1, 61)}, "720 scenarios")
    series = {k: tuple(units(values[*k, str(i)]["multiplier"]) for i in range(1, 61)) for k in keys}
    books = index(rows(data[ASTRA+"books.csv"]), "portfolio")
    nav = {m: units(books[m,]["nav_before_usd"]) for m in BOOKS}
    require(len(books) == 3 and all(nav[m] > units(books[m,]["nav_after_usd"]) > 0 for m in BOOKS), "NAV")
    refs = index(rows(data[HERE+"inputs/signs.csv"]), "interpolation", "forecast", "pair")
    require(set(refs) == set(product(MODES, "HB", PAIRS)) and
            all(r["realized"] == "UNKNOWN" for r in refs.values()), "reference keys")
    return series, nav, refs
