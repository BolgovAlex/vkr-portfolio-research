"""Восстановление остатков исключительно по опубликованным движениям марта"""
from pathlib import Path
import json
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "r58"))
import common as c


def inspect(model, original):
    ledger = c.HERE / "record"
    def select(file):
        return [r for r in c.read(ledger / (file + ".csv")) if r["model"] == model]

    periods = c.calendar()[c.SIGNAL][0]
    day_index = c.index(select("daily"), "date")
    positions = c.index(select("positions"), "date", "security_id")
    orders = original["orders"]
    fills = c.index(select("fills"), "security_id")
    actions = select("events")
    c.require(set(day_index) == {(d,) for d in periods} and set(fills) == {(i,) for i in orders},
              model, "LEDGER_SCOPE")
    c.require(all(d in periods for d, _ in positions) and all(t["date"] in periods for t in actions),
              model, "SESSION")
    c.index(actions, "security_id", "origin", "action")
    stock = original["stock"].copy()
    dues = original["dues"].copy()
    initial, cash, pending = original["nav"], original["cash"], 0
    before = initial
    marks = original["marks"]
    totals = dict(earned=0, paid=0, cost=0, price=0, filled=0, turnover=0)
    for day in periods:
        row = day_index[day,]
        if day == "2020-03-05":
            cash += pending
            pending = 0
        old = sum(marks[i] * q for i, q in stock.items())
        signed = cost = earned = paid = 0
        if day == c.OPEN:
            for i, (q, limit, required) in orders.items():
                execution = fills[i,]
                p = int(execution["close_cents"])
                done = int(execution["fill"])
                c.require(execution["date"] == day and int(execution["order"]) == q and
                          int(execution["limit_cents"]) == limit and p > 0 and
                          done == (q if (limit - p)*q >= 0 else 0), day, model, i)
                fee = abs(done) * p * c.FEE
                c.require(fee == int(execution["fee_micro"]) and
                          int(execution["required_exit"]) == int(required), day, model, i, "FEE")
                if done < 0:
                    pending -= done * p * 10000 + fee
                else:
                    cash -= done * p * 10000 + fee
                cost += fee
                totals["filled"] += int(bool(done))
                totals["turnover"] += abs(done) * p * 10000
                signed += done * p
                qty = stock.get(i, 0) + done
                c.require(qty >= 0 and cash >= 0, day, i, "BUDGET")
                if qty:
                    stock[i] = qty
                else:
                    stock.pop(i, None)
        for t in actions:
            if t["date"] != day:
                continue
            i = t["security_id"]
            k = i, t["origin"]
            if t["action"] == "NO_HOLDING_UNKNOWN_TERMS":
                c.require(day != c.OPEN and i not in stock and t["amount_micro"] == "UNKNOWN", day, i)
                continue
            amount = int(t["amount_micro"])
            if t["action"] == "EARN":
                c.require(k not in dues and k[1] == day <= t["planned"] and amount >= 0, day, i, "EX")
                dues[k] = t["planned"], amount
                earned += amount
            else:
                c.require(t["action"] == "PAY_AFTER_TRADE" and dues.pop(k) == (t["planned"], amount)
                          and day >= t["planned"], day, i, "PAY")
                cash += amount
                paid += amount
        c.require(all(d > day for d, _ in dues.values()), day, "OVERDUE")
        observed = {i: int(r["shares"]) for (d,i),r in positions.items() if d == day}
        c.require(observed == stock, day, model, "QUANTITY")
        marks = {i: int(positions[day,i]["cents"]) for i in stock}
        value = sum(marks[i] * q for i,q in stock.items()) * 10000
        grant = sum(q for _, q in dues.values())
        nav = cash + pending + grant + value
        effect = value - (signed + old) * 10000
        c.require(nav - before == effect + earned - cost, day, model, "RESULT")
        before = nav
        for key, amount in dict(price=effect, earned=earned, paid=paid, cost=cost).items():
            totals[key] += amount
            c.require(int(row[key+"_micro"]) == amount, day, model, key)
        for key, amount in dict(cash=cash,unsettled=pending,rights=grant,equity=value,nav=nav).items():
            c.require(int(row[key+"_micro"]) == amount, day, model, key)
        c.require(int(row["stock_over_80"]) == int(5*value > 4*nav) and int(row["issues_over_10"]) ==
                  sum(marks[i]*q*100000 > nav for i,q in stock.items()), day, model, "EXPOSURE")
    rights = [dict(security_id=i, origin=ex, planned=plan, amount_micro=v)
              for (i,ex), (plan,v) in sorted(dues.items())]
    state = dict(model=model, date=c.END, nav_micro=nav, cash_micro=cash, stock=stock,
                 marks_cents=marks, rights=rights, unsettled=[])
    boundary = json.loads((c.HERE / "inputs/annual" / (model + ".json")).read_text())
    c.require(pending == 0 and state == boundary, model, "TRANSFER")
    return dict(model=model, opening_micro=initial, final_micro=nav, filled=totals["filled"],
                refused=len(orders)-totals["filled"], **{k+"_micro": v for k,v in totals.items() if k != "filled"})


def accounts():
    c.pins("calendar", "feb")
    return [inspect(m, a) for m, a in c.initial().items()]


if __name__ == "__main__":
    for result in accounts():
        print(result)
