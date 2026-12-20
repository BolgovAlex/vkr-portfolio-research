"""Проверка уже собранного среза по независимым ключам архива R20"""
import argparse
import csv
from collections import Counter
from fractions import Fraction as F
import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0,str(Path(__file__).resolve().parent))
import assemble as a

MARKET = a.HERE / "market"
PREFIX = a.R20 / "prefix"
DATES = ("2019-12-31","2020-01-31")


def check_data():
    manifest = a.rows(MARKET/"manifest.csv")
    a.need({r["file"] for r in manifest} ==
           {d+"/"+n for d in DATES for n in ("marks.csv","closes.csv","events.csv","forecast.json")},
           "market files")
    for item in manifest:
        a.need(a.digest(MARKET/item["file"]) == item["sha256"],item["file"])
    prices, marks, actions = {}, {}, []
    calendar = [r["date"] for r in a.rows(PREFIX/"calendar.csv")]
    available = set()
    for signal,end in zip(DATES,(*DATES[1:],a.ledger.END)):
        directory = MARKET/signal
        state = json.loads((directory/"forecast.json").read_bytes())
        current = set(state["ids"])
        available.update(current)
        days = {d for d in calendar if signal < d <= end}
        sig = a.index(directory/"marks.csv",("signal","security_id"))
        a.need(set(sig)=={(signal,s) for s in available},signal)
        a.need({s for (_,s),r in sig.items() if r["active"]=="1"}==current,signal)
        marks.update(sig)
        daily = a.index(directory/"closes.csv",("date","security_id"))
        a.need(set(daily)=={(d,s) for d in days for s in available},"daily grid")
        prices.update(daily)
        for event in a.rows(directory/"events.csv"):
            a.need((event["date"],event["security_id"]) in daily, "event coverage")
            actions.append(event)
    a.need((len(marks),len(prices),len(actions))==(38,358,5),"sizes")
    for name,field,value,count in (("marks","date","mark_usd",660),
                                   ("archive_fills","execution","fill_price_usd",67),
                                   ("instruments","signal","mark_usd",106)):
        data = a.rows(PREFIX/(name+".csv"))
        a.need(len(data)==count,name)
        for row in data:
            k = row[field],row["security_id"]
            quote = marks[k]["mark_usd"] if field=="signal" else prices[k]["close_usd"]
            a.need(F(row[value])==F(quote),(name,k))
    return calendar,actions


def check_all_events(work):
    calendar,actions = check_data()
    base = work/"source"
    base.mkdir()
    out = a.assemble(base)
    fills = a.rows(base/"sol_2-in"/a.ledger.FILLS)
    rights,overnight = [],[]
    previous = dict(zip(calendar[1:],calendar))
    for book in a.ledger.BOOKS:
        held = Counter()
        for day in calendar:
            for event in actions:
                if event["date"] != day:
                    continue
                sid = event["security_id"]
                rights.append(dict(model=book,**event))
                overnight.append(dict(model=book,date=day,security_id=sid,
                                      previous_close=previous[day],held=held[sid]))
            for fill in fills:
                if (fill["model"],fill["execution"]) == (book,day):
                    held[fill["security_id"]] += int(fill["archived_fill"])
    terra = work/"terra"
    terra.mkdir()
    (terra/"calendar.csv").write_bytes((PREFIX/"calendar.csv").read_bytes())
    a.write_csv(terra/"rights.csv",rights)
    a.write_csv(terra/"overnight.csv",overnight)
    events = a.produce("terra_b",terra,work/"all-events")
    target = work/"ledger"
    target.mkdir()
    for name in (a.ledger.CALENDAR,a.ledger.COST,a.ledger.FILLS,a.ledger.MARKS):
        (target/name).write_bytes((base/"sol_2-in"/name).read_bytes())
    (target/a.ledger.EVENTS).write_bytes(events.read_bytes())
    joined = a.post_ledger(terra,target,work/"result")
    a.need(a.digest(joined)==a.digest(out["sol_2"]), "daily result with explicit zeros")
    observed = a.index(events,a.ledger.EVENT_KEY)
    positive = {k:r for k,r in observed.items() if F(r["amount_usd"])>0}
    original = a.index(out["terra_b"],a.ledger.EVENT_KEY)
    a.need(len(observed)==24 and positive.keys()==original.keys(),"events")
    for key in original:
        a.need(F(positive[key]["amount_usd"])==F(original[key]["amount_usd"]),key)
    return events


if __name__=="__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--out",type=Path)
    opt = cli.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        events = check_all_events(Path(tmp))
        if opt.out:
            with opt.out.open("xb") as file:
                file.write(events.read_bytes())
        else:
            a.need(a.digest(events)==a.digest(a.HERE/"all_events.csv"),"all events")
        print("PASS 106 signal marks, 660 closes, 67 fill prices, 24 events with 11 explicit zeros")
