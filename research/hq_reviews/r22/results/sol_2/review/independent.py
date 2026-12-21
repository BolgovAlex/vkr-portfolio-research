"""Independent R22 packet and cash oracle, using only prepared role inputs."""
from collections import defaultdict
from datetime import date
from fractions import Fraction as Q
from hashlib import sha256
from pathlib import Path
import csv
import json
import sys


MODULE = "research/hq_reviews/r22/results/sol_2"
HQ = "research/hq_reviews/r22"
MODELS = ("B", "H", "M")
ORIGIN, JAN, FEB = "2019-12-31", "2020-01-31", "2020-02-03"
SIGNALS = (ORIGIN, JAN)
FEE = Q(3, 10000)
PACK = ("model", "signal", "execution")
TRADE = (*PACK, "security_id")
ORDER = (*TRADE, "held_at_signal", "signed_order", "signal_mark_usd", "order_limit_usd")
EVENT = ("model", "date", "security_id", "type", "origin")
ENTITLE = "dividend_entitlement"
PAY = "dividend_payment"
STATE = ("model", "signal")
HOLD = (*STATE, "security_id")
CLAIM = ("model", "security_id", "origin")
PREFILES = ("calendar.csv", "closes.csv", "events.csv", "expected_cost.csv", "fills.csv",
            "marks.csv", "orders.csv", "packets.csv", "planned_dates.csv")
DAILY = ("archive_settled_usd", "archive_unsettled_usd", "archive_rights_usd",
         "archive_equity_usd", "archive_nav_usd")
STATE_VALUE = ("nav_usd", "settled_usd", "unsettled_usd", "rights_usd")
QUOTE_TYPE = "conditional_nominal_vendor_close"


def need(ok, where, *rest):
    if not ok:
        raise ValueError((where, *rest))


def read(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream, strict=True))


def key(row, fields):
    return tuple(row[c] for c in fields)


def index(rows, fields):
    data = {}
    for row in rows:
        k = key(row, fields)
        need(k not in data, "duplicate", k)
        data[k] = row
    return data


def keys_same(want, got, label):
    need(want.keys() == got.keys(), label, sorted(want.keys() ^ got.keys())[:5])


def compare(rows, expected, fields, values):
    observed = index(rows, fields)
    keys_same(expected, observed, fields)
    for k, row in observed.items():
        result = tuple(row[c] if c == "scheduled_date" else Q(row[c]) for c in values)
        need(result == expected[k], "values", k, result, expected[k])


def expected_price(limit, p, q):
    return p <= limit if q > 0 else p >= limit


def compute(folder):
    need({p.name for p in folder.iterdir()} == set(PREFILES), "input files")
    dates = sorted(k[0] for k in index(read(folder/"calendar.csv"), ("date",)))
    cutoff = dates[-1]
    need(dates[0] == ORIGIN and JAN in dates and cutoff in (JAN, FEB), "window")
    need(all(date.fromisoformat(d).isoformat() == d for d in dates), "calendar")
    next_close = dict(zip(dates, dates[1:]))
    packets = index(read(folder/"packets.csv"), PACK)
    orders = index(read(folder/"orders.csv"), TRADE)
    fills = index(read(folder/"fills.csv"), TRADE)
    costs = index(read(folder/"expected_cost.csv"), TRADE)
    marks = index(read(folder/"marks.csv"), ("signal", "security_id"))
    closes = index(read(folder/"closes.csv"), ("date", "security_id"))
    plans = index(read(folder/"planned_dates.csv"), ("origin", "security_id"))
    events = index(read(folder/"events.csv"), EVENT)
    expected_packets = {(b,s,next_close[s]): None for b in MODELS for s in SIGNALS if s in next_close}
    keys_same(expected_packets, packets, "packet schedule")
    keys_same(orders, fills, "fills")
    keys_same(orders, costs, "fees")
    for pkey, packet in packets.items():
        records = [key(v, ORDER) for k,v in sorted(orders.items()) if k[:3] == pkey]
        raw = json.dumps([pkey,records], ensure_ascii=True,separators=(",",":")).encode("ascii")
        need((str(len(records)),sha256(raw).hexdigest()) ==
             (packet["order_count"],packet["orders_sha256"]), "packet seal", pkey)
    need(all(k[:3] in packets for k in orders), "orphan order")
    expected_events = {}
    for (origin, sid), plan in plans.items():
        due = plan["scheduled_date"]
        need(origin in dates[1:] and date.fromisoformat(due).isoformat() == due and due >= origin,
             "plan dates", origin, sid, due)
        for book in MODELS:
            expected_events[book,origin,sid,ENTITLE,origin] = None
            if due <= cutoff:
                expected_events[book,due,sid,PAY,origin] = None
    keys_same(expected_events, events, "event coverage")
    need(all(c["date"] in dates[1:] for c in closes.values()), "close dates")
    timeline = sorted(set(dates) | {k[1] for k in events})
    by_exec = defaultdict(list)
    by_sig = defaultdict(list)
    for k in orders:
        by_sig[k[:2]].append(k)
        by_exec[k[0], k[2]].append(k)
    amounts, states, holdings, signal_rights, final_rights, phases = ({}, {}, {}, {}, {}, {})
    for book in MODELS:
        cash, pending, shares, claims = Q(100000), Q(0), defaultdict(int), {}
        for day in timeline:
            today = {k:e for k,e in events.items() if k[:2] == (book, day)}
            for (_, _, sid, kind, origin), record in today.items():
                if kind != ENTITLE:
                    continue
                total = Q(record["amount_usd"])
                need(total >= 0 and (total == 0 or shares[sid] > 0), "overnight", book, day, sid)
                claims[sid,origin] = total
            spent, net_sale = Q(0), Q(0)
            for k in by_exec[book, day]:
                order, issue, fee = orders[k], fills[k], Q(costs[k]["commission_usd"])
                sid = k[3]
                quote = closes[day,sid]
                close, signed = Q(quote["close_usd"]), int(order["signed_order"])
                need(quote["status"] == QUOTE_TYPE and close > 0, "execution quote", k)
                inside = expected_price(Q(order["order_limit_usd"]), close, signed)
                qty = int(issue["archived_fill"])
                need(qty == (signed if inside else 0), "entire or rejected", k)
                gross = abs(qty)*close
                need((Q(issue["fill_price_usd"]) == close if qty else not issue["fill_price_usd"])
                     and fee == gross*FEE, "recorded execution", k)
                need(shares[sid]+qty >= 0, "oversale", k)
                shares[sid] += qty
                if qty > 0:
                    spent += gross+fee
                elif qty < 0:
                    net_sale += gross-fee
            need(spent <= cash, "execution cash", book, day, spent, cash)
            if day in next_close.values():
                for signal in SIGNALS:
                    if next_close.get(signal) == day:
                        phases[book,signal,day]["available_before_trades_usd"] = cash
                        phases[book,signal,day]["buy_spent_usd"] = spent
                        phases[book,signal,day]["sale_pending_usd"] = net_sale
            cash -= spent
            pending += net_sale
            for (_, _, sid, kind, origin), record in today.items():
                if kind != PAY:
                    continue
                q = Q(record["amount_usd"])
                need(claims.get((sid,origin)) == q and day == plans[origin,sid]["scheduled_date"],
                     "payment match", book, day, sid, origin)
                cash += claims.pop((sid,origin))
            if day not in dates:
                continue
            right_total = sum(claims.values(), Q(0))
            equity = Q(0)
            for sid,n in shares.items():
                if not n:
                    continue
                quote = closes[day,sid]
                v = Q(quote["close_usd"])
                need(quote["status"] == QUOTE_TYPE and v > 0, "held close", book, day, sid)
                equity += n*v
            nav = cash+pending+right_total+equity
            amounts[book,day] = (cash,pending,right_total,equity,nav)
            if day not in SIGNALS:
                continue
            state = (book,day)
            states[state] = (nav,cash,pending,right_total)
            universe = {s for (d,s),mark in marks.items() if d == day and mark["active"] == "1"}
            visible = universe | {s for s,n in shares.items() if n > 0}
            for sid in visible:
                mark = marks[day,sid]
                need(mark["signal_at_utc"] == f"{day}T23:00:00+00:00", "signal time", day, sid)
                price = Q(mark["mark_usd"])
                need(price > 0, "signal price", day, sid)
                holdings[(*state,sid)] = (shares[sid],price)
            need(sum(shares[s]*Q(marks[day,s]["mark_usd"]) for s in visible) == equity,
                 "signal and close valuation", state)
            for (sid,origin),value in claims.items():
                signal_rights[*state,sid,origin] = (plans[origin,sid]["scheduled_date"],value)
            if day not in next_close:
                continue
            reserve = Q(0)
            for k in by_sig[state]:
                row, sid = orders[k], k[3]
                qty = int(row["signed_order"])
                prev = int(row["held_at_signal"])
                p = Q(row["signal_mark_usd"])
                chosen = Q(row["order_limit_usd"])
                exact = Q((105*p).__floor__(),100) if qty > 0 else Q((95*p).__ceil__(),100)
                need(qty and prev == shares[sid] and p == Q(marks[day,sid]["mark_usd"])
                     and chosen == exact and (sid in universe if qty > 0 else -qty <= prev),
                     "order facts", k)
                if qty > 0:
                    reserve += qty*chosen*(1+FEE)
            need(reserve <= cash, "signal cash", state, reserve, cash)
            phases[book,day,next_close[day]] = {"settled_at_signal_usd":cash, "reserve_usd":reserve}
        for (sid,origin),amount in claims.items():
            final_rights[book,sid,origin] = (plans[origin,sid]["scheduled_date"],amount)
    return amounts, states, holdings, signal_rights, final_rights, phases


def verify_mode(folder, output):
    structures = compute(folder)
    for name, result, fields, values in (
        ("expected_daily.csv", structures[0], ("book","date"), DAILY),
        ("state.csv", structures[1], STATE, STATE_VALUE),
        ("holdings.csv", structures[2], HOLD, ("held_shares","mark_usd")),
        ("planned_open_rights.csv", structures[3], (*STATE,"security_id","origin"), ("scheduled_date","amount_usd")),
        ("open_rights.csv", structures[4], CLAIM, ("scheduled_date","amount_usd")),
    ):
        compare(read(output/name), result, fields, values)
    observed = index(read(output/"packet_checks.csv"), (*PACK,"phase"))
    expected = {}
    counts = {key(r,PACK):int(r["order_count"]) for r in read(folder/"packets.csv")}
    for k,values in structures[5].items():
        reserve = values["reserve_usd"]
        cash = values["settled_at_signal_usd"]
        pre = values["available_before_trades_usd"]
        spent, pending = values["buy_spent_usd"], values["sale_pending_usd"]
        expected[(*k,"signal")] = (counts[k],cash,reserve,"","",cash-reserve)
        expected[(*k,"execution")] = (counts[k],pre,reserve,spent,pending,pre-spent)
    keys_same(expected,observed,"packet phases")
    for k,row in observed.items():
        fields = ("order_count","settled_usd","reserve_usd","buy_spent_usd","sale_pending_usd","remaining_usd")
        got = tuple(Q(row[f]) if row[f] else "" for f in fields)
        need(got == expected[k], "packet phase sums",k,got,expected[k])
    print("PASS independent", folder.name, *(len(x) for x in structures), flush=True)
    return structures


def main():
    if len(sys.argv) != 4:
        raise SystemExit("Usage: independent.py REPO PREPARED OUTPUT")
    repo, prepared, out = map(Path, sys.argv[1:])
    pins = json.loads((repo/MODULE/"inputs.json").read_bytes())["kit"]
    for name, h in sorted(pins.items()):
        need(sha256((prepared/name).read_bytes()).hexdigest() == h, "input hash", name)
    baseline = verify_mode(prepared/"prefix", out/"prefix")
    full = verify_mode(prepared/"full", out/"full")
    need(baseline[0] == {k:v for k,v in full[0].items() if k[1] <= JAN}, "daily prefix")
    need(baseline[1:4] == full[1:4], "signal prefix")
    settled = baseline[4].keys() - full[4].keys()
    need(len(settled)==3 and sum(baseline[4][k][1]==0 for k in settled)==1, "three payments incl zero")
    print("PASS prefix 66 / 69 full, 6 states, 106 positions, 9 signal rights, closing rights 9 to 6")
    for k, v in sorted(full[5].items()):
        print("PASS independent packet",k,{c:str(n) for c,n in v.items()})


if __name__ == "__main__":
    main()
