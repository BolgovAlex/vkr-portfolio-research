"""Опись R45 и проверка фиксированного пакета R43"""
import csv
from fractions import Fraction as Q
from hashlib import sha256
import io
import json
from math import ceil

from staircase import Request, Staircase, require, reserve

HQ = "research/hq_reviews/"
R34, R43, R44, HERE = (HQ+r+"/" for r in ("r34", "r43", "r44", "r45"))
SIGNAL = "2020-02-28"
K = ("model", "signal", "account_sha256", "queue_sha256", "targets_sha256")
BOOKS = "HBM"
SCOPE = "SYNTHETIC_ONLY"
PIN = "bd9ec4bdc1619081924eb30ebb2ae39e185968c264cb15474a95a6f4f4baf307"
MICRO = 10**6


def digest(raw):
    return sha256(raw).hexdigest()


def rows(raw):
    return list(csv.DictReader(io.StringIO(raw.decode()), strict=True))


def index(records, *keys):
    result = {}
    for r in records:
        key = tuple(r[k] for k in keys)
        require(key not in result and all(key), f"key {key}")
        result[key] = r
    return result


def checked(root):
    raw = (root/HERE/"results/astra/inputs.json").read_bytes()
    require(digest(raw) == PIN, "inputs.json")
    spec = json.loads(raw)
    data = {}
    for name, pin in {**spec["metadata"], **spec["inputs"]}.items():
        file = root/name
        require(file.is_file() and not file.is_symlink(), name)
        data[name] = file.read_bytes()
        require(digest(data[name]) == pin, name+" SHA-256")
    hq = json.loads(data[HERE+"inputs.json"])
    folder = HERE+"inputs/"
    request = json.loads(data[folder+"request.json"])
    require(hq["roles"]["astra"] == spec["astra"] and request["assembly"] == hq["assembly"], "R44")
    kit = index(rows(data[folder+"kit.csv"]), "path")
    require(len(kit) == 11 and {k: v["sha256"] for (k,), v in kit.items()} == request["inputs"], "kit")
    tests = request["synthetic_only"]
    require(set(tests) == {"bounds.csv", "ledger.csv", "portfolios.csv"}
            and spec["inputs"] == {**request["inputs"], **{folder+k: v for k, v in tests.items()}}, "inputs")
    for line in data[folder+"handoff.sha256"].decode().splitlines():
        pin, name = line.split()
        require(digest(data[name]) == pin, "handoff "+name)
    require(request["market"] == "US" and request["signal"] == SIGNAL and request["boundary"] == "2020-03-02"
            and request["models"] == list(BOOKS) and request["authorization"] == "NOT_GRANTED"
            and request["scope"] == "PREPARATION_ONLY" and request["policy"] == "STRICT"
            and request["transition"] == request["submission"] == "STOP" and request["event_coverage"] == "UNKNOWN"
            and all(request[k] == 0 for k in ("allowed_new_observations", "allowed_optimizations",
                    "allowed_trades", "annual_slots_granted", "price_reads")), "request")
    return spec, {name: data[name] for name in spec["inputs"]}


def opening(data):
    pre = index(rows(data[R44+"inputs/preflight.csv"]), "model")
    require(set(pre) == {(m,) for m in BOOKS}, "books")
    accounts = {}
    for m in BOOKS:
        p = pre[m,]
        raw = data[R34+f"inputs/{m}.account.json"]
        a = json.loads(raw)
        require(digest(raw) == p["account_sha256"] and a["model"] == m and a["complete"]
                and a["as_of"] == p["signal"] == SIGNAL and a["queue"] == []
                and p["submission"] == p["transition"] == "STOP" and p["price_reads"] == "0"
                and Q(a["cash"]) == Q(p["reserve_usd"])+Q(p["unused_usd"]), "snapshot "+m)
        accounts[m] = a
    return pre, accounts


def reference(data, pre, accounts):
    tickets = index(rows(data[R43+"inputs/tickets.csv"]), "model", "security_id")
    orders = index(rows(data[R43+"results/sol_4/output/prices.csv"]), "model", "security_id")
    limits = index(rows(data[R44+"inputs/conditions.csv"]), "security_id")
    bounds = index(rows(data[R43+"results/sol_1/output/bounds.csv"]), "model")
    require(len(tickets) == 59 and len(orders) == 41 and len(limits) == 19 and len(bounds) == 3
            and set(orders) == {k for k, t in tickets.items() if int(t["change"])}, "package keys")
    report = []
    for m in BOOKS:
        p, account, ref = pre[m,], accounts[m], bounds[m,]
        cash = Q(account["cash"])
        requests, saved = {}, {}
        for (model, sid), t in tickets.items():
            if model != m:
                continue
            require(all(t[k] == p[k] for k in K) and t["submission"] == "STOP", "ticket")
            held, target, saved[sid] = int(t["held"]), int(t["target"]), int(t["change"])
            cents = 0
            if held != target:
                c = limits[sid,]
                cents = int(c["limit_cents"])
                require(c["trade_side"] == ("BUY" if target > held else "SELL")
                        and Q(t["mark_usd"])*100 == int(c["mark_cents"]), "limit side")
            if saved[sid]:
                r = orders[m, sid]
                require(all(r[k] == p[k] for k in K) and Q(r["limit_usd"])*100 == cents
                        and int(r["quantity"]) == abs(saved[sid])
                        and r["trade_side"] == ("BUY" if saved[sid] > 0 else "SELL"), "signed order")
            requests[sid] = Request(held, target, cents)
        require(len(requests) == int(p["rows"]) and sum(bool(v) for v in saved.values()) == int(p["nonzero"])
                and {k: r.held for k, r in requests.items() if r.held} == dict(account["positions"]), "holdings")
        ladder = Staircase(requests)
        require(ref["signal"] == SIGNAL and cash == Q(ref["cash_before_usd"])
                and ladder.full == Q(ref["full_reserve_usd"]) and ladder.package(cash) == saved
                and reserve(requests, saved) == Q(p["reserve_usd"]), "R43 quantities")
        cell = ladder.cell(cash)
        lo, hi = cell.lower, cell.upper
        if hi is None:
            raise ValueError("STOP unbounded R43")
        for edge, amount, included in (("lower", lo, "YES"), ("upper", hi, "NO")):
            require(Q(int(ref[edge+"_usd_num"]), int(ref[edge+"_usd_den"])) == amount
                    and ref[edge+"_included"] == included, "R43 interval")
        lower_micro, upper_micro = ceil(lo*MICRO), ceil(hi*MICRO)-1
        down, up = cash*MICRO-lower_micro, upper_micro-cash*MICRO
        require(down == int(ref["max_decrease_micro_usd"]) and up == int(ref["max_increase_micro_usd"])
                and down+1 == int(ref["first_decrease_micro_usd"]) and up+1 == int(ref["first_increase_micro_usd"])
                and Q(lower_micro-1, MICRO) == Q(ref["first_lower_cash_usd"])
                and Q(upper_micro+1, MICRO) == Q(ref["first_higher_cash_usd"]), "R43 neighbors")
        for point, expected in ((lo, True), (hi, False), (Q(lower_micro-1, MICRO), False),
                                (Q(lower_micro, MICRO), True), (Q(upper_micro, MICRO), True),
                                (Q(upper_micro+1, MICRO), False)):
            require((ladder.package(point) == saved) == cell.contains(point) == expected, "boundary")
        report.append(dict(model=m, checked_lines=len(saved), cash_usd=cash, full_reserve_usd=ladder.full,
                           lower_num=lo.numerator, lower_den=lo.denominator, lower_included="YES",
                           upper_num=hi.numerator, upper_den=hi.denominator, upper_included="NO",
                           max_decrease_usd=down/MICRO, max_increase_usd=up/MICRO, validation="PASS",
                           scope="FIXED_R43_ONLY"))
    return report
