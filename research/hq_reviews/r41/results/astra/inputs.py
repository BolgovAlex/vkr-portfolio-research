"""Выбор только опубликованных входов на сигнал 28.02.2020"""
import csv
from fractions import Fraction as Q
from hashlib import sha256
import io
import json
from itertools import product
from pathlib import Path

from bounds import require, fixed

SIGNAL = "2020-02-28"
HQ = "research/hq_reviews/"
PREV = HQ+"r40/"
ASTRA = PREV+"results/astra/output/"
HERE = HQ+"r41/"
PIN = "52093bcb2299869fd652e0c3e35dec1e3e0071cb2eaf289b39eb37285d6e1abd"
MODES = ("separate", "once")
PAIRS = {"B-H": "b_minus_h_bp", "B-M": "b_minus_m_bp", "H-M": "h_minus_m_bp"}


def digest(raw):
    return sha256(raw).hexdigest()


def rows(raw):
    return list(csv.DictReader(io.StringIO(raw.decode()), strict=True))


def index(records, *keys):
    data = {}
    for r in records:
        key = tuple(r[k] for k in keys)
        require(all(key) and key not in data, f"key {key}")
        data[key] = r
    return data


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
    require(json.loads(data[HERE+"inputs.json"])["roles"]["astra"] == spec["astra"], "R40 version")
    handoff = {n: v for v, n in (s.split() for s in data[HERE+"inputs/handoff.sha256"].decode().splitlines())}
    kit = {r["path"]: r["sha256"] for r in rows(data[HERE+"inputs/kit.csv"])}
    for name, pin in spec["sha256"].items():
        if name.startswith(HERE+"inputs/") and not name.endswith(".sha256"):
            require(handoff[name] == pin, "handoff "+name)
        elif not name.startswith(HERE) and name != PREV+"HQ_REVIEW_R40.md":
            require(kit[name] == pin, "kit "+name)
    return spec, data


def samples(data):
    raw = rows(data[ASTRA+"scenarios.csv"])
    values = index(raw, "interpolation", "forecast", "portfolio", "scenario")
    keys = list(product(MODES, "HB", "HBM"))
    require(set(values) == {(*k, str(i)) for k in keys for i in range(1, 61)}, "720 scenarios")
    for row in raw:
        g = Q(row["multiplier"])
        require(Q(1, 2) < g < 2 and int(row["below_one"]) == (g < 1), "R40 multiplier range")
    forecasts = index(rows(data[HERE+"inputs/forecasts.csv"]), "interpolation", "forecast")
    require(set(forecasts) == set(product(MODES, "HB")) and
            all(r["realized"] == "UNKNOWN" for r in forecasts.values()), "forecasts")
    return ({k: tuple(Q(values[*k, str(i)]["multiplier"]) for i in range(1, 61)) for k in keys},
            forecasts)


def books(data):
    b = index(rows(data[ASTRA+"books.csv"]), "portfolio")
    c = index(rows(data[PREV+"inputs/combined.csv"]), "model")
    marks = index(rows(data[PREV+"inputs/limits.csv"]), "model", "signal", "price")
    require(set(b) == set(c) == set(product("HBM")), "books")
    require(set(marks) == set(product("HBM", (SIGNAL,), ("MARK", "LIMIT"))), "limits")
    require(all((r["scope"], r["authorization"], r["submission"]) ==
                ("CONDITIONAL", "NOT_GRANTED", "STOP") for r in marks.values()), "scope")
    result, report = {}, []
    for model in "HBM":
        row, control = b[model,], c[model,]
        mark, limit = (marks[model, SIGNAL, p] for p in ("MARK", "LIMIT"))
        nav, fee, after, residual = (Q(row[k+"_usd"]) for k in
                                     ("nav_before", "commission", "nav_after", "residual"))
        turnover = Q(row["buys_usd"]) + Q(row["sells_usd"])
        require(turnover == Q(control["turnover_usd"]) and fee == turnover*Q("0.0003")
                and nav-fee == after == Q(mark["full_nav_usd"]), "MARK NAV or fee")
        cap = turnover/1000
        # Разность двух NAV после затрат уже включает изменение комиссии
        full = after-Q(limit["full_nav_usd"])
        require(cap == Q(control["loss_cap_usd"]) and 0 < cap < full < residual
                and mark["full_equity_usd"] == limit["full_equity_usd"]
                and mark["rights_usd"] == limit["rights_usd"]
                and full == sum(Q(mark[k])-Q(limit[k]) for k in ("full_settled_usd", "full_unsettled_usd")),
                "loss amounts")
        result[model] = (nav, cap, full)
        report.append(dict(portfolio=model, nav_before_usd=fixed(nav, 6), turnover_usd=fixed(turnover, 2),
                           mark_fee_usd=fixed(fee, 6), cap_usd=fixed(cap, 6), limit_loss_usd=fixed(full, 6),
                           residual_at_limit_usd=fixed(residual-full, 6)))
    return result, report
