"""Независимый пересчет заявок и счета P12 по заданным ценам и календарю"""
import csv
import hashlib
import json
import sys
from fractions import Fraction as F
from pathlib import Path


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_branch(protocol, observed, sessions, release):
    prices = {name: F(value) for name, value in protocol["prices_usd"].items()}
    fee = F(protocol["commission_bps"], 10000)
    band = F(protocol["limit_band"])
    settled = F(protocol["initial_usd"])
    pending = F(0)
    fees = F(0)
    held = dict.fromkeys(prices, 0)
    open_orders = []
    fills = []
    decisions = {}
    daily = {}
    b_reserve = prices["B"] * (1+band) * (1+fee)
    for day in sessions:
        if day == release:
            assert pending > 0
            settled += pending
            pending = F(0)
        for key, amount, limit in open_orders:
            price = prices[key]
            assert (amount>0 and price<=limit) or (amount<0 and price>=limit)
            commission = abs(amount)*price*fee
            if amount < 0:
                assert day == protocol["sale_execution"] and held[key] >= -amount
                pending += -amount*price - commission
            else:
                assert settled >= amount*price + commission
                settled -= amount*price + commission
            held[key] += amount
            fees += commission
            fills.append((day,key,amount,price,commission))
        nav = settled + pending + sum(amount*prices[key] for key,amount in held.items())
        daily[day] = nav
        if day == sessions[-1]:
            break
        target = "A" if day == sessions[0] else "B"
        open_orders = [(key,-amount,prices[key]*(1-band)) for key,amount in held.items() if key!=target and amount]
        desired = int(nav // prices[target]) - held[target]
        limit = prices[target]*(1+band)
        quantity = min(desired, int(settled // (limit*(1+fee))))
        if quantity:
            open_orders.append((target,quantity,limit))
        decisions[day] = (target,settled,pending,nav,open_orders.copy())
    assert set(observed["decisions"]) == set(decisions)
    for day, expected in decisions.items():
        saved = observed["decisions"][day]
        orders = [(k,int(q),F(limit)) for k,q,limit in saved["orders"]]
        assert expected == (saved["target"],F(saved["settled_usd"]),F(saved["sale_receivable_usd"]),F(saved["nav_usd"]),orders), day
    actual_fills = [(d,k,int(q),F(price),F(cost)) for d,k,q,price,cost in observed["fills"]]
    assert fills == actual_fills
    assert daily == {day:F(v) for day,v in observed["daily_nav_usd"].items()}
    assert observed["release"] == release
    assert F(observed["ending_settled_cash_usd"]) == settled and F(observed["ending_nav_usd"]) == nav
    assert F(observed["fee_usd"]) == fees and F(observed["proceeds_usd"]) == F("94.9715")
    assert observed["ending_positions"] == {k:v for k,v in held.items() if v}
    assert (settled,nav,fees,held)==(F("9.916"),F("99.916"),F(".084"),{"A":0,"B":1})
    before = decisions[protocol["sale_execution"]]
    at_release = decisions[release]
    assert before[1] == F("4.9715") < b_reserve <= at_release[1] == F("99.943")
    assert (before[2],at_release[2]) == (F("94.9715"),0)
    assert at_release[-1] == [("B",1,F("94.5"))]
    return {
        "checked_decisions":len(decisions), "checked_daily_nav":len(daily), "checked_fills":len(fills),
        "b_order_signal":release, "b_fill_close":fills[-1][0], "first_b_reserve_usd":str(b_reserve),
        "settled_before_release_usd":str(before[1]), "unsettled_sale_usd":str(before[2]),
        "settled_at_release_usd":str(at_release[1]), "final_settled_usd":str(settled),
        "total_fee_usd":str(fees), "final_nav_usd":str(nav), "final_holdings":observed["ending_positions"],
    }


def verify(stage):
    setup = json.loads((stage/"protocol.json").read_bytes())
    result = json.loads((stage/"result.json").read_bytes())
    assert digest(stage/"protocol.json") == result["protocol_sha256"] == "140e4cabd34db9516a903e926ed8edc099436e36b402a931bf414a2b822b325a"
    assert digest(stage/"result.json") == "dc9b6b3eb31540e5c3ad0eb9bc059e84a01c8c78ab1799a34c85836f343b3e40"
    calendar = stage.parents[3]/"research/stages/s04/next/trade_dates.csv"
    assert digest(calendar) == setup["calendar_sha256"]
    with calendar.open() as f:
        rows = [r for r in csv.DictReader(f) if setup["start"]<=r["trade_date"]<=setup["end"]]
    sessions = [r["trade_date"] for r in rows]
    assert len(sessions)==len(set(sessions))==7 and sessions==sorted(sessions)
    sale, = [r for r in rows if r["trade_date"]==setup["sale_execution"]]
    assert sale == result["calendar"] and sale["candidate_settlement_date"] == "2021-02-03"
    releases = {"frozen_calendar":sale["candidate_first_open_with_proceeds"],"diagnostic_earlier_release":setup["diagnostic_earlier_release"]}
    cases = {k:verify_branch(setup,result[k],sessions,d) for k,d in releases.items()}
    assert cases["frozen_calendar"]["b_fill_close"]=="2021-02-05" and cases["diagnostic_earlier_release"]["b_fill_close"]=="2021-02-04"
    return {"result_sha256":digest(stage/"result.json"),"calendar_sha256":digest(calendar),"cases":cases}


if __name__=="__main__":
    print(json.dumps(verify(Path(sys.argv[1]).resolve()),indent=2))
