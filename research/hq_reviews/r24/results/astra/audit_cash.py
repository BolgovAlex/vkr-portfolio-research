"""Денежный аудит R24 Astra без поиска экстремумов и импорта расчета"""
from collections import defaultdict
import csv
from fractions import Fraction as F
import hashlib
from itertools import product
import json
from pathlib import Path
import sys


KIT = "0306f01a57011bef0c5111a5a321121431305c6810d5bae391127f30a6188d2a"
DATES = {"2019-12-31": "2020-01-02", "2020-01-31": "2020-02-03"}
RADIUS = ("0", "1", "10", "100", "LIMIT")
MODES = ("FULL_CAP", "FREE_CAP")
PAIRS = ("B-H", "H-M", "B-M")
BOOKS = "HBM"
BASE = "signal execution pair radius mode"
POOL = "execution security_id side"
CONTROL = POOL+" model radius mode qty capacity filled walk_usd gross_usd fee_usd"
RATE = F(3, 10_000)


def check(ok, *info):
    if not ok:
        raise ValueError(" ".join(map(str, info)))


def index(path, fields, contract=None):
    data = {}
    with path.open(newline="", encoding="utf-8") as fp:
        reader = csv.DictReader(fp, strict=True)
        head = reader.fieldnames
        check(head and len(head) == len(set(head)), path.name, "header")
        if contract:
            check(head == contract.split(), path.name, "columns")
        for r in reader:
            check(None not in r and None not in r.values(), path.name, reader.line_num, "width")
            key = tuple(r[name] for name in fields.split())
            check(key not in data, path.name, key, "duplicate")
            data[key] = r
    return data


def keys(group, actual, expected):
    delta = set(expected) ^ actual.keys()
    check(not delta, group, "unexpected or missing key", min(delta, default=None))


def compare(data, key, expected):
    check(key in data, key, "missing")
    for field, value in expected.items():
        check(data[key][field] == str(value), key, field)


def inputs(folder):
    kit = folder/"kit.csv"
    check(hashlib.sha256(kit.read_bytes()).hexdigest() == KIT, "kit.csv", "SHA-256")
    for (name,), r in index(kit, "file").items():
        check(hashlib.sha256((folder/name).read_bytes()).hexdigest() == r["sha256"], name, "SHA-256")
    books = index(folder/"accounts.csv", "execution model")
    positions = index(folder/"positions.csv", "execution model security_id")
    orders = index(folder/"orders.csv", "execution model security_id")
    keys("books", books, product(DATES.values(), BOOKS))
    check(len(orders) == 67 and len(positions) == 106 and orders.keys() <= positions.keys(), "inputs")
    pools = defaultdict(dict)
    for (date, model, sid), p in positions.items():
        a = books[date, model]
        check(a["signal"] == p["signal"] and DATES[p["signal"]] == date, date, model, sid, "date")
        check(int(p["held"]) >= 0 and F(p["close_usd"]) > 0, date, model, sid, "position")
    for key, o in orders.items():
        date, model, sid = key
        k = date, sid, o["side"]
        check(k[2] in ("BUY", "SELL") and int(o["qty"]) > 0, key, "order")
        check(all(o[i] == positions[key][i] for i in ("signal", "held", "close_usd")), key, "position")
        check(k[2] == "BUY" or int(o["qty"]) <= int(o["held"]), key, "oversell")
        pools[k][model] = o
    check(len(pools) == 32, "pool count")
    for key, a in books.items():
        placed = [o for k, o in orders.items() if k[:2] == key]
        check(len(placed) == int(a["orders"]), key, "count")
        reserve = sum(int(o["qty"])*F(o["limit_usd"])*(1+RATE) for o in placed if o["side"] == "BUY")
        check(reserve == F(a["reserved_usd"]) <= F(a["signal_cash_usd"]), key, "reserve")
    return books, positions, pools


def prices(key, orders, radius, mode, witness):
    d = 1 if key[-1] == "BUY" else -1
    n = max(int(o["qty"]) for o in orders.values())
    terms = {(F(o["close_usd"]), F(o["limit_usd"])) for o in orders.values()}
    check(len(terms) == 1, key, "terms")
    c, limit = terms.pop()
    check(limit > 0 and d*(limit-c) >= 0, key, "limit")
    tail = limit
    if radius != "LIMIT":
        quote = c*(1+d*F(int(radius), 10_000))
        tail = min(quote, limit) if d > 0 else max(quote, limit)
    if witness is None:
        k = n if mode == "FULL_CAP" else n//2
        t = k//2
    else:
        k, t = int(witness["capacity"]), int(witness["at_close"])
        check(0 <= t <= k <= n and (mode == "FREE_CAP" or k == n), key, "capacity or prefix")
        check(witness["close_usd"] == str(c) and witness["tail_price_usd"] == str(tail), key, "prices")
    # Всем книгам показываем один и тот же ряд, начиная с первой акции
    ladder = [c]*t + [tail]*(k-t)
    check(all(d*(b-a) >= 0 for a, b in zip(ladder, ladder[1:])), key, "order")
    return ladder


def ledger(key, a, positions, trades, archive):
    cash = F(a["signal_cash_usd"])
    pending = spent = walk = fee = initial = equity = F(0)
    for k, pos in positions.items():
        if k[:2] != key:
            continue
        close = F(pos["close_usd"])
        balance = int(pos["held"])
        initial += balance*close
        if k[2] in trades:
            side, q, gross, commission, impact = trades[k[2]]
            if side == "BUY":
                spent += gross + commission
                balance += q
            else:
                pending += gross - commission
                balance -= q
            walk += impact
            fee += commission
        check(balance >= 0, k, "shares")
        equity += balance*close
    check(spent <= F(a["reserved_usd"]) <= cash, key, "spent")
    payment, rights = F(a["payment_after_trades_usd"]), F(a["closing_rights_usd"])
    settled = cash - spent + payment
    nav = settled + pending + equity + rights
    check(nav + walk + fee == cash + initial + payment + rights, key, "NAV identity")
    fields = dict(cash_usd=settled, pending_usd=pending, equity_usd=equity,
                  fee_usd=fee, nav_usd=nav)
    if archive:
        for name, value in fields.items():
            check(value == F(a["archive_"+name]), key, "archive", name)
    start = F(a["signal_nav_usd"])
    return dict(fields, rights_usd=rights, walk_usd=walk, return_bp=10_000*(nav-start)/start)


def scenario(inputs_, date, radius, mode, observations, prefix=None):
    books, positions, pools = inputs_
    archive = prefix is None and (radius, mode) == ("0", "FULL_CAP")
    trades = defaultdict(dict)
    for pool, orders in pools.items():
        if pool[0] != date:
            continue
        _, sid, side = pool
        witness = observations[prefix+(sid, side)] if prefix else None
        ladder = prices(pool, orders, radius, mode, witness)
        for model, order in orders.items():
            Q, c = int(order["qty"]), F(order["close_usd"])
            taken = ladder[:Q]
            q, gross = len(taken), sum(taken, F(0))
            fee = RATE*gross
            walk = sum((abs(price-c) for price in taken), F(0))
            trades[model][sid] = side, q, gross, fee, walk
            if not prefix:
                key = pool+(model, radius, mode)
                compare(observations, key, dict(qty=Q, capacity=len(ladder), filled=q, walk_usd=walk,
                                                gross_usd=gross, fee_usd=fee))
                if archive:
                    check(q == Q and gross == Q*c and fee == F(order["archive_fee_usd"]), key, "archive")
    return {m: ledger((date, m), books[date, m], positions, trades[m], archive) for m in BOOKS}


def audit(source, result):
    raw = inputs(source)
    controls = index(result/"controls.csv", POOL+" model radius mode", CONTROL)
    check(list(controls) == sorted(controls) and len(controls) == 670, "controls", "sort or count")
    check(b"\r" not in (result/"controls.csv").read_bytes(), "controls", "LF")
    packets = index(result/"control_accounts.csv", "signal execution radius mode model")
    bounds = index(result/"bounds.csv", BASE)
    proof = index(result/"witnesses.csv", BASE+" edge security_id side")
    accounts = index(result/"accounts.csv", BASE+" edge model")
    scope = [(day, DATES[day], pair, r, m) for day, pair, r, m in product(DATES, PAIRS, RADIUS, MODES)]
    edges = [row+(edge,) for row in scope for edge in ("LO", "HI")]
    keys("bounds", bounds, scope)
    keys("witnesses", proof, (edge+pool[1:] for edge in edges for pool in raw[2] if pool[0] == edge[1]))
    keys("accounts", accounts, (edge+(book,) for edge in edges for book in BOOKS))
    keys("control accounts", packets, ((day, DATES[day], r, m, book)
                                       for day, r, m, book in product(DATES, RADIUS, MODES, BOOKS)))
    archive = {}
    for day, radius, mode in product(DATES, RADIUS, MODES):
        date = DATES[day]
        books = scenario(raw, date, radius, mode, controls)
        for m in BOOKS:
            compare(packets, (day, date, radius, mode, m), books[m])
        if (radius, mode) == ("0", "FULL_CAP"):
            archive[date] = {m: b["return_bp"] for m, b in books.items()}
    for key in edges:
        day, date, pair, radius, mode, edge = key
        books = scenario(raw, date, radius, mode, proof, key)
        for m in BOOKS:
            compare(accounts, key+(m,), books[m])
        x, y = pair.split("-")
        gain = books[x]["return_bp"]-books[y]["return_bp"]
        compare(bounds, key[:-1], {"archive_bp": archive[date][x]-archive[date][y],
                                   "common_"+edge.lower()+"_bp": gain})
    return dict(status="PASS", controls=len(controls), control_accounts=len(packets), archive_accounts=6,
                bounds=len(bounds), edges=len(edges), witnesses=len(proof), accounts=len(accounts))


if __name__ == "__main__":
    try:
        print(json.dumps(audit(*map(Path, sys.argv[1:])), sort_keys=True))
    except (ValueError, KeyError, OSError, ArithmeticError, csv.Error, TypeError) as err:
        reason = type(err).__name__ if isinstance(err, OSError) else str(err)
        print(json.dumps(dict(status="STOP", reason=reason), sort_keys=True))
        sys.exit(2)
