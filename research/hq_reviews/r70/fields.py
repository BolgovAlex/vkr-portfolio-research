"""Сверка дат и интерпретации полей уже сохраненных книг. Не создает заявок"""
import csv
from fractions import Fraction as Q
import hashlib
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
DATA = HERE/"archive"
CURRENT = HERE.parent/"r68/shared/accounts.csv"


def need(ok,key):
    if not ok:
        raise ValueError(key)


def read(path):
    with path.open(encoding="utf-8",newline="") as src:
        return list(csv.DictReader(src))


def keyed(rows,fields):
    out = {tuple(r[k] for k in fields):r for r in rows}
    need(len(out)==len(rows),fields)
    return out


def check():
    manifest = json.loads((DATA/"manifest.json").read_text(encoding="utf-8"))
    tables = {}
    for name,pin in manifest["files"].items():
        file = DATA/name
        need(hashlib.sha256(file.read_bytes()).hexdigest()==pin["sha256"],name)
        tables[file.stem] = read(file)
        need(len(tables[file.stem])==pin["rows"],name)
    current = read(CURRENT)
    books = keyed(tables["books"],("year","model"))
    signatures = dict(H=("kelly","history"),B=("kelly","boosted_market"),M=("markowitz","history"))
    need(set(books)=={(str(y),m) for y in range(2019,2022) for m in signatures},"coverage")
    out = []
    dates = {}
    for (year,model),ref in books.items():
        key = year,model
        need((ref["method"],ref["forecast"])==signatures[model] and ref["order_policy"]=="standard",key)
        need(ref["status"]==("ABSENT" if year=="2020" else "complete"),key)
        def select(name):
            return [r for r in tables[name] if (r["year"],r["model"])==key]
        daily = select("daily")
        days = [z["date"] for z in daily]
        signals = [z["signal"] for z in select("signals")]
        need(days==sorted(set(days)) and len(days)==int(ref["summary_sessions"]) and
             days[0]==str(int(year)-1)+"-12-31" and days[-1]==year+"-12-31",key)
        need(Q(daily[0]["nav_usd"])==100000 and Q(daily[-1]["nav_usd"])==
             Q(ref["summary_terminal_nav_usd"])==Q(ref["accounting_terminal_nav_usd"]),key)
        dates.setdefault(year,(days,signals))
        need(dates[year]==(days,signals) and len(signals)==len(set(signals))==12 and
             signals==[z["date"] for z in select("packets")],key)
        for t in signals:
            need(t in days[:-1],t)
        executions = {days[days.index(t)+1]:t for t in signals}
        orders = keyed(select("orders"),("date","security_id"))
        fills = keyed(select("fills"),("date","security_id"))
        need(len(orders)==int(ref["summary_submitted_lines"]) and
             len(fills)==int(ref["summary_filled_lines"]),key)
        for packet in select("packets"):
            need(sum(t==packet["date"] for t,_ in orders)==int(packet["lines"]),key)
        amount = fees = Q(0)
        for (t,sid),row in fills.items():
            item = orders[executions[t],sid]
            qty,px,fee = [Q(row[field]) for field in ("field_3","field_4","field_5")]
            need(qty and qty.denominator==1 and px>0 and qty==Q(item["field_2"]) and
                 qty*(px-Q(item["field_3"]))<=0 and fee*10000==3*abs(qty)*px,(key,t,sid))
            amount += abs(qty)*px
            fees += fee
        need(amount==Q(ref["accounting_traded_notional_usd"]) and fees==
             Q(ref["accounting_fees_usd"])==Q(ref["summary_commissions_usd"]),key)
        if year=="2020":
            need(days[:-1]==[r["date"] for r in current if r["model"]==model],key)
        out.append(dict(year=year,model=model,source_status=ref["status"],
                        first=days[0],last=days[-1],dates=len(days),signals=len(signals),
                        orders=len(orders),fills=len(fills),unmatched=len(orders)-len(fills),
                        paired_fields="MATCH",admission_new_version="NOT_GRANTED"))
    return out


if __name__=="__main__":
    rows = check()
    with Path(sys.argv[1]).open("x",encoding="utf-8",newline="") as stream:
        writer=csv.DictWriter(stream,fieldnames=list(rows[0]),lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    print("MATCH 9 archive books, dates, amounts and fees")
