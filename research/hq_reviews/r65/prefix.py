"""Выгрузка завершенных дней из записей расчета без новых решений и исполнения"""
from collections import Counter
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
OLD = HERE.parent/"r62"
sys.path.insert(0,str(OLD))
import evidence
from quarter_inputs import output,check,read,integer

START,CONTROL = "2019-12-31","2020-04-30"
PACK = HERE.parent/"r64/year2/record"
ENTRY = "8f32b330799094813e772fd536cb371c6a11c4c8"


def state(model,day,cash,rights,pending,equity,nav,price=0,earned=0,fee=0,buy=0,sell=0):
    check(nav==cash+rights+pending+equity,model+"/"+day+"/NAV")
    return dict(model=model,date=day,cash=cash,rights=rights,pending=pending,equity=equity,
                nav=nav,price=price,earned=earned,fee=fee,buy=buy,sell=sell)


def write_tables(folder,out,end_date):
    journal = folder/"journal.jsonl"
    daily = [state(m,START,100_000_000_000,0,0,0,100_000_000_000) for m in "HBM"]
    orders,positions,events = [],[],[]
    last = {r["model"]:r for r in daily}
    signals = Counter()
    for line in journal.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        check(row["path"]=="nominal","PATH")
        m,d = row["model"],row["date"]
        if d>end_date:
            continue
        if row["kind"]=="decision" and d<end_date:
            signals[m,d] += 1
        if row["kind"]!="session":
            continue
        key = m+"/"+d
        req,answer = row["request"],row["response"]
        check(last[m]["date"]<d<=end_date and req["account"]["date"]==last[m]["date"] and
              req["account"]["nav_micro"]==last[m]["nav"] and signals[m,req["signal"]]==1,key)
        advance,income = answer["advance"],answer["income"]
        end = advance["account"]
        check(end["date"]==d and end["model"]==m,key+"/END")
        before = req["account"]["stock"]
        q = dict(before)
        lookup = {o["security_id"]:o for o in req["orders"]}
        check(len(lookup)==len(req["orders"]),key+"/DUPLICATE")
        buy,sell,fee = 0,0,0
        for f in answer["market"]["fills"]:
            sid,n,cost = f["security_id"],f["filled"],f["fee_micro"]
            quote = f["price_cents"]
            sub = lookup.pop(sid)
            lot,limit = sub["change"],sub["limit_cents"]
            check(f["change"]==lot and n==(lot if (quote-limit)*lot<=0 else 0)
                  and cost==3*abs(n)*quote,key+"/ORDER/"+sid)
            orders.append(dict(model=m,signal=req["signal"],date=d,security_id=sid,order=lot,
                          limit_cents=limit,close_cents=quote,fill=n,fee_micro=cost))
            q[sid] = q.get(sid,0)+n
            buy += max(0,n)*quote*10_000
            sell += max(0,-n)*quote*10_000
            fee += cost
        check(not lookup and {i:n for i,n in q.items() if n}==end["stock"],key+"/POSITION")
        equity = 0
        for sid,n in end["stock"].items():
            price = end["marks_cents"][sid]
            check(price>0 and n>0 and price==answer["market"]["prices_cents"][sid],key+"/PRICE")
            positions.append(dict(model=m,date=d,security_id=sid,shares=n,cents=price))
            equity += n*price*10_000
        rights = sum(v["amount_micro"] for v in end["rights"])
        pending = sum(v["amount_micro"] for v in end["unsettled"])
        for part,action in (("earned","EARN"),("paid","PAY_AFTER_TRADE")):
            for e in income[part]:
                events.append(dict(model=m,date=d,security_id=e["security_id"],origin=e["origin"],
                                   action=action,amount_micro=e["amount_micro"]))
        for diag in income["diagnostics"]:
            day,sid = diag["key"].split("/")
            check(day==d and diag["quantity_before"]==before.get(sid,0)==0 and
                  diag["reason"]=="UNSUPPORTED_EVENT_TERMS",key+"/TERMS")
            events.append(dict(model=m,date=d,security_id=sid,origin=d,
                               action="NO_HOLDING_UNKNOWN_TERMS",amount_micro="UNKNOWN"))
        price_change = advance["price_micro"]
        earned = income["earned_micro"]
        check(fee==advance["cost_micro"] and buy+sell==advance["turnover_micro"] and
              last[m]["rights"]+earned-income["paid_micro"]==rights and
              price_change+earned-fee==end["nav_micro"]-last[m]["nav"],key+"/FLOW")
        last[m] = state(m,d,end["cash_micro"],rights,pending,equity,end["nav_micro"],
                        price_change,earned,fee,buy,sell)
        daily.append(last[m])
    days = read(HERE.parent/"r25/inputs/sessions.csv")
    dates = [START]+[r["date"] for r in days if r["date"]<=end_date]
    check(dates[-1]==end_date and len(daily)==3*len(dates),"COUNT")
    check(signals==Counter((m,d) for m in "HBM" for d in {r["signal"] for r in days if r["date"]<=end_date}),
          "SIGNALS")
    for m in "HBM":
        check([r["date"] for r in daily if r["model"]==m]==dates,"ORDER")
        for a,b in zip([r for r in daily if r["model"]==m],[r for r in read(folder/m/"daily.csv") if r["date"]<=end_date],strict=True):
            check(a["date"]==b["date"] and b["book"]==m and all(a[x]==integer(b["archive_"+y+"_usd"],10**6)
                  for x,y in (("cash","settled"),("rights","rights"),("pending","unsettled"),
                              ("equity","equity"),("nav","nav"))),m+"/"+a["date"])
        check(last[m]["date"]==end_date,m+"/CUTOFF")
    for name,rows,keys in (("daily",daily,"model date"),("orders",orders,"model date security_id"),
               ("positions",positions,"model date security_id"),("events",events,"model date origin security_id action")):
        output(out,name,rows,keys)
        table = read(out/(name+".csv"))
        check([r for r in table if r["date"]<=CONTROL]==read(HERE.parent/"r63"/"fixed"/(name+".csv")),name+"/PREFIX")
    print("MATCH",len(dates)-1,"transitions",len(daily),len(positions),len(orders),len(events),"prefix 4/4")


def build(out):
    with TemporaryDirectory() as tmp:
        root = Path(tmp)/"restored"
        evidence.restore(PACK,root)
        status = json.loads((root/"attempt.json").read_bytes())
        end = status["last_common"]["nominal"]
        check(status["start"]==ENTRY and CONTROL<=end<="2020-12-30","ATTEMPT")
        if status["status"]=="OK":
            check(status["last_common"]==dict(nominal=end,zero=end) and status["commands"]==72
                  and end=="2020-12-30","FULL")
        else:
            check(status["status"] in ("STOP","UNKNOWN"),"STATUS")
        out.mkdir()
        write_tables(root/"nominal",out,end)


if __name__=="__main__":
    build(Path(sys.argv[1]))
