"""Подготовка фиксированных составов и четырех сохраненных матриц R51"""

import csv
import hashlib
import io
import json
import math
from dataclasses import dataclass
from fractions import Fraction as F
from pathlib import Path

PIN = "e7ad44d905281dcc2441ad9027080786b29bea7ab7a8ec624b22a93618a3e805"
SCOPE = "PREFIX_R25_R33"
SIGNAL, START, END = "2020-01-31", "2020-02-03", "2020-02-28"
BOOKS = ("H", "B", "M")
PAIRS = ("B-H", "H-M", "B-M")
FORECASTS = ("history", "boosted_market")
METHODS = ("once", "separate")
N = 60


def check(ok, label):
    if not ok:
        raise ValueError(f"STOP: {label}")


def read(root):
    manifest = Path(__file__).with_name("inputs.json").read_bytes()
    check(hashlib.sha256(manifest).hexdigest() == PIN, "inputs.json")
    spec = json.loads(manifest)
    tables = {}
    for path, digest in {**spec["inputs"], **spec["kit"]}.items():
        f = Path(path)
        if f.suffix not in (".csv", ".json"):
            continue
        data = (root / f).read_bytes()
        check(hashlib.sha256(data).hexdigest() == digest, path)
        if f.stem == "attribution":
            continue
        if f.suffix == ".csv":
            tables[f.stem] = list(csv.DictReader(io.StringIO(data.decode("utf-8"))))
        else:
            key = f.parent.name[0] if f.stem == "matrices" else f.stem
            tables[key] = json.loads(data)
    check({r["path"]: r["sha256"] for r in tables["kit"]} == spec["kit"], "kit")
    return tables


def index(rows, *keys):
    result = {tuple(r[k] for k in keys): r for r in rows}
    check(len(result) == len(rows), keys)
    return result


@dataclass(frozen=True)
class Book:
    value: int
    exit_fee: int
    full_fee: int
    exit_amounts: tuple[int, ...]
    full_amounts: tuple[int, ...]


def scenarios(tables):
    f = tables["forecast"]
    ids, intervals = f["ids"], f["intervals"]
    check(f["signal"] == SIGNAL and f["weight"] == "1/60" and
          set(f["forecasts"]) == set(FORECASTS) and len(ids) == len(set(ids)) == 16, "forecast")
    check(len(intervals) == N and intervals == sorted(intervals) and
          len(set(map(tuple, intervals))) == N and intervals[-1][-1] == f["last_train_exit"] < SIGNAL,
          "intervals")
    matrices = {}
    for code, forecast in zip(("H", "B"), FORECASTS, strict=True):
        check(set(tables[code]) == set(METHODS), code)
        for method in METHODS:
            rows = tables[code][method]["rows"]
            check(len(rows) == N and all(len(r) == 16 for r in rows), (method, forecast))
            check(all(type(x) in (float, int) and math.isfinite(x) for r in rows for x in r), "binary64")
            matrices[method, forecast] = tuple(tuple(F.from_float(float(x)) for x in r) for r in rows)
    return ids, intervals, matrices


def check_full(m, positions, panel, rights):
    # Обособленная сверка стоимости из протокола, без передачи исходов в сценарии
    gain = sum(int(r["after"])*(int(r["close_0228_cents"])-int(r["close_0203_cents"]))*10000
               for r in positions.values())
    new = F(0)
    for (model, security, origin), r in rights.items():
        if m == model and START < origin <= END:
            q = int(positions[security]["after"])
            check(r["entry"] == "NEW_IN_WINDOW" and q == int(r["quantity_before"]) and
                  q*F(r["per_share_usd"]) == F(r["amount_usd"]), (m, security, origin))
            new += F(r["amount_usd"])*1000000
    check(int(panel[m, START]["nav_micro"]) + gain + new == int(panel[m, END]["nav_micro"]),
          (m, "FULL"))


def holdings(tables, ids):
    for name in ("panel", "trades", "positions"):
        check(all(r["scope"] == SCOPE for r in tables[name]), name)
    marks = index(tables["marks"], "security_id")
    closes = index(tables["closes"], "security_id")
    trades = index(tables["trades"], "model", "execution", "security_id")
    panel = index(tables["panel"], "model", "date")
    positions = index(tables["positions"], "model", "security_id")
    rights = index(tables["rights"], "model", "security_id", "origin")
    check(len(marks) == 22 and marks.keys() == closes.keys() and
          set(ids) == {s for (s,), r in marks.items() if r["active"] == "1"}, "universe")
    check(set(positions) == {(m, s) for m in BOOKS for (s,) in marks} and
          len(panel) == 123 and len(trades) == 64, "keys")
    used = set()
    books = {}
    for m in BOOKS:
        pos = {s: positions[m, s] for (s,) in marks}
        marked = equity = exits = fees = 0
        for s, r in pos.items():
            active = s in ids
            q, d, after, price, fee = (int(r[k]) for k in
                ("before", "change", "after", "close_0203_cents", "fee_micro"))
            mark, close = marks[s,], closes[s,]
            check(mark["signal"] == SIGNAL and mark["next_session"] == close["date"] == START and
                  F(mark["mark_usd"])*100 == int(r["mark_cents"]) and
                  F(close["close_usd"])*100 == price > 0, (m, s, "price"))
            check(r["active"] == str(int(active)) and
                  r["column_index0"] == (str(ids.index(s)) if active else "") and
                  q+d == after and min(q, after) >= 0 and (active or after == 0), (m, s, "lots"))
            if q:
                key = m, "2020-01-02", s
                t = trades[key]
                check(int(t["signed_qty"]) == q and int(t["held"]) == 0, key)
                used.add(key)
            if d:
                key = m, START, s
                t = trades[key]
                check(t["signal"] == SIGNAL and int(t["held"]) == q and int(t["signed_qty"]) == d and
                      int(t["price_cents"]) == price and int(t["commission_micro"]) == fee, key)
                used.add(key)
            check(fee == 3*abs(d)*price, (m, s, "fee"))
            marked += q*int(r["mark_cents"])*10000
            equity += after*price*10000
            fees += fee
            if not active:
                exits += fee
        for date, amount in ((SIGNAL, marked), (START, equity)):
            row = panel[m, date]
            check(amount == int(row["equity_micro"]) and
                  amount + sum(int(row[j+"_micro"]) for j in ("cash", "pending", "rights")) ==
                  int(row["nav_micro"]), (m, date))
        v = int(panel[m, START]["nav_micro"]) + fees
        change = sum(int(r["before"])*(int(r["close_0203_cents"])-int(r["mark_cents"]))*10000
                     for r in pos.values())
        check(v == int(panel[m, SIGNAL]["nav_micro"]) + change and v > fees, (m, "V"))
        check_full(m, pos, panel, rights)

        def amounts(key):
            return tuple(int(pos[s][key])*int(pos[s]["close_0203_cents"])*10000 for s in ids)

        books[m] = Book(v, exits, fees, amounts("before"), amounts("after"))
    check(used == set(trades), "trades")
    return books
