"""Опубликованные строки первого квартала в единой схеме для пяти работ"""
from collections import defaultdict
import csv
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
HQ = HERE.parent
ROOT = HQ.parents[1]
R25 = HQ/"r25"
FEB = HQ/"r57/inputs"
MAR = HQ/"r58/record"
STUDY = HQ/"r60/study"
HASH = "ec22ba6bceea9f9174d11afbb9eb6addb9dae6d2272aaf5738a65ca1e0994862"


def check(ok, key):
    if not ok:
        raise ValueError(key)


def read(path):
    with path.open(newline="",encoding="utf-8") as f:
        return list(csv.DictReader(f))


def output(out, name, rows, key):
    keys = [tuple(row[k] for k in key.split()) for row in rows]
    check(len(set(keys))==len(rows)>0,name)
    with (out/(name+".csv")).open("x",newline="",encoding="utf-8") as f:
        writer = csv.DictWriter(f,fieldnames=rows[0],lineterminator="\n")
        writer.writeheader()
        writer.writerows(r for k,r in sorted(zip(keys,rows,strict=True)))


def integer(text, unit):
    value = Fraction(text)*unit
    check(value.denominator==1, "UNITS")
    return int(value)


def pins():
    m = HQ/"r58/inputs/manifest.csv"
    check(sha256(m.read_bytes()).hexdigest()==HASH,"MANIFEST")
    expected = {r["path"]:r["sha256"] for r in read(m)}
    for index in ("r59/kit.sha256","r60/kit.sha256"):
        for line in (HQ/index).read_text().splitlines():
            checksum,name = line.split("  ",1)
            expected[name] = checksum
    return expected


def build(out):
    expected = pins()
    used = {}
    def load(file):
        name = file.relative_to(ROOT).as_posix()
        used[name] = sha256(file.read_bytes()).hexdigest()
        check(used[name]==expected[name],name)
        return read(file)
    out.mkdir()
    flow = {(r["model"],r["date"]):r for r in load(STUDY/"daily.csv")}
    balances = [r for r in load(FEB/"daily.csv") if r["fee_bp"]=="3"] + load(MAR/"daily.csv")
    positions,orders,events,daily = [],[],[],[]
    equity,rights,fees,traded = (defaultdict(int) for _ in range(4))
    for file in (FEB/"positions.csv",MAR/"positions.csv"):
        for r in load(file):
            m,d,s = r["model"],r["date"],r["security_id"]
            q,price = int(r["shares"]),int(r["cents"])
            check(q>0 and price>0,"HOLDINGS")
            positions.append(dict(model=m,date=d,security_id=s,shares=q,cents=price))
            equity[m,d] += q*price*10000
    # В январе и феврале сохранены только два среза каждого окна
    closes = {(r["date"],r["security_id"]):r for r in load(R25/"results/terra_a/closes.csv")
              if r["date"]<="2020-02-28"}
    for m in "HBM":
        for start,end in (("2020-01-02","2020-01-31"),("2020-02-03","2020-02-28")):
            def lots(d):
                return {r["security_id"]:r["shares"] for r in positions if r["model"]==m and r["date"]==d}
            fixed = lots(start)
            check(fixed==lots(end) and fixed,"ENDPOINTS")
            for book,d in flow:
                if book!=m or not start<d<end:
                    continue
                check(int(flow[m,d]["buy"])==int(flow[m,d]["sell"])==0,"NOT_FIXED")
                for sid,q in fixed.items():
                    r = closes[d,sid]
                    check(r["admissible"]=="OK" and r["basis_failure"]=="false","CLOSE")
                    price = integer(r["admissible_close_usd"],100)
                    positions.append(dict(model=m,date=d,security_id=sid,shares=q,cents=price))
                    equity[m,d] += q*price*10000
    def order(m,signal,d,s,sent,limit,price,filled,fee):
        check(sent and filled in (0,sent) and price>0 and limit>0 and
              bool(filled)==((price-limit)*sent<=0) and fee==3*abs(filled)*price,"ORDER")
        orders.append(dict(model=m,signal=signal,date=d,security_id=s,order=sent,
                           limit_cents=limit,close_cents=price,fill=filled,fee_micro=fee))
        fees[m,d] += fee
        traded[m,d] += abs(filled)*price*10000
    for m in "HBM":
        folder = R25/"pilot/nominal"/m
        for f,o in zip(load(folder/"fills.csv"),load(folder/"submitted.csv"),strict=True):
            check(f["model"]==m and all(f[k]==o[k] for k in
                ("model","signal","execution","security_id")),"PILOT_ORDER")
            order(m,f["signal"],f["execution"],f["security_id"],int(o["signed_order"]),
                  integer(o["order_limit_usd"],100),integer(f["fill_price_usd"],100),
                  int(f["archived_fill"]),integer(f["commission_usd"],1_000_000))
    for r in load(MAR/"fills.csv"):
        order(r["model"],"2020-02-28",r["date"],r["security_id"],int(r["order"]),int(r["limit_cents"]),
              int(r["close_cents"]),int(r["fill"]),int(r["fee_micro"]))
    def event(m,d,s,origin,action,amount):
        events.append(dict(model=m,date=d,security_id=s,origin=origin,action=action,amount_micro=amount))
        if action=="EARN":
            rights[m,d] += int(amount)
    for r in load(FEB/"rights.csv"):
        event(r["model"],r["ex"],r["security_id"],r["ex"],"EARN",r["grant_micro"])
        if r["paid_conditional_date"]:
            event(r["model"],r["paid_conditional_date"],r["security_id"],r["ex"],
                  "PAY_AFTER_TRADE",r["paid_by_end_micro"])
    for r in load(MAR/"events.csv"):
        event(r["model"],r["date"],r["security_id"],r["origin"],r["action"],r["amount_micro"])
    check(len(balances)==len(flow)==189,"DATES")
    check(all((r["model"],r["date"]) in flow for r in positions+orders+events),"DATE_OUTSIDE")
    for r in balances:
        key = r["model"],r["date"]
        row = flow[key]
        check(int(row["equity"])==int(r["equity_micro"])==equity[key] and int(row["fee"])==fees[key]
              and int(row["nav"])==int(r["nav_micro"]) and int(row["earned"])==rights[key]
              and int(row["buy"])+int(row["sell"])==traded[key],key)
        daily.append(dict(model=key[0],date=key[1],cash=r["cash_micro"],rights=r["rights_micro"],
                          pending=r.get("pending_micro",r.get("unsettled_micro")),**{
                          k:row[k] for k in ("equity","nav","price","earned","fee","buy","sell")}))
    for model in "HBM":
        stock,open_micro = {},0
        for r in sorted((q for q in daily if q["model"]==model),key=lambda q:q["date"]):
            def today(x):
                return x["model"]==model and x["date"]==r["date"]
            for e in filter(today,events):
                if e["action"]=="NO_HOLDING_UNKNOWN_TERMS":
                    check(not stock.get(e["security_id"]),"UNKNOWN_TERMS")
                    continue
                sign = {"EARN":1,"PAY_AFTER_TRADE":-1}[e["action"]]
                open_micro += sign*int(e["amount_micro"])
            for t in filter(today,orders):
                sid = t["security_id"]
                stock[sid] = stock.get(sid,0)+t["fill"]
                if not stock[sid]:
                    del stock[sid]
            check(stock=={t["security_id"]:t["shares"] for t in filter(today,positions)},"SHARES")
            check(open_micro==int(r["rights"]) and
                  sum(int(r[k]) for k in ("cash","rights","pending","equity"))==int(r["nav"]),"BALANCE")
    output(out,"daily",daily,"model date")
    output(out,"positions",positions,"model date security_id")
    output(out,"orders",orders,"model date security_id")
    output(out,"events",events,"model date origin security_id action")
    output(out,"sources",[dict(path=k,sha256=v) for k,v in used.items()],"path")
    print("MATCH saved rows",len(daily),len(positions),len(orders),len(events),"inputs",len(used))


if __name__=="__main__":
    build(Path(sys.argv[1]))
