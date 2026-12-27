"""Аудит закрытого журнала. Только сохраненные входы, никаких решений и исполнений"""
from fractions import Fraction as F
import csv
import gzip
from hashlib import sha256
import importlib.util
import io
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
HQ = HERE.parents[1]
LOG = HERE/"record"
CAP = 100000000000
START = "3ff379770c8163c458fbc1842bb0943b2002f2c6"
MASSES = (1,4,4)


def need(ok,key):
    if not ok:
        raise ValueError(key)


def read(p):
    return json.loads(p.read_bytes())


def hash_file(path):
    return sha256(path.read_bytes()).hexdigest()


def content(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,allow_nan=False,separators=(",",":"))


def table(rows):
    buffer = io.StringIO(newline="")
    out = csv.DictWriter(buffer,fieldnames=list(rows[0]),lineterminator="\n")
    out.writeheader()
    out.writerows(rows)
    return buffer.getvalue().encode()


def rows(file):
    with file.open(newline="",encoding="utf-8") as f:
        return list(csv.DictReader(f))


def get(name):
    return json.loads(gzip.decompress((LOG/(name+".json.gz")).read_bytes()))


def total(a,field):
    return sum(r["amount_micro"] for r in a[field])


def quantity(a):
    return sum(n*a["marks_cents"][s]*10000 for s,n in a["stock"].items())


def snapshots(book):
    found = {row["signal"]:row["decision_row"] for row in book["signals"]}
    result=[]
    for entry in book["observations"][:22]:
        if entry["signal"] in found:
            result.append(found.pop(entry["signal"]))
        result.append(entry["record"])
    need(len(result)==24,"prefix length")
    return result


def conditional(archive):
    return {r["security_id"]:r for r in archive["prices"]["records"]
            if r.get("phase") in ("execution","signal")}


def audit_book(mode,stage,model,book,cal,schedule,seen,details):
    pre = stage=="prefix"
    obs = book["observations"]
    signals = {entry["signal"]:entry for entry in book["signals"]}
    need(len(signals)==len(book["signals"]),"duplicate decision")
    last = book["initial"]
    need(last==dict(date="2019-12-31",model=model,stock={},marks_cents={},rights=[],
                    unsettled=[],cash_micro=CAP,nav_micro=CAP),"initial")
    prices=rights=fees=paid=gross=refused=count=turns=0
    peak=CAP
    drawdown=F(0)
    active = None
    blocked=[]
    for step,record in enumerate(obs,1):
        need(not blocked,"continued after exit")
        signal,date = record["signal"],record["date"]
        need(cal[step-1]==(signal,date),"session")
        report = record["record"]
        need((report["kind"],report["signal"],report["date"])==("session",signal,date),"observation")
        payload = report["payload"]
        orders = payload["orders"]
        if signal!=active:
            entry = signals[signal]
            initial = entry["decision_row"]
            need((initial["kind"],initial["signal"],initial["date"])==("decision",signal,signal),"decision")
            before,answer = entry["before"],initial["payload"]
            packet = answer["packet"]
            ticket = before["ticket"]
            slot = int(before["slot"])
            base = schedule[slot-1]
            need(slot not in seen and base==before["source"] and
                 (base["regime"],base["stage"],base["model"],base["signal"])==(str(mode),stage,model,signal),"slot")
            need(before["started"]==START and entry["exit"]["code"]==0 and ticket["date"]==signal
                 and ticket["model"]==model and ticket["path"]=="nominal" and 0<entry["exit"]["seconds_limit"]<=120,
                 "identity")
            need(initial["payload"]["account"]==last and last["date"]==signal,"link")
            need(answer["verification"]["searches"]==4 and answer["verification"]["status"]=="OK"
                 and packet["status"]=="OK" and packet["orders"]==orders
                 and packet["targets"]==answer["verification"]["targets"],"approval")
            marks = conditional(entry)
            need(all(marks[k]["cents"]==v for k,v in last["marks_cents"].items()),"carried prices")
            active=signal
            turns+=1
            seen.add(slot)
        else:
            need(orders==[],"orders out of window")
        market,inc,advance = (payload[k] for k in ("market","income","advance"))
        need(market["status"]==inc["status"]==advance["status"]=="OK","phase")
        fills={f["security_id"]:f for f in market["fills"]}
        need(len(orders)==len(fills)==len(market["fills"]),"fills")
        moved = sum(q*(market["prices_cents"][k]-last["marks_cents"][k])*10000
                    for k,q in last["stock"].items())
        daily_gross=daily_cost=0
        stock = dict(last["stock"])
        for order in orders:
            sid = order["security_id"]
            fill = fills[sid]
            n = order["change"]
            prior = marks[sid]["cents"]
            lim = prior*105//100 if n>0 else (prior*95+99)//100
            price = fill["price_cents"]
            entered = (price<=lim if n>0 else price>=lim)
            amount = fill["filled"]
            need(n!=0 and order["limit_cents"]==lim and fill["change"]==n and amount==(n if entered else 0)
                 and order["required_exit"]==fill["required_exit"] and fill["fee_micro"]==3*abs(amount)*price
                 and price==market["prices_cents"][sid] and price==conditional(record)[sid]["cents"],"fill")
            old = stock.get(sid,0)
            need(old==order["held"] and old+amount>=0,"shares")
            if old+amount:
                stock[sid] = old+amount
            else:
                stock.pop(sid,None)
            count+=1
            refused+=int(not entered)
            daily_cost+=fill["fee_micro"]
            daily_gross+=abs(amount)*price*10000
            if order["required_exit"]:
                need(n==-old and n<0,"exit quantity")
                if not entered:
                    blocked.append(sid)
                    if not pre:
                        details.append(dict(regime=mode,model=model,signal=signal,date=date,security_id=sid,
                            shares=old,mark_cents=prior,limit_cents=lim,close_cents=price,
                            decline_bp=str(F(10000*(prior-price),prior)),
                            gap_below_limit_bp_of_mark=str(F(10000*(lim-price),prior)),
                            holding_at_close_micro=old*price*10000))
        end = advance["account"]
        earned = sum(x["amount_micro"] for x in inc["earned"])
        release = sum(x["amount_micro"] for x in inc["paid"])
        need(stock==end["stock"] and end["date"]==date and end["model"]==model and
             end["marks_cents"]=={k:market["prices_cents"][k] for k in stock},"end")
        need(earned==advance["earned_micro"] and release==advance["paid_micro"] and
             total(last,"rights")+earned-release==total(end,"rights") and inc["rights"]==end["rights"],"claims")
        need((moved,daily_cost,daily_gross)==(advance["price_micro"],advance["cost_micro"],advance["turnover_micro"]),
             "cash flow")
        need(end["nav_micro"]==quantity(end)+end["cash_micro"]+total(end,"rights")+total(end,"unsettled")
             ==last["nav_micro"]+moved+earned-daily_cost,"nav")
        need(sorted(blocked)==advance["unfilled_exits"],"exit")
        prices+=moved
        rights+=earned
        fees+=daily_cost
        gross+=daily_gross
        paid+=release
        last=end
        peak=max(last["nav_micro"],peak)
        drawdown=max(drawdown,F((peak-last["nav_micro"])*10000,peak))
    need(turns==len(signals) and last["nav_micro"]==CAP+prices+rights-fees,"rollup")
    if blocked:
        local=book["local"]
        need(not pre and "end" not in book and local["reason"]=="REQUIRED_EXIT" and
             local["evidence"]==sorted(blocked) and local["completed"]==len(obs)
             and local["last_verified"]==local["blocked_at"]==last["date"]
             and local["terminal_micro"] is None,"local")
    else:
        need("local" not in book and book["end"]["account"]==last
             and len(obs)==(22 if pre else 252),"complete")
    return dict(regime=mode,weight=str(F(MASSES[mode],9)),model=model,stage=stage,
                status="REQUIRED_EXIT" if blocked else "COMPLETE",signals=turns,sessions=len(obs),
                last_verified=last["date"],last_nav_micro=last["nav_micro"],
                terminal_micro=last["nav_micro"] if not pre and not blocked else None,
                orders=count,rejected=refused,unfilled_exits=len(blocked),price_micro=prices,
                earned_micro=rights,paid_micro=paid,open_micro=rights-paid,cost_micro=fees,
                gross_micro=gross,observed_drawdown_bp=str(drawdown))


def replay():
    manifest = read(LOG/"manifest.json")
    need({p.name:hash_file(p) for p in LOG.iterdir() if p.name!="manifest.json"}==manifest,"inventory")
    for name,value in read(LOG/"lineage.json")["files"].items():
        need(hash_file(HQ/"r76/m04"/name)==value,"version")
    cal = [(r["signal"],r["date"]) for r in rows(HQ/"r71/layout/sessions.csv")]
    schedule = rows(HQ/"r74/m04/calendar.csv")
    totals=read(LOG/"totals.json")
    need(totals["reason"]=="DONE" and len(totals["entries"])==len(schedule)==126,"common")
    results,details,seen=[],[],set()
    terminal = {model:[] for model in "HBM"}
    for mode in range(3):
        for model in "HBM":
            short,year = [get(f"{mode}_{stage}_{model}") for stage in ("prefix","year")]
            short_rows = snapshots(short)
            need(content(short_rows)==content(snapshots(year)),"prefix")
            proof = year["comparison"]
            for n,k in [(22,"january_sha256"),(24,"through_feb03_sha256")]:
                need(proof[k]==sha256(content(short_rows[:n]).encode()).hexdigest(),"prefix digest")
            for stage,book in (("prefix",short),("year",year)):
                result=audit_book(mode,stage,model,book,cal,schedule,seen,details)
                results.append(result)
            terminal[model].append(result["terminal_micro"])
    need(terminal==totals["terminal_micro"],"terminal")
    for slot,item in enumerate(totals["entries"],1):
        need(item["slot"]==slot and item["requested"] is (slot in seen)
             and item["state"]==("VERIFIED" if slot in seen else "REQUIRED_EXIT"),"budget")
    spec=importlib.util.spec_from_file_location("annual",HQ/"r75/results/astra/adapter.py")
    risk=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(risk)
    observed=risk.process(dict(op="annual_risk",terminal_micro=terminal,valid_common=True))
    need(observed==read(LOG/"risk.json") and observed["status"]=="OK","risk")
    return {"paths.csv":table(results),"exits.csv":table(details)}


if __name__=="__main__":
    data = replay()
    for name,value in data.items():
        p=HERE/name
        if sys.argv[1:]==["--write"]:
            with p.open("xb") as file:
                file.write(value)
        need(p.read_bytes()==value,name)
        print("MATCH",name,len(value.splitlines())-1)
