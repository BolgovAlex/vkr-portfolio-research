"""Датированные заявки, проверка входа и условное исполнение IOC"""
from fractions import Fraction as F
from hashlib import sha256
from itertools import product
from pathlib import Path
import csv
import json

HERE = Path(__file__).resolve().parent
SYMBOLS = ("AMZN", "INTC", "MSFT")
SIGNALS = range(36000, 55801, 1800)
SIDES = {"BUY": 1, "SELL": -1}
SIZES = (100, 500, 2000, 10000)
OFFSETS = (0, 10, 100)
DELAYS = (0, 100, 1000)
ORDER = "case_id order_id symbol signal_ns arrival_ns delay_ms side shares offset_bp limit_1e4".split()
SNAP = set("symbol bound_ns row time_ps age_ps asks bids status reason".split())
FILLS = "case_id status visible_shares unfilled_visible gross_usd fee_usd vwap_usd reason".split()
UNIT = 10000
NS = 10**9


def check(ok, key, reason):
    if not ok:
        raise ValueError(f"{key} {reason}")


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def verify_sources():
    spec = json.loads((HERE/"inputs.json").read_bytes())
    for name, sha in spec["source_sha256"].items():
        check(digest(HERE.parents[4]/name) == sha, name, "SHA-256")
    with (HERE.parents[1]/"kit.csv").open(newline="", encoding="utf-8") as f:
        kit = list(csv.DictReader(f))
    check(kit == spec["kit"] and tuple(r["symbol"] for r in kit) == SYMBOLS, "kit", "registry")
    return kit


def snapshot(s, symbol, events):
    key = symbol, s.get("bound_ns")
    check(set(s) == SNAP and s["symbol"] == symbol and type(s["bound_ns"]) is int, key, "schema")
    if s["reason"] == "NO_PREVIOUS":
        check(s["status"] == "UNKNOWN" and not s["asks"] and not s["bids"]
              and all(s[k] is None for k in ("row", "time_ps", "age_ps")), key, "no previous")
        return
    row, t, age = (s[k] for k in ("row", "time_ps", "age_ps"))
    check(all(type(x) is int for x in (row, t, age)) and 1 <= row <= events
          and t >= 0 and age == s["bound_ns"]*1000-t > 0, key, "time or row")
    if s["status"] == "UNKNOWN":
        check(s["reason"] in ("HALTED", "STALE", "EMPTY_SIDE", "LOCKED_OR_CROSSED")
              and not s["asks"] and not s["bids"], key, "unknown snapshot")
        return
    check(s["status"] == "OK" and not s["reason"] and age <= 60*10**12, key, "availability")
    for name, sign in (("asks", 1), ("bids", -1)):
        levels = s[name]
        check(1 <= len(levels) <= 10, key, "level count")
        for j, (price, size) in enumerate(levels):
            check(type(price) is int and 0 < price < 9999999999 and type(size) is int
                  and size > 0, key, "units")
            check(not j or sign*(price-levels[j-1][0]) > 0, key, "level order")
    check(s["asks"][0][0] > s["bids"][0][0], key, "spread")


def limit(s, side, offset):
    if s["status"] != "OK":
        return None
    d = SIDES[side]
    best = s["asks" if d == 1 else "bids"][0][0]
    return d*(d*best*(UNIT+d*offset)//(UNIT*100))*100


def read_book(folder, spec):
    symbol = spec["symbol"]
    files = [folder/"snapshots.jsonl", folder/"orders.csv"]
    for path in files:
        check(path.is_file() and not path.is_symlink() and digest(path) == spec[path.stem+"_sha256"],
              symbol, path.name+" SHA-256")
    history = {}
    for line in files[0].read_bytes().splitlines():
        s = json.loads(line)
        snapshot(s, symbol, int(spec["events"]))
        bound = s["bound_ns"]
        check(bound not in history, (symbol, bound), "duplicate snapshot")
        history[bound] = s
    bounds = {sec*NS+ms*10**6 for sec, ms in product(SIGNALS, DELAYS)}
    check(history.keys() == bounds and len(history) == int(spec["snapshots"])
          and sum(s["status"] == "OK" for s in history.values()) == int(spec["ok"]), symbol, "coverage")
    prev = None
    for b in sorted(history):
        s = history[b]
        if prev is not None:
            check(s["row"] is not None and s["row"] >= prev["row"] and s["time_ps"] >= prev["time_ps"]
                  and (s["row"] == prev["row"] or s["time_ps"] >= prev["bound_ns"]*1000),
                  (symbol, b), "chronology")
        if s["row"] is not None:
            prev = s

    with files[1].open(encoding="utf-8", newline="") as stream:
        r = csv.DictReader(stream, strict=True)
        check(r.fieldnames == ORDER, symbol, "orders header")
        rows = list(r)
    by_id = {r["case_id"]: r for r in rows}
    check(len(by_id) == len(rows) == int(spec["cases"]) == 864, symbol, "count or duplicates")
    tasks = []
    for sec, side, q, bp in product(SIGNALS, SIDES, SIZES, OFFSETS):
        order = f"{symbol}-{sec}-{side}-{q}-{bp}"
        start = sec*NS
        price = limit(history[start], side, bp)
        for ms in DELAYS:
            arrival = start+ms*10**6
            cid = f"{order}-{ms}"
            values = [cid, order, symbol, start, arrival, ms, side, q, bp, price]
            row = dict(zip(ORDER, values, strict=True))
            check(by_id.get(cid) == {k: "" if v is None else str(v) for k, v in row.items()},
                  cid, "order, key, time or limit")
            tasks.append((row, history[start], history[arrival]))
    return tasks


def mid(s):
    return F(s["asks"][0][0]+s["bids"][0][0], 2*UNIT)


def walk(levels, d, price, size):
    left, gross = size, 0
    for px, volume in levels:
        if d*(px-price) > 0:
            break
        take = min(left, volume)
        left -= take
        gross += take*px
        if not left:
            break
    q = size-left
    if not left:
        status = "FULL"
    elif d*(levels[-1][0]-price) < 0:
        status = "UNKNOWN"
    else:
        status = "PARTIAL" if q else "REJECT"
    return status, q, F(gross, UNIT)


def simulate(order, signal, arrival):
    size, cid = order["shares"], order["case_id"]
    d, price = SIDES[order["side"]], order["limit_1e4"]
    result = {k: v for k, v in order.items() if k != "limit_1e4"}
    result.update(signal_row=signal["row"], arrival_row=arrival["row"],
                  signal_age_ps=signal["age_ps"], arrival_age_ps=arrival["age_ps"],
                  status="UNKNOWN", reason="", l1_status="UNKNOWN", q_lo=0, q_hi=size,
                  l1_lo=0, l1_hi=size, possible10=True, certain10=False)
    for name in ("visible_shares unfilled_visible gross_usd fee_usd vwap_usd mid0 mid_a "
                 "usd bp best_usd best_bp ten_usd ten_bp extra_usd extra_bp bp_hi liquidity").split():
        result[name] = None
    if signal["status"] != "OK" or arrival["status"] != "OK":
        result["reason"] = "SIGNAL" if signal["status"] != "OK" else "ARRIVAL"
        return result
    book = arrival["asks" if d == 1 else "bids"]
    best, available = book[0]
    q1 = min(size, available) if d*(best-price) <= 0 else 0
    status, q, gross = walk(book, d, price, size)
    check(0 <= q1 <= q <= size and bool(q1) == bool(q), cid, "L1 quantity")
    result.update(status=status, reason="DEPTH" if status == "UNKNOWN" else "",
                  visible_shares=q, unfilled_visible=size-q, gross_usd=gross,
                  fee_usd=gross*F(3, UNIT), mid0=mid(signal), mid_a=mid(arrival),
                  q_lo=q, q_hi=size if status == "UNKNOWN" else q, l1_lo=q1, l1_hi=q1,
                  l1_status="FULL" if q1 == size else "PARTIAL" if q1 else "REJECT",
                  liquidity="LE1" if size <= available else "LE5" if size <= 5*available else "GT5")
    if not q:
        result["possible10"] = False
        return result
    ma, ba, v = mid(arrival), F(best, UNIT), gross/q
    usd, best_usd, extra = q*d*(v-ma), q*d*(ba-ma), q*d*(v-ba)
    scale = F(UNIT, q)/ma
    bp = scale*usd
    hi = bp
    if status == "UNKNOWN":
        hi = UNIT*d*((gross+(size-q)*F(price, UNIT))/size-ma)/ma
    check(usd == best_usd+extra and best_usd > 0 and extra >= 0 and bp <= hi
          and d*(v-F(price, UNIT)) <= 0 and (q > q1) == (extra > 0), cid, "cost identity")
    result.update(vwap_usd=v, usd=usd, bp=bp, best_usd=best_usd, best_bp=scale*best_usd,
                  ten_usd=q*ma/1000, ten_bp=10, extra_usd=extra, extra_bp=scale*extra, bp_hi=hi,
                  possible10=hi > 10, certain10=bp > 10)
    return result
