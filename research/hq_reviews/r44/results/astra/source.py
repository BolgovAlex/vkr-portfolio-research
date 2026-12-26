"""Проверка закрепленных версий и привязка тестовых таблиц"""
import csv
from fractions import Fraction as Q
from hashlib import sha256
import io
from itertools import product
import json

from nav import BOOKS, CASES, FEE, SCOPE, Book, Position, Range, require

HQ = "research/hq_reviews/"
R34, R42, R43, HERE = (HQ+r+"/" for r in ("r34", "r42", "r43", "r44"))
SIGNAL = "2020-02-28"
K = ("model", "signal", "account_sha256", "queue_sha256", "targets_sha256")
PIN = "b8b0f978fa5f3e84af41d39395d7ea1dd4fc09858d8606601e09b68fd4f26acb"
FE = ("CUSIP.337932107", "2020-02-06", "2020-03-01")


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
    for name, pin in spec["sha256"].items():
        file = root/name
        require(file.is_file() and not file.is_symlink(), name)
        data[name] = file.read_bytes()
        require(digest(data[name]) == pin, name+" SHA-256")
    require(json.loads(data[HERE+"inputs.json"])["roles"]["astra"] == spec["astra"], "R43")
    handoff = {n: v for v, n in (s.split() for s in data[HERE+"inputs/handoff.sha256"].decode().splitlines())}
    kit = {r["path"]: r["sha256"] for r in rows(data[HERE+"inputs/kit.csv"])}
    for name, pin in spec["sha256"].items():
        if name.startswith(HERE+"inputs/") and not name.endswith(".sha256"):
            require(handoff[name] == pin, "handoff "+name)
        if not name.startswith(HERE):
            require(kit[name] == pin, "kit "+name)
    return spec, data


def controls(data):
    pre = index(rows(data[HERE+"inputs/preflight.csv"]), "model")
    opening = index(rows(data[R34+"inputs/next.csv"]), "model")
    balances = index(rows(data[R42+"results/sol_2/output/balances.csv"]), "model", "mode")
    queue = index(rows(data[R42+"results/sol_3/output/queue.csv"]),
                  "model", "mode", "security_id", "origin", "planned_date")
    require(set(pre) == set(opening) == {(m,) for m in BOOKS} and len(queue) == 54
            and len(balances) == 9, "opening controls")
    result = {}
    for m in BOOKS:
        p, initial = pre[m,], opening[m,]
        raw = data[R34+f"inputs/{m}.account.json"]
        a = json.loads(raw)
        require(a["as_of"] == p["signal"] == initial["signal"] == SIGNAL and a["model"] == m
                and a["complete"] and a["queue"] == [] and a["sha256"] == initial["snapshot_sha256"]
                and digest(raw) == p["account_sha256"] == initial["account_sha256"]
                and p["queue_sha256"] == initial["queue_sha256"] and initial["authorization"] == "NOT_GRANTED"
                and p["transition"] == p["submission"] == "STOP" and p["price_reads"] == "0", "version")
        rights = {(r["security_id"], r["origin"], r["planned"]): Q(r["amount"]) for r in a["rights"]}
        require(len(rights) == len(a["rights"]) == int(p["open_rights"]) == 6 and FE in rights, "rights")
        cash, total = Q(a["cash"]), sum(rights.values())
        reserve = Q(p["reserve_usd"])
        require(cash-reserve == Q(p["unused_usd"]) >= 0, "reserve")
        for mode in ("STRICT", "KEEP", "PLAN_CLOSE"):
            b = balances[m, mode]
            require(b["submission"] == "STOP" and b["actual_available"] == b["actual_credit"] == "UNKNOWN"
                    and Q(b["cash_before_usd"]) == cash and Q(b["rights_before_usd"]) == total, "initial balance")
            for key, amount in rights.items():
                r = queue[m, mode, *key]
                action = {"STRICT": "STOP", "KEEP": "PRESERVE", "PLAN_CLOSE": "CLOSE"}[mode]
                require(r["account_sha256"] == p["account_sha256"] and r["queue_sha256"] == p["queue_sha256"]
                        and Q(r["amount_usd"]) == amount
                        and r["action"] == (action if key == FE else "PRESERVE"), "right")
            if mode == "STRICT":
                require(b["status"] == "STOP" and b["nav_delta_usd"] == "UNKNOWN", "strict")
                continue
            fe = queue[m, mode, *FE]
            t = rights[FE] if mode == "PLAN_CLOSE" else Q(0)
            require(b["status"] == "CONDITIONAL" and Q(fe["available_today_usd"]) == 0
                    and Q(fe["credit_close_usd"]) == Q(fe["available_next_usd"]) == t
                    and Q(b["cash_after_close_usd"]) == cash+t and Q(b["rights_after_usd"]) == total-t
                    and Q(b["nav_delta_usd"]) == 0, "FE transfer")
        result[m] = (p, Q(initial["nav_usd"]), cash, total, rights[FE], reserve, a["positions"])
    return result


def positions(data, opening):
    cond = index(rows(data[HERE+"inputs/conditions.csv"]), "security_id")
    domains = {sid: Range(int(r["mark_cents"]), int(r["limit_cents"]), r["trade_side"])
               for (sid,), r in cond.items()}
    tickets = index(rows(data[R43+"inputs/tickets.csv"]), "model", "security_id")
    orders = index(rows(data[R43+"results/sol_4/output/prices.csv"]), "model", "security_id")
    require(len(tickets) == 59 and len(orders) == 41 and len(domains) == 19
            and set(orders) == {k for k, t in tickets.items() if int(t["change"])}, "keys")
    books = {}
    for m in BOOKS:
        p, nav, cash, rights, credit, reserve, initial = opening[m]
        selected = {sid: t for (book, sid), t in tickets.items() if book == m}
        require(len(selected) == int(p["rows"]) and
                sum(int(t["change"]) != 0 for t in selected.values()) == int(p["nonzero"]), "coverage")
        items = {}
        for sid, t in selected.items():
            require(all(t[k] == p[k] for k in K) and t["submission"] == "STOP", "ticket")
            item = Position(int(t["held"]), int(t["change"]))
            if not (item.held or item.change):
                continue
            items[sid] = item
            d = domains[sid]
            require(Q(t["mark_usd"])*100 == d.mark, "mark")
            if item.change:
                r = orders[m, sid]
                require(all(r[k] == p[k] for k in K) and int(r["quantity"]) == abs(item.change)
                        and Q(r["mark_usd"])*100 == d.mark and Q(r["limit_usd"])*100 == d.limit
                        and r["trade_side"] == d.side == ("BUY" if item.change > 0 else "SELL")
                        and r["actual_depth"] == r["actual_execution"] == "UNKNOWN", "condition")
        require(len(dict(initial)) == len(initial)
                and dict(initial) == {s: v.held for s, v in items.items() if v.held}, "held")
        require(cash+rights+sum(Q(v.held*domains[s].mark, 100) for s, v in items.items()) == nav, "NAV")
        require(sum(Q(max(0, v.change)*domains[s].limit, 100)*(1+FEE) for s, v in items.items()) == reserve,
                "limit reserve")
        books[m] = Book(nav, cash, rights, credit, reserve, items)
    for (sid,), r in cond.items():
        require(set(r["order_books"].split("|")) == {m for m in BOOKS if (m, sid) in orders}
                and set(r["valuation_or_order_books"].split("|")) == {m for m in BOOKS if sid in books[m].positions}
                and r["submission"] == "STOP" and r["price_reads"] == "0", "coverage by issue")
    return books, domains


def synthetic(raw, domains):
    data = index(rows(raw), "case", "security_id")
    require(set(data) == set(product(CASES, domains)), "synthetic keys")
    result = {}
    for case in CASES:
        vector = {}
        for sid, d in domains.items():
            r = data[case, sid]
            expected = {"MARK": d.mark, "TOUCH": d.limit, "NONE": d.none,
                        d.side+"_ONLY": d.limit}.get(case, d.none)
            require(r["scope"] == SCOPE and int(r["close_cents"]) == expected, "synthetic price")
            vector[sid] = int(r["close_cents"])
        result[case] = vector
    return result
