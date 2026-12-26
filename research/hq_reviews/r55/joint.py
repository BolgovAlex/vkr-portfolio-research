"""Совместный прием цен, начислений, позиций и счета одной искусственной сессии."""
import csv
from fractions import Fraction as F
import importlib.util
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
BASE = HERE.parent / "r54"
INPUT = BASE / "inputs"
MODELS = "HBM"
POLICIES = ("KEEP", "PLAN_CLOSE")


def require(ok, *where):
    if not ok:
        raise ValueError(("STOP", *where))


def by(owner, table, keys):
    directory = (BASE if owner == "base" else HERE) / "inputs"
    if owner not in ("base", "hq"):
        directory = BASE / "results" / owner / "output"
    data = {}
    with (directory / (table + ".csv")).open(encoding="utf-8", newline="") as src:
        for r in csv.DictReader(src):
            key = tuple(r[k] for k in keys.split())
            require(r["scope"] == "SYNTHETIC_ONLY" and key not in data, table, key)
            data[key] = r
    return data


def module(role):
    path = BASE / "results" / role / "bridge.py"
    spec = importlib.util.spec_from_file_location("r54_" + role, path)
    api = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = api
    spec.loader.exec_module(api)
    return api


def match(record, actual, fields):
    for k in fields.split():
        require(F(record[k]) == actual[k], k, record[k], actual[k])


def run():
    positions = module("sol_1").positions
    account = module("sol_2").account
    entitlements = module("sol_3").entitlements
    quotes = module("sol_4").quotes
    prices = by("sol_4", "prices", "tick security_id")
    exposures = by("sol_1", "exposure", "model method tick")
    income = by("sol_3", "income", "model policy")
    ledger = by("sol_2", "ledger", "model method policy tick")
    coefficients = by("astra", "affine", "model method security_id")
    revisions = by("hq", "revisions", "model security_id")
    coverage = [len(t) for t in (prices, exposures, income, ledger, coefficients, revisions)]
    require(coverage == [380, 120, 6, 240, 114, 41], coverage)
    revisions_at = {k: int(r["correction_tick"]) for (k,), r in
                    by("base", "universe", "security_id").items() if r["need_price"] == "YES"}
    rights = {}
    for m in MODELS:
        try:
            entitlements(INPUT, m, "STRICT")
        except ValueError as ex:
            require("FE" in str(ex) or "337932107" in str(ex), m, "reason", str(ex))
        else:
            raise ValueError(("STOP", m, "STRICT"))
        for policy in POLICIES:
            item = entitlements(INPUT, m, policy)
            match(income[m, policy], item, "old_micro earned_micro paid_micro open_micro open_count")
            rights[m, policy] = item
    original = quotes(INPUT, 0)
    for tick in range(20):
        marks = quotes(INPUT, tick)
        require(marks.keys() == revisions_at.keys() == original.keys(), tick)
        for k in marks:
            require(marks[k] == int(prices[str(tick), k]["cents"]), tick, k)
        for m in MODELS:
            levels = {}
            for method, trade in (("LOCKED", original), ("RESTATED", marks)):
                pos = positions(INPUT, m, trade, marks)
                row = exposures[m, method, str(tick)]
                match(row, pos, "fills failed_exits equity_micro")
                for policy in POLICIES:
                    value = account(INPUT, m, pos, rights[m, policy])
                    match(ledger[m, method, policy, str(tick)], value,
                          "cash_micro pending_micro open_micro equity_micro nav_micro unused_reserve_micro")
                    match(row, value, "nav_micro")
                    levels[method] = value["nav_micro"]
                terms = [coefficients[m, method, k] for k in marks]
                base = {int(r["base_micro"]) for r in terms}
                require(len(base) == 1, m, method)
                delta = sum(int(r["delta_micro"]) for r in terms
                            if revisions_at[r["security_id"]] <= tick)
                require(levels[method] == base.pop() + delta, m, method, tick)
            effect = sum(int(r["delta_micro"]) for (book, k), r in revisions.items()
                         if book == m and revisions_at[k] <= tick)
            require(levels["RESTATED"] - levels["LOCKED"] == effect, m, tick, "fees")
    print("MATCH 380 prices, 6 income states, 120 positions, 240 accounts, 114 coefficients, 41 orders")


if __name__ == "__main__":
    run()
