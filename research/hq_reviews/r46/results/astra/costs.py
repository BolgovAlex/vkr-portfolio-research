"""R46 - вклады по фиксированным исполнениям в миллионных USD"""

import csv
import hashlib
import io
import json
from decimal import Decimal
from pathlib import Path

MANIFEST = "8faa9a4ceef9e7ddd46033d455c7765f6f8e697f101c122950d568d868c759e3"
MODELS = ("B", "H", "M")
LEVELS = ("1", "2", "3", "4")
SCOPE = "SYNTHETIC_ONLY"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def read_inputs(root):
    data = Path(__file__).with_name("inputs.json").read_bytes()
    require(hashlib.sha256(data).hexdigest() == MANIFEST, "inputs.json")
    config = json.loads(data)
    tables = {}
    for path, digest in config["inputs"].items():
        raw = (root / path).read_bytes()
        require(hashlib.sha256(raw).hexdigest() == digest, path)
        name = Path(path).name
        if name not in config["hash_only"]:
            tables[name] = list(csv.DictReader(io.StringIO(raw.decode("utf-8"))))
    return config, tables


def index(rows, *keys):
    result = {}
    for row in rows:
        key = tuple(row[k] for k in keys)
        require(key not in result, ("duplicate", key))
        result[key] = row
    return result


def level_cost(q, price, mark, best, mid2):
    """Цены в центах, mid2 - сумма лучших bid и ask"""
    volume = abs(q)
    return (
        10_000 * q * (price - mark) + 3 * volume * price,
        10_000 * q * (price - best),
        5_000 * q * (2 * price - mid2) - 5 * volume * mid2,
    )


def contribution(order, mark, book, fills):
    """Проверяем готовые строки, не меняя заданные исполнения"""
    side = "ask" if order > 0 else "bid"
    sign = 1 if order > 0 else -1
    best = int(book[0][side + "_cents"])
    mid2 = int(book[0]["ask_cents"]) + int(book[0]["bid_cents"])
    total = depth = mid = executed = 0
    for level, fill in zip(book, fills, strict=True):
        q, price = int(fill["signed_qty"]), int(fill["price_cents"])
        require(price == int(level[side + "_cents"]), "price")
        require(0 <= q * sign <= int(level[side + "_qty"]), "volume")
        executed += abs(q)
        a, b, c = level_cost(q, price, mark, best, mid2)
        total += a
        depth += b
        mid += c
    require(executed <= abs(order), "order")
    return total, depth, mid, total - 3 * abs(order) * mark


def cube(config, tables):
    cases = config["cases"]
    for row in tables["readiness.csv"]:
        require(row["policy"] == "STRICT" and row["event_coverage"] == "UNKNOWN"
                and row["transition"] == row["submission"] == "STOP"
                and row["authorization"] == "NOT_GRANTED" and row["price_reads"] == "0",
                row["model"])
    keys = ("model", "security_id")
    tickets = index(tables["tickets.csv"], *keys)
    packets = index(tables["packets.csv"], *keys)
    conditions = {r["security_id"]: r for r in tables["conditions.csv"]}
    ids = sorted(conditions)
    require(len(tickets) == 59 and packets.keys() == tickets.keys(), "packet keys")
    require(len(ids) == len(tables["conditions.csv"]) == 19, "security keys")
    orders, marks = {}, {}
    for key, row in packets.items():
        model, sec = key
        ticket = tickets[key]
        require(row["signal"] == ticket["signal"] == config["signal"]
                and row["change"] == ticket["change"] and model in MODELS, key)
        q = int(row["change"])
        if q:
            cond = conditions[sec]
            require(cond["trade_side"] == ("BUY" if q > 0 else "SELL")
                    and cond["limit_cents"] == row["limit_cents"], key)
            orders[key] = q
            marks[key] = int(cond["mark_cents"])
            require(Decimal(ticket["mark_usd"]) * 100 == marks[key], key)
    require(len(orders) == 41 and {sec for _, sec in orders} == set(ids), "orders")
    reference = index((r for r in tables["portfolios.csv"] if r["case"] == "MARK"), "model")
    for model in MODELS:
        fees = sum(3 * abs(q) * marks[k] for k, q in orders.items() if k[0] == model)
        require(fees == Decimal(reference[model,]["fees_usd"]) * 1_000_000, "MARK " + model)

    books = index(tables["depth.csv"], "case", "security_id", "level")
    slices = index(tables["slices.csv"], "case", *keys, "level")
    require(books.keys() == {(c, i, l) for c in cases for i in ids for l in LEVELS}, "depth keys")
    require(slices.keys() == {(c, *k, l) for c in cases for k in orders for l in LEVELS}, "slice keys")
    require(all(r["scope"] == SCOPE for t in (books, slices) for r in t.values()), "scope")
    result = {}
    for case in cases:
        for i in ids:
            book = [books[case, i, l] for l in LEVELS]
            for m in MODELS:
                key = m, i
                if key not in orders:
                    result[case, m, i] = (0, 0, 0, 0)
                    continue
                fills = [slices[case, m, i, l] for l in LEVELS]
                limit = int(conditions[i]["limit_cents"])
                require(all(int(r["signed_qty"]) * (int(r["price_cents"]) - limit) <= 0
                            for r in fills), (case, key, "limit"))
                result[case, m, i] = contribution(orders[key], marks[key], book, fills)
    return ids, result
