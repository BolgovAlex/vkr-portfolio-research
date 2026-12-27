"""Сверка экономических величин, дат и знаменателей пяти работ R78"""
from collections import defaultdict
from decimal import Decimal as D
from fractions import Fraction as F
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import joint as j

P = j.HERE.parent / "r78/results"


def output(role, name):
    return j.read(P / role / "output" / (name + ".csv"))


def summary(role):
    return json.loads((P / role / "output/summary.json").read_text())


def index(rows, *fields):
    keys = {tuple(row[name] for name in fields): row for row in rows}
    j.need(len(keys) == len(rows), "duplicate", fields)
    return keys


def compare_periods():
    a = index(j.read(j.HERE / "inputs/comparisons.csv"), "year", "i", "pair")
    b = index(output("astra", "periods"), "year", "i", "pair")
    c = index(output("sol_2", "intervals"), "year", "period", "pair")
    d = index(output("sol_3", "intervals"), "year", "i", "pair", "variant")
    days = index(output("sol_2", "daily"), "year", "date")
    j.need(a.keys() == b.keys() == c.keys() and len(a) == 99 and len(d) == 396 and len(days) == 692,
           "calendar")
    accounts = j.accounts()
    seen = set()
    for key, row in a.items():
        y, i, pair = key
        for other in (b[key], c[key]):
            j.need(all(other[f] == row[f] for f in ("start", "end", "sessions")), key)
        growth = F(row["ratio"])
        j.need(growth == F(b[key]["ratio"]) == F(c[key]["endpoint_growth_ratio"]), key)
        j.need(row["meets"] == b[key]["at_least"], key)
        j.need(abs(D(c[key]["d_bp"]) - D(row["d_bp"])) <= D("0.00000051"), key)
        j.need(abs(D(c[key]["before_last_bp"]) + D(c[key]["last_day_bp"])
                   - D(row["d_bp"])) <= D("0.00000101"), key)
        for option, omit in (("original", ()), ("rights", (j.RIGHTS,)), ("sales", (j.SALES,)),
                             ("both", (j.RIGHTS, j.SALES))):
            variant = d[*key, option]
            j.need(variant["status"] == "OK" and F(variant["original_ratio"]) == growth, key, option)
            j.need(all(variant[f] == row[f] for f in ("start", "end", "sessions")), key, option)
            adjusted = j.relative(accounts, y, pair, row["start"], row["end"], omit)
            j.need(F(variant["adjusted_ratio"]) == adjusted, key, option)
        if pair == "B-M":
            for day in accounts[y, "B"]:
                if row["start"] < day <= row["end"]:
                    item = days[y, day]
                    j.need(item["period"] == i and item["pair_identity"] == "EXACT", key, day)
                    j.need(abs(D(item["B_M_bp"]) - D(item["B_H_bp"]) - D(item["H_M_bp"]))
                           <= D("0.000001"), day)
                    j.need((y, day) not in seen, key, day)
                    seen.add((y, day))
    j.need(seen == days.keys(), "day coverage")
    print("MATCH 99 periods, 396 valuation variants, 692 days")


def compare_years():
    annual = index(j.read(j.HERE / "inputs/annual.csv"), "year", "pair")
    rates = index(summary("astra")["estimates"], "scope", "pair")
    costs = index(summary("sol_1")["cases"], "year", "pair", "link")
    points = index(output("sol_4", "thresholds"), "year", "pair")
    j.need(annual.keys() == points.keys() and len(annual) == 9 and len(costs) == 27, "years")
    gross = defaultdict(F)
    for r in output("sol_4", "market_keys"):
        p = F(r["price_usd"])
        for m in "HBM":
            gross[r["year"], m, r["execution"]] += F(r["quantity_" + m]) * p
    batches = index(j.read(j.SHARED / "batches.csv"), "year", "model", "execution")
    j.need(set(gross) <= set(batches) and len(batches) == 108, "batches")
    base = defaultdict(F)
    for key, row in batches.items():
        j.need(gross[key] == F(row["gross_usd"]), key)
        base[key[:2]] += gross[key] * 100 / F(row["pre_proxy_usd"])
    for key, r in annual.items():
        year, pair = key
        rate = rates[key]
        j.need(abs(D(rate["mean_bp"]) - D(r["mean_bp"])) <= D("0.0000000006"), key)
        j.need(rate["positives"] == int(r["positive"]) and rate["at_least"] == int(r["meets"]), key)
        proxy = base[year, pair[0]] - base[year, pair[-1]]
        for mode in ("common", "independent", "by_date"):
            j.need(F(costs[*key, mode]["proxy_pp"]) == proxy, key, mode)
        j.need(abs(j.decimal(proxy) - D(r["annual_turnover_gap_proxy_pp"])) <= D("0.000000000051"), key)
        gap = F(r["annual_gap_usd"])
        pt = points[key]
        j.need(F(pt["initial_difference_usd"]) == gap, key)
        if pt["first_loss_cap_bp"]:
            j.need(gap - F(pt["touch_cost_x_usd"]) + F(pt["touch_cost_y_usd"]) == 0, key)
    unpriced = output("sol_4", "unknown_outcomes")
    j.need(len(unpriced) == 25 and all(r["status"] == "UNKNOWN" and not r["execution_price_usd"]
                                     for r in unpriced), "unconfirmed")
    print("MATCH 108 batches, 27 turnover cases, 9 annual price boundaries, 25 unknown outcomes")


if __name__ == "__main__":
    compare_periods()
    compare_years()
