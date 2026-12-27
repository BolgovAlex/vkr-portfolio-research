"""Точные проверки на вымышленных примерах R73"""
from copy import deepcopy
from fractions import Fraction as F
import csv
import importlib.util
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
OLD = HERE.parent / "r73"
ROLES = ("astra", "sol_1", "sol_2", "sol_3", "sol_4")
START = 100_000_000_000
MARK = 10_000
CASH = 1_050_500_000


def need(ok, *msg):
    if not ok:
        raise ValueError(msg)


def module(role):
    base = OLD / "results" / role
    spec = importlib.util.spec_from_file_location("r73_" + role, base / "adapter.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    example = json.loads((base / "output/example.json").read_bytes())
    original = deepcopy(example["request"])
    response = mod.process(example["request"])
    need(example["response"] == response and example["request"] == original, "example", role)
    return mod.process


def call(services, role, op, expected="OK", **kwargs):
    request = dict(op=op, **kwargs)
    original = deepcopy(request)
    answer = services[role](request)
    need(request == original, "mutation", role)
    need(json.loads(json.dumps(answer, allow_nan=False)) == answer, "json", role)
    need(answer["status"] == expected, role, expected, answer.get("reason", ""))
    if expected != "OK":
        need(answer.get("reason"), "reason", role)
    return answer


def save(out, name, rows):
    with (out / (name + ".csv")).open("x", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def targets(services):
    rows = []
    for bp in (3, 10):
        for role, name in (("astra", "Kelly"), ("sol_1", "Markowitz")):
            r = call(services, role, "target", bp=bp, up_bp=606, down_bp=-594,
                     capital_micro=START, price_cents=MARK)
            x = F(r["x"])
            fee = F(bp, 10000)
            hi, lo = F(606, 10000) - fee, F(-594, 10000) - fee
            cap = 1 / (10+fee)
            need(0 <= x <= cap and 1 + x*lo > 0, "domain", name, bp)
            if role == "astra":
                derivative = (hi/(1+x*hi) + lo/(1+x*lo))/2
            else:
                derivative = (hi+lo)/2 - 3*x*((hi-lo)/2)**2
            if x == 0:
                need(derivative <= 0 and r["boundary"] == "ZERO", "zero")
            elif x == cap:
                need(derivative >= 0 and r["boundary"] == "CAP", "cap")
            else:
                need(derivative == 0 and r["boundary"] == "INNER", "interior")
            quantity = x*START/(MARK*10000)
            need(type(r["shares"]) is int and r["shares"] == quantity//1, "shares")
            rows.append(dict(method=name, bp=bp, x=str(x), boundary=r["boundary"],
                             d_zero=str((hi+lo)/2), d_solution=str(derivative),
                             quantity=str(quantity), shares=r["shares"]))
    return rows


def execution(services, bp, cash, held, sent, limit, price):
    query = dict(bp=bp, sent=sent, price_cents=price, limit_cents=limit)
    answer = call(services, "sol_4", "fill", **query)
    fill = sent if sent*(price-limit) <= 0 else 0
    nominal = abs(fill)*price*10000
    fee = abs(fill)*price*bp
    need((answer["filled"], answer["gross_micro"], answer["fee_micro"]) ==
         (fill, nominal, fee), "fill", query)
    result = call(services, "sol_2", "settle", **query, filled=answer["filled"],
                  fee_micro=answer["fee_micro"], cash_micro=cash, held=held)
    available = cash - (nominal+fee if fill>0 else 0)
    pending = nominal-fee if fill<0 else 0
    need(result["shares_after"] == held+fill and result["cash_after_micro"] == available
         and result["pending_micro"] == pending and result["nav_delta_micro"] == -fee
         and available+pending+(held+fill)*price*10000 == cash+held*price*10000-fee,
         "settlement", query)
    mark_amount = abs(fill)*MARK*10000
    cost = fill*(price-MARK)*10000 + fee
    need(available + pending + (held+fill)*MARK*10000 == cash+held*MARK*10000-cost,
         "purchase or sale relative to signal mark", query)
    return dict(**query, filled=fill, fee_micro=fee, cash_after_micro=available,
                pending_micro=pending, shares_after=held+fill, nav_delta_micro=-fee,
                fee_bp_of_100k=str(F(fee*10000, START)), mark_cents=MARK,
                cost_micro_vs_mark=cost, cost_bp_of_100k=str(F(cost*10000, START)),
                cost_bp_vs_mark=str(F(cost*10000, mark_amount)) if fill else "NA")


def receipts(services):
    rows = []
    for bp in (3, 10):
        limit = 105*MARK//100
        cost = limit*(10000+bp)
        amounts = [("base", CASH, 550000)]
        amounts.extend(("delta"+str(i), 10*cost+i, 0) for i in (-1, 0, 1))
        amounts.extend(("right"+str(i), CASH, 550000+i) for i in (-1, 1))
        for label, free, right in amounts:
            for state in ("OPEN", "PAID_LOCKED", "AVAILABLE"):
                funds = call(services, "sol_3", "funds", free_micro=free, right_micro=right, state=state)
                cash = funds["cash_micro"]
                need(cash == free + right*(state=="AVAILABLE") and
                     funds["receivable_micro"] == right*(state=="OPEN") and
                     funds["locked_micro"] == right*(state=="PAID_LOCKED"), "state", state)
                packet = call(services, "sol_1", "packet", cash_micro=cash, mark_cents=MARK, desired=10, bp=bp)
                sent = packet["sent"]
                need(sent == min(10, cash//cost) and packet["reserve_micro"] == sent*cost
                     and packet["limit_cents"] == limit, "packet", label)
                for price in (MARK, limit, limit+1):
                    result = execution(services, bp, cash, 0, sent, packet["limit_cents"], price)
                    rows.append(dict(case=label, state=state, free_micro=free, right_micro=right,
                                     cash_micro=cash, full_margin_micro=cash-10*cost,
                                     reserve_micro=packet["reserve_micro"], **result))
    return rows


def main(out):
    services = {role: module(role) for role in ROLES}
    math = targets(services)
    buys = receipts(services)
    sells = [execution(services, bp, 0, 10, -10, 9500, price) for bp in (3, 10)
             for price in (9499, 9500, MARK)]
    for bp in (3, 10):
        call(services, "sol_2", "settle", "STOP", bp=bp, sent=10, filled=10, limit_cents=10500,
             price_cents=MARK, fee_micro=10*MARK*bp, cash_micro=10*10500*(10000+bp)-1, held=0)
        call(services, "sol_2", "settle", "STOP", bp=bp, sent=-10, filled=-10, limit_cents=9500,
             price_cents=MARK, fee_micro=10*MARK*(13-bp), cash_micro=0, held=10)
    call(services, "sol_2", "settle", "STOP", bp=10, sent=10, filled=10, limit_cents=10500,
         price_cents=MARK, fee_micro=10*MARK*10, cash_micro=CASH, held=0)
    out.mkdir()
    for name, rows in (("targets", math), ("purchases", buys), ("sales", sells)):
        save(out, name, rows)
    print("MATCH analytical targets and synthetic cases", len(math), len(buys), len(sells),
          "5 STOP controls, 0 optimizer or portfolio runs")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
