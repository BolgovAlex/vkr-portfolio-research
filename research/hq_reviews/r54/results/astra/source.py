"""Аффинные формы для общей маски исправлений в одной искусственной сессии"""

import csv
import io
import json
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

SCOPE = "SYNTHETIC_ONLY"
MODELS = ("H", "B", "M")
METHODS = ("LOCKED", "RESTATED")
PAIRS = ("B-H", "H-M", "B-M")
PIN = "34fd744c454a85dd7c44760b1b291103bcfe3bd523ad4ae24425dbe397f6647b"
FE = "CUSIP.337932107"


def check(ok, label):
    if not ok:
        raise ValueError(label)


def read_inputs(root):
    manifest = Path(__file__).with_name("inputs.json").read_bytes()
    check(sha256(manifest).hexdigest() == PIN, "inputs.json")
    config = json.loads(manifest)
    handoff = "research/hq_reviews/r54/inputs/handoff.sha256"
    files = {handoff: config["protocol"][handoff], **config["inputs"]}
    tables = {}
    hashes = {}
    for name, digest in files.items():
        path = root / name
        try:
            raw = path.read_bytes()
        except FileNotFoundError as e:
            raise ValueError(name) from e
        check(sha256(raw).hexdigest() == digest, name)
        hashes[path.stem] = digest
        if path.suffix == ".csv" and path.stem != "kit":
            rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8"))))
            check(all(r["scope"] == SCOPE and r.get("session", "S") == "S" for r in rows), name)
            tables[path.stem] = rows
    cert, = tables["certificate"]
    for key in ("universe", "events"):
        check(cert[key + "_sha256"] == hashes[key], key)
    return tables


@dataclass(frozen=True)
class Form:
    base: int
    delta: tuple[int, ...]

    def value(self, mask):
        return self.base + sum(x for i, x in enumerate(self.delta) if mask & (1 << i))

    def __sub__(self, other):
        return Form(self.base - other.base,
                    tuple(x - y for x, y in zip(self.delta, other.delta, strict=True)))


def prices(tables):
    ticks = {r["security_id"]: int(r["correction_tick"])
             for r in tables["universe"] if r["need_price"] == "YES"}
    ids = tuple(sorted(ticks))
    check([ticks[key] for key in ids] == list(range(1, 20)), "correction_tick")
    quotes = {}
    for row in tables["versions"]:
        key, version = row["security_id"], int(row["version"])
        tick = 0 if version == 1 else ticks[key]
        check(version in (1, 2) and int(row["available_tick"]) == tick, "available_tick")
        check((key, version) not in quotes and int(row["cents"]) > 0, "version")
        quotes[key, version] = int(row["cents"])
    check(set(quotes) == {(s, v) for s in ids for v in (1, 2)}, "prices")
    return ids, quotes


def prepare(tables):
    ids, quotes = prices(tables)
    rates = {r["security_id"]: int(r["rate_micro"]) for r in tables["events"]
             if r["event_type"] == "CASH"}
    check(len(rates) == 3 and rates.keys() <= set(ids), "events")
    forms, balances = {}, []
    for model in MODELS:
        cash, = (r for r in tables["cash"] if r["model"] == model)
        money, reserve = int(cash["cash_micro"]), int(cash["reserve_micro"])
        old = {r["security_id"]: int(r["amount_micro"]) for r in tables["old"]
               if r["model"] == model}
        packets = {r["security_id"]: r for r in tables["packets"] if r["model"] == model}
        check(len(old) == 6 and all(int(r["held"]) == int(r["change"]) == 0
                                    for s, r in packets.items() if s not in ids), model)
        locked, restated = [], []
        new = fees = start_equity = budget = 0
        for key in ids:
            row = packets.get(key, {})
            q, d = int(row.get("held", 0)), int(row.get("change", 0))
            p, z = quotes[key, 1], quotes[key, 2]
            check(q >= 0 and q + d >= 0, key)
            if d:
                limit = int(row["limit_cents"])
                check((p <= limit == z - 1) if d > 0 else (p >= limit == z + 1), key)
                budget += max(0, d) * limit * 10003
            fee = 3 * abs(d) * p
            fees += fee
            new += q * rates.get(key, 0)
            start_equity += 10000 * q * p
            locked.append(10000 * (q + d) * (z - p))
            restated.append(10000 * q * (z - p) + fee)
        check(budget == reserve <= money, "reserve")
        base = money + sum(old.values()) + new + start_equity - fees
        for policy in ("PLAN_CLOSE", "KEEP"):
            transfer = old[FE] if policy == "PLAN_CLOSE" else 0
            remaining = sum(old.values()) - transfer
            check(money + transfer + remaining + new + start_equity - fees == base, policy)
            balances.append(dict(model=model, policy=policy, cash_micro=money,
                                 reserve_micro=reserve, old_to_cash_micro=transfer,
                                 old_open_micro=remaining, new_open_micro=new,
                                 initial_equity_micro=start_equity, fees_micro=fees, base_micro=base))
        forms["LOCKED", model] = Form(base, tuple(locked))
        forms["RESTATED", model] = Form(base, tuple(restated))
    for method in METHODS:
        for pair in PAIRS:
            forms[method, pair] = forms[method, pair[0]] - forms[method, pair[2]]
    return ids, forms, balances


def coefficients(ids, forms, keys):
    field = "model" if keys == MODELS else "pair"
    return [{"method": method, field: key, "security_id": s, "correction_tick": i,
             "base_micro": forms[method, key].base, "delta_micro": delta}
            for method in METHODS for key in keys
            for i, (s, delta) in enumerate(zip(ids, forms[method, key].delta, strict=True), 1)]
