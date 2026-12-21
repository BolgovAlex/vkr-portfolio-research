"""Два независимых пакета, проверка общего ряда и полный расчет счета"""
from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction as F
import csv
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODELS = "HBM"
DATES = {"2019-12-31": ("2020-01-02", 30), "2020-01-31": ("2020-02-03", 37)}
PAIRS = ("B-H", "H-M", "B-M")
RADII = ("0", "1", "10", "100", "LIMIT")
MODES = ("FULL_CAP", "FREE_CAP")
RATE = F(3, 10000)
FILES = ("orders.csv", "positions.csv", "accounts.csv")
SIDES = {"BUY": 1, "SELL": -1}


def check(condition, key, reason):
    if not condition:
        raise ValueError(f"{key} {reason}")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def fingerprint(rows):
    return sha(json.dumps(rows, sort_keys=True, separators=(",", ":")).encode())


def read_inputs(folder):
    spec = json.loads((HERE/"inputs.json").read_bytes())["sha256"]
    expected = {Path(p).name: v for p, v in spec.items() if "/inputs/" in p}
    for name in ("sources.csv", "kit.csv"):
        check(sha((folder/name).read_bytes()) == expected[name], name, "manifest hash")
    inputs, failures = {}, []
    for name in FILES:
        path = folder/name
        if sha(path.read_bytes()) != expected[name]:
            failures.append(dict(status="STOP", key=name, reason="SHA-256"))
        with path.open(encoding="utf-8", newline="") as stream:
            inputs[name] = list(csv.DictReader(stream, strict=True))
    return inputs, failures


@dataclass(frozen=True)
class Pool:
    sid: str
    side: str
    C: F
    L: F
    orders: dict

    @property
    def d(self):
        return SIDES[self.side]

    @property
    def N(self):
        return max(self.orders.values())

    def qty(self, model):
        return self.orders.get(model, 0)

    def cap(self, radius):
        room = self.d*(self.L-self.C)
        return room if radius == "LIMIT" else min(room, F(int(radius), 10000)*self.C)


@dataclass
class Book:
    name: str
    fields: dict
    positions: dict

    @property
    def nav0(self):
        return self.fields["signal_nav_usd"]

    @property
    def base(self):
        return (self.fields["signal_cash_usd"]+self.fields["payment_after_trades_usd"]
                +self.fields["closing_rights_usd"]+sum(n*c for n, c in self.positions.values()))


def packet(inputs, signal):
    execution, count = DATES[signal]
    hashes = json.loads((HERE/"slices.json").read_bytes())[signal]
    records = {}
    for name in FILES:
        rows = [r for r in inputs[name] if r["signal"] == signal]
        check(fingerprint(rows) == hashes[name], (signal, name), "slice hash")
        check(all(r["execution"] == execution and r["model"] in MODELS for r in rows),
              (signal, name), "execution or model")
        records[name] = rows
    books = {}
    for r in records["accounts.csv"]:
        m = r["model"]
        fields = {k: F(v) for k, v in r.items() if k.endswith("_usd")}
        check(m not in books and fields["signal_nav_usd"] > 0, (m, signal), "account")
        fields["orders"] = int(r["orders"])
        books[m] = Book(m, fields, {})
    check(set(books) == set(MODELS), signal, "accounts")
    before = defaultdict(F)
    for r in records["positions.csv"]:
        m, sid = r["model"], r["security_id"]
        n, c, mark = int(r["held"]), F(r["close_usd"]), F(r["signal_mark_usd"])
        check(sid and sid not in books[m].positions and n >= 0 and min(c, mark) > 0,
              (m, signal, sid), "position")
        books[m].positions[sid] = n, c
        before[m] += n*mark
    check(len(records["orders.csv"]) == count, signal, "orders")
    pools, controls, reserve = {}, {}, defaultdict(F)
    for r in records["orders.csv"]:
        m, sid, side = r["model"], r["security_id"], r["side"]
        key = execution, sid, side, m
        qty, c, limit = int(r["qty"]), F(r["close_usd"]), F(r["limit_usd"])
        check(side in SIDES and qty > 0 and c > 0 and limit > 0 and SIDES[side]*(limit-c) >= 0,
              key, "price or quantity")
        check(sid in books[m].positions and (m, sid) not in controls, key, "order key")
        held, mark = books[m].positions[sid]
        check(held == int(r["held"]) and held+SIDES[side]*qty >= 0 and mark == c, key, "inventory")
        group = pools.setdefault((sid, side), Pool(sid, side, c, limit, {}))
        check((group.C, group.L) == (c, limit), key, "non-common prices")
        group.orders[m] = qty
        controls[m, sid] = F(r["archive_fee_usd"])
        if side == "BUY":
            reserve[m] += qty*limit*(1+RATE)
    for m, book in books.items():
        fields = book.fields
        check(sum(m in p.orders for p in pools.values()) == fields["orders"], (m, signal), "count")
        check(reserve[m] == fields["reserved_usd"] <= fields["signal_cash_usd"],
              (m, signal), "reserve")
        check(before[m]+fields["signal_cash_usd"] <= book.nav0, (m, signal), "signal equity")
    return books, [pools[k] for k in sorted(pools)], controls


def prices(pool, radius, mode, k, t):
    check(type(k) is type(t) is int and 0 <= t <= k <= pool.N and mode in MODES
          and (mode == "FREE_CAP" or k == pool.N), (pool.sid, k, t), "capacity or step")
    return [pool.C]*t+[pool.C+pool.d*pool.cap(radius)]*(k-t)


def consume(pool, radius, row):
    last = F(0)
    check(len(row) <= pool.N, pool.sid, "row too long")
    for price in row:
        step = pool.d*(price-pool.C)
        check(last <= step <= pool.cap(radius), pool.sid, "unordered or out of bounds")
        last = step
    result = {}
    for m in MODELS:
        q = min(pool.qty(m), len(row))
        gross = sum(row[:q], F(0))
        walk = pool.d*(gross-pool.C*q)
        result[m] = dict(qty=pool.qty(m), filled=q, walk_usd=walk, gross_usd=gross, fee_usd=gross*RATE)
    return result


def account(book, trades):
    m, data = book.name, book.fields
    closing = dict(book.positions)
    buys = pending = walk = fee = F(0)
    seen = set()
    for pool, fill in trades:
        if not pool.qty(m):
            continue
        q, gross, commission = fill["filled"], fill["gross_usd"], fill["fee_usd"]
        held, c = closing[pool.sid]
        check(pool.sid not in seen and 0 <= q <= pool.qty(m) and held+pool.d*q >= 0,
              (m, pool.sid), "invalid execution")
        seen.add(pool.sid)
        closing[pool.sid] = held+pool.d*q, c
        if pool.d == 1:
            buys += gross+commission
        else:
            pending += gross-commission
        walk += fill["walk_usd"]
        fee += commission
    check(len(seen) == data["orders"] and buys <= data["reserved_usd"] <= data["signal_cash_usd"],
          m, "trades or purchasing power")
    cash = data["signal_cash_usd"]-buys+data["payment_after_trades_usd"]
    equity = sum(n*c for n, c in closing.values())
    rights = data["closing_rights_usd"]
    nav = cash+pending+equity+rights
    check(nav == book.base-walk-fee, m, "NAV identity")
    return dict(model=m, cash_usd=cash, pending_usd=pending, equity_usd=equity, rights_usd=rights,
                walk_usd=walk, fee_usd=fee, nav_usd=nav, return_bp=10000*(nav/book.nav0-1))


def revalue(books, pools, radius, paths):
    check(len(paths) == len(pools), "scenario", "pool count")
    fills = [consume(p, radius, path) for p, path in zip(pools, paths)]
    accounts = {m: account(books[m], [(p, f[m]) for p, f in zip(pools, fills)]) for m in MODELS}
    return accounts, fills


def controls(signal, books, pools, fees):
    execution = DATES[signal][0]
    rows, ledgers = [], []
    for r in RADII:
        for mode in MODES:
            keys = dict(signal=signal, execution=execution, radius=r, mode=mode)
            ks = [p.N if mode == "FULL_CAP" else p.N//2 for p in pools]
            paths = [prices(p, r, mode, k, k//2) for p, k in zip(pools, ks)]
            accounts, fills = revalue(books, pools, r, paths)
            for p, k, block in zip(pools, ks, fills):
                for m, Q in p.orders.items():
                    f = block[m]
                    rows.append(dict(execution=execution, security_id=p.sid, side=p.side, model=m,
                                     radius=r, mode=mode, qty=Q, capacity=k, **{a: b for a,b in f.items() if a!="qty"}))
                    if (r, mode) == ("0", "FULL_CAP"):
                        check(f["filled"] == Q and f["gross_usd"] == Q*p.C and f["fee_usd"] == fees[m,p.sid],
                              (execution, p.sid, p.side, m), "archive execution")
            for m, acct in accounts.items():
                ledgers.append(dict(keys, **acct))
                if (r, mode) == ("0", "FULL_CAP"):
                    for name in ("cash_usd", "pending_usd", "equity_usd", "fee_usd", "nav_usd"):
                        check(acct[name] == books[m].fields["archive_"+name], (execution, m, name), "archive")
    return rows, ledgers
