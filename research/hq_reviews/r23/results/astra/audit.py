"""Независимая сверка исполнений R23 и сводок по входным файлам штаба"""
import csv
import hashlib
import json
import sys
from bisect import bisect_right
from collections import Counter, defaultdict
from fractions import Fraction as F
from itertools import accumulate, product
from math import ceil, floor
from pathlib import Path

KIT_SHA = "88576ce9691d83f194c545c77fa07a223f50172e2daa9a42eb438ffa25e8707b"
FIELDS = "case_id status visible_shares unfilled_visible gross_usd fee_usd vwap_usd reason".split()
GROUP = "side shares delay_ms offset_bp".split()
TIMES = range(36000, 55801, 1800)
DELAYS = (0, 100, 1000)
SYMBOLS = ("AMZN", "INTC", "MSFT")


def check(ok, *key):
    if not ok:
        raise RuntimeError(" ".join(map(str, key)))


def rows(path, fields=None):
    with path.open(newline="", encoding="utf-8") as stream:
        r = csv.DictReader(stream, strict=True)
        head = r.fieldnames
        check(head and len(head) == len(set(head)) and (fields is None or head == fields),
              path.name, "header")
        out = list(r)
        check(all(None not in x and None not in x.values() for x in out), path.name, "width")
        return out


def compare(key, actual, expected):
    for name, value in expected.items():
        raw = actual.get(name)
        try:
            ok = F(raw) == value if isinstance(value, F) else raw == str(value)
        except (ValueError, TypeError, ZeroDivisionError):
            ok = False
        check(ok, key, name)


def snapshots(source):
    kit = Path(__file__).resolve().parents[2] / "kit.csv"
    check(hashlib.sha256(kit.read_bytes()).hexdigest() == KIT_SHA, "kit")
    book, orders = {}, {}
    for item in rows(kit):
        symbol = item["symbol"]
        path = source / symbol
        for filename, col in [("orders.csv", "orders_sha256"), ("snapshots.jsonl", "snapshots_sha256")]:
            sha = hashlib.sha256((path / filename).read_bytes()).hexdigest()
            check(sha == item[col], symbol, filename, "hash")
        for line in (path / "snapshots.jsonl").read_bytes().splitlines():
            state = json.loads(line)
            key = symbol, state["bound_ns"]
            check(state["symbol"] == symbol and key not in book, key, "snapshot")
            book[key] = state
        for order in rows(path / "orders.csv"):
            key = order["case_id"]
            check(key not in orders, key, "duplicate order case")
            orders[key] = order
    bounds = {(s, t * 10**9 + ms * 10**6) for s, t, ms in product(SYMBOLS, TIMES, DELAYS)}
    check(book.keys() == bounds and len(orders) == 2592, "input grid")
    return book, orders


def reference(signal, arrival, side, size, offset):
    d = 1 if side == "BUY" else -1
    column = "asks" if d == 1 else "bids"
    limit = ""
    if signal["status"] == "OK":
        ticks = F(signal[column][0][0] * (10000 + d * offset), 10**6)
        limit = (floor(ticks) if d == 1 else ceil(ticks)) * 100
    if limit == "" or arrival["status"] != "OK":
        reason = "SIGNAL" if limit == "" else "ARRIVAL"
        return limit, dict(zip(FIELDS[1:], ("UNKNOWN", "", "", "", "", "", reason))), 0, {}

    # На знаковых ценах допустим префикс до правой границы включительно
    prices, sizes = zip(*arrival[column])
    signed = [d * p for p in prices]
    count = bisect_right(signed, d * limit)
    capped = [min(size, x) for x in accumulate(sizes[:count])]
    q = capped[-1] if count else 0
    top = capped[0] if count else 0
    # Суммирование по частям через накопленные количества
    units = 0 if not count else q * prices[count - 1] + sum(
        cap * (a - b) for cap, a, b in zip(capped[:-1], prices, prices[1:]))
    gross = F(units, 10000)
    unknown = q < size and signed[-1] < d * limit
    status = "UNKNOWN" if unknown else ("FULL" if q == size else "PARTIAL" if q else "REJECT")
    fields = dict(status=status, reason="DEPTH" if unknown else "", visible_shares=q,
                  unfilled_visible=size-q, gross_usd=gross, fee_usd=gross*F(3, 10000),
                  vwap_usd=gross/q if q else "")
    costs = {}
    if q and not unknown:
        base = F(q * (arrival["asks"][0][0]+arrival["bids"][0][0]), 20000)
        best = d * (F(q * prices[0], 10000) - base)
        cost = d * (gross - base)
        costs = dict(usd=cost, bp=10000*cost/base, best_usd=best, best_bp=10000*best/base,
                     ten_usd=base/1000, extra_usd=cost-best)
    return limit, fields, top, costs


def aggregate(group):
    n = len(group)
    counts = Counter(f["status"] for f, _, _, _ in group)
    depth = sum(f["reason"] == "DEPTH" for f, _, _, _ in group)
    missing = counts["UNKNOWN"] - depth
    volume = sum(size for _, size, _, _ in group)
    visible = sum(int(f["visible_shares"] or 0) for f, _, _, _ in group)
    gap = sum(size-int(f["visible_shares"] or 0)
              for f, size, _, _ in group if f["status"] == "UNKNOWN")
    top = sum(q1 for _, _, q1, _ in group)
    absent = sum(size for f, size, _, _ in group if f["visible_shares"] == "")
    more = sum(f["visible_shares"] != "" and f["visible_shares"] > q1 for f, _, q1, _ in group)
    values = [costs for _, _, _, costs in group if costs]
    # При известном первом уровне обе модели отклоняют заявку одновременно
    lo, hi = F(counts["REJECT"], n), F(counts["REJECT"] + missing, n)
    result = dict(n=n, full=counts["FULL"], partial=counts["PARTIAL"], reject=counts["REJECT"],
                  unknown=counts["UNKNOWN"], depth=depth, missing=missing,
                  fill_lo=F(visible, volume), fill_hi=F(visible+gap, volume),
                  reject_lo=lo, reject_hi=hi, l1_fill_lo=F(top, volume),
                  l1_fill_hi=F(top+absent, volume), l1_reject_lo=lo, l1_reject_hi=hi,
                  more_visible=more, n_exact_positive=len(values),
                  over10=sum(v["usd"] > v["ten_usd"] for v in values))
    for metric in ("usd", "bp", "best_usd", "best_bp", "ten_usd", "extra_usd"):
        sample = sorted(v[metric] for v in values)
        for pct in (50, 95):
            result[f"{metric}_p{pct}"] = sample[(len(sample)*pct-1)//100] if sample else ""
    return result


def audit(source, output):
    book, orders = snapshots(source)
    raw = rows(output / "fills.csv", FIELDS)
    check([f["case_id"] for f in raw] == sorted(orders), "fills.csv", "keys or order")
    fills = {f["case_id"]: f for f in raw}
    groups, by_symbol = defaultdict(list), defaultdict(list)
    for symbol, t, side, size, offset, ms in product(
            SYMBOLS, TIMES, ("BUY", "SELL"), (100, 500, 2000, 10000), (0, 10, 100), DELAYS):
        oid = f"{symbol}-{t}-{side}-{size}-{offset}"
        cid = f"{oid}-{ms}"
        check(cid in orders, cid, "missing")
        start, end = t * 10**9, t * 10**9 + ms * 10**6
        limit, expected, top, costs = reference(book[symbol, start], book[symbol, end],
                                               side, size, offset)
        compare(cid, orders[cid], dict(order_id=oid, symbol=symbol, signal_ns=start, arrival_ns=end,
                                       side=side, shares=size, offset_bp=offset, delay_ms=ms,
                                       limit_1e4=limit))
        compare(cid, fills[cid], expected)
        key = side, str(size), str(ms), str(offset)
        record = expected, size, top, costs
        groups[key].append(record)
        by_symbol[(symbol,)+key].append(record)

    for filename, index, pool in [("summary.csv", GROUP, groups),
                                  ("symbol_summary.csv", ["symbol"]+GROUP, by_symbol)]:
        records = rows(output / filename)
        keys = [tuple(row[k] for k in index) for row in records]
        check(len(keys) == len(pool) and set(keys) == pool.keys(), filename, "group keys")
        for key, row in zip(keys, records):
            compare(key, row, aggregate(pool[key]))
    return dict(status="PASS", snapshots=len(book), orders=len(orders)//3, cases=len(raw),
                summary_groups=len(groups), symbol_groups=len(by_symbol),
                counts=dict(Counter(row["status"] for row in raw)))


if __name__ == "__main__":
    try:
        print(json.dumps(audit(*map(Path, sys.argv[1:])), sort_keys=True))
    except (RuntimeError, ValueError, OSError, TypeError, ArithmeticError, KeyError, IndexError, csv.Error) as err:
        reason = str(err) if isinstance(err, RuntimeError) else type(err).__name__
        print(json.dumps(dict(status="STOP", reason=reason)))
        sys.exit(2)
