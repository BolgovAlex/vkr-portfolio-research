"""Совместный разбор месячного результата на пересечении четырех таблиц R65"""
import csv
from collections import Counter
from decimal import Decimal as D, localcontext
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
HQ = HERE.parent
SOURCE = HQ/"r65"
FIXED = HQ/"r63/fixed"
PAIRS = ("B-M","B-H","H-M")
STAGES = ("initial","target","cash_cut","rejection","fee_effect")
TIMING = ("until_execution","target_after",*STAGES[2:])
TURNS = ("turnover_goal_micro","turnover_order_micro","turnover_fill_micro","reserve_micro")


def read(path):
    with path.open(encoding="utf-8",newline="") as src:
        return list(csv.DictReader(src))


def write(path,rows):
    with path.open("x",encoding="utf-8",newline="") as dst:
        writer=csv.DictWriter(dst,fieldnames=list(rows[0]),lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def integer(item):
    if type(item) is int or (type(item) is str and str(int(item))==item):
        return int(item)
    raise ValueError(f"AMOUNT/{item}")


def role(name):
    file=SOURCE/"results"/name/"adapter.py"
    spec=spec_from_file_location("r65_joint_"+name,file)
    module=module_from_spec(spec)
    sys.modules[spec.name]=module
    spec.loader.exec_module(module)
    return module


def table(name,keys):
    answer=role(name).analyze(SOURCE/"analysis",FIXED)
    if name=="sol_2":
        assert answer["status"]=="UNKNOWN" and len(answer["issues"])==2
        assert {(r["key"],r["status"]) for r in answer["issues"]}=={
            ("events/2020-03-13/CUSIP.233331107","UNKNOWN"),
            ("fixed/events/2020-04-08/CUSIP.00206R102","UNKNOWN")}
    else:
        assert answer["status"]=="OK",(name,answer["status"])
    rows=answer["rows"]
    indexed={tuple(row[k] for k in keys):row for row in rows}
    assert len(indexed)==len(rows),name
    return indexed


def boundary_inputs():
    before=read(SOURCE/"analysis/before.csv")
    orders=read(FIXED/"orders.csv")
    quotes=read(SOURCE/"analysis/after.csv")
    daily=read(FIXED/"daily.csv")
    closes={(r["model"],r["date"]):integer(r["nav"]) for r in daily}
    live={(r["model"],r["signal"],r["security_id"]):r for r in orders}
    mark={(r["signal"],r["security_id"],r["point"]):r for r in quotes}
    assert len(quotes)==len(mark)==156 and len(orders)==len(live)==142 and len(closes)==len(daily)==252
    assert len({(r["model"],r["signal"],r["security_id"]) for r in before})==len(before)==224
    assert sum(integer(r["fill"])!=0 for r in orders)==122
    ends={}
    controls={}
    for row in before:
        m,s,sid=row["model"],row["signal"],row["security_id"]
        key=m,s
        trading=mark[s,sid,"execution"]
        final=mark[s,sid,"end"]
        assert s<trading["date"]<final["date"]==ends.setdefault(s,final["date"])
        assert closes[key]==integer(row["nav_micro"])
        held,goal,order,p=(integer(row[k]) for k in ("held","goal","order","mark_cents"))
        lot=goal-held
        q,t=integer(trading["close_cents"]),integer(final["close_cents"])
        fill=fee=0
        totals=controls.setdefault(key,Counter())
        if order:
            actual=live.pop((m,s,sid))
            upper=integer(row["limit_cents"])
            assert actual["date"]==trading["date"] and integer(actual["order"])==order
            assert integer(actual["limit_cents"])==upper and integer(actual["close_cents"])==q
            fill=integer(actual["fill"])
            fee=integer(actual["fee_micro"])
            assert fill==(order if (q-upper)*order<=0 else 0) and fee==abs(fill)*q*3
            totals["reserve_micro"]+=max(0,order)*upper*10003
        for field,n in zip(TURNS[:3],(lot,order,fill),strict=True):
            totals[field]+=abs(n)*p*10000
        # Разность двух независимых разложений должна быть чистой переоценкой
        totals["initial"]+=held*(t-p)*10000
        totals["target"]+=lot*(t-q)*10000
        totals["cash_cut"]+=(order-lot)*(t-q)*10000
        totals["rejection"]+=(fill-order)*(t-q)*10000
        totals["fee_effect"]-=fee
    assert not live and len(ends)==4 and len(controls)==12
    signals=sorted(ends)
    assert signals[1:]==[ends[s] for s in signals[:-1]] and ends[signals[-1]]=="2020-04-30"
    for r in before:
        assert controls[r["model"],r["signal"]]["reserve_micro"]==integer(r["reserve_micro"])
    for row in daily:
        m,d=row["model"],row["date"]
        if d==signals[0]:
            assert closes[m,d]==100_000_000_000
            continue
        s,=[s for s,e in ends.items() if s<d<=e]
        for field in ("price","earned","fee"):
            controls[m,s][field]+=integer(row[field])
    for (m,s),values in controls.items():
        assert sum(values[k] for k in STAGES[:-1])==values["price"] and -values["fee_effect"]==values["fee"]
        assert closes[m,ends[s]]-closes[m,s]==values["price"]+values["earned"]-values["fee"]
    return ends,closes,controls


def time_split(ends,closes,controls):
    """Цена и права до исполнения и после него. Неизвестную ставку не заменяем нулем"""
    before=read(SOURCE/"analysis/before.csv")
    after=read(SOURCE/"analysis/after.csv")
    quotes={(r["signal"],r["security_id"],r["point"]):r for r in after}
    rates=Counter()
    missing=set()
    for event in read(SOURCE/"analysis/events.csv"):
        s,i=event["signal"],event["security_id"]
        e=quotes[s,i,"execution"]["date"]
        assert s<event["date"]<=ends[s] and event["event_type"]=="dividends"
        k=s,i,("pre" if event["date"]<=e else "post")
        if event["usability"]=="CONDITIONAL":
            micro=D(event["cash_per_share_usd"])*1000000
            assert micro>=0 and int(micro)==micro
            rates[k]+=int(micro)
        else:
            assert event["usability"]=="STOP" and not event["cash_per_share_usd"]
            missing.add(k)
    amounts={key:Counter() for key in controls}
    affected=[]
    for r in before:
        m,s,i=r["model"],r["signal"],r["security_id"]
        amount=amounts[m,s]
        q,goal,mark=(integer(r[k]) for k in ("held","goal","mark_cents"))
        pe=integer(quotes[s,i,"execution"]["close_cents"])
        pt=integer(quotes[s,i,"end"]["close_cents"])
        first,last=(s,i,"pre"),(s,i,"post")
        if (q and first in missing) or (goal and last in missing):
            raise ValueError(f"UNKNOWN/{m}/{s}/{i}/right")
        amount["prior_price"]+=q*(pe-mark)*10000
        amount["goal_price"]+=goal*(pt-pe)*10000
        if q:
            amount["prior_rights"]+=q*rates[first]
        if goal:
            amount["goal_rights"]+=goal*rates[last]
        if last in missing and q:
            assert not goal
            affected.append(dict(model=m,signal=s,security_id=i,held=q,goal=goal,
                                 initial_multiplier=q,target_multiplier=-q,
                                 before_multiplier=0,after_multiplier=goal,
                                 opening_micro=closes[m,s],rate="UNKNOWN"))
        elif q:
            amount["carried_after_close"]+=q*((pt-pe)*10000+rates[last])
    assert len(affected)==3 and len(missing)==1
    for key,v in controls.items():
        a=amounts[key]
        assert a["prior_price"]+a["goal_price"]==v["initial"]+v["target"]
    return amounts,affected


def join_stages(ends,closes,controls,turns,all_flows,rights):
    assert set(controls)==set(turns)==set(all_flows)==set(rights)
    amounts,affected=time_split(ends,closes,controls)
    issues={(a["model"],a["signal"]) for a in affected}
    output=[]
    for key,v in sorted(controls.items()):
        m,s=key
        assert all(integer(turns[key][k])==v[k] for k in TURNS),key
        row=dict(model=m,signal=s,end=ends[s],opening_micro=closes[key],closing_micro=closes[m,ends[s]])
        for tag,account in (("rights",rights),("full",all_flows)):
            total=integer(account[key]["net_micro"])
            for k in STAGES:
                value=account[key][k+"_micro"]
                if key in issues and k in ("initial","target"):
                    if tag=="full":
                        coeff=account[key]["unresolved"][k]
                        q=next(r["held"] for r in affected if (r["model"],r["signal"])==key)
                        assert value is None and coeff=={"events/2020-03-13/CUSIP.233331107":q if k=="initial" else -q}
                        assert not account[key]["net_terms"]
                    else:
                        assert value=="UNKNOWN",(key,k,value)
                    row[tag+"_"+k]="UNKNOWN"
                else:
                    row[tag+"_"+k]=integer(value)
            assert total==(v["earned"] if tag=="rights" else row["closing_micro"]-row["opening_micro"])
            combined=total-sum(row[tag+"_"+k] for k in STAGES[2:])
            if key not in issues:
                assert combined==row[tag+"_initial"]+row[tag+"_target"]
            a=amounts[key]
            pre=a["prior_rights"]+(a["prior_price"] if tag=="full" else 0)
            post=a["goal_rights"]+(a["goal_price"] if tag=="full" else 0)
            assert pre+post==combined,(key,tag,pre,post,combined)
            row[tag+"_until_execution"]=pre
            row[tag+"_target_after"]=post
        if key not in issues:
            assert row["full_initial"]-row["full_until_execution"]==a["carried_after_close"]
        assert row["rights_fee_effect"]==0
        for k in STAGES:
            if key in issues and k in ("initial","target"):
                continue
            assert row["full_"+k]-row["rights_"+k]==v[k],(m,s,k)
        output.append({**row,**{field:v[field] for field in TURNS}})
    return output,affected


def rate_exposure(books,affected):
    """Вклад ставки в исходную разбивку каждой пары, приравнивания неизвестной ставки к нулю нет"""
    by_model={r["model"]:r for r in affected}
    (s,i),={(r["signal"],r["security_id"]) for r in affected}
    assert set(by_model)==set("HBM") and all((r["signal"],r["security_id"])==(s,i) for r in affected)
    account={(r["model"],r["signal"]):r for r in books}
    table=[]
    for pair in PAIRS:
        a,b=pair.split("-")
        l,h=by_model[a],by_model[b]
        assert all(r["initial_multiplier"]==-r["target_multiplier"] and r["after_multiplier"]==0 for r in (l,h))
        left,right=[account[m,s] for m in (a,b)]
        factor=log_scale(left,right)
        usd=l["held"]-h["held"]
        bp=factor*1000000*(D(l["held"])/l["opening_micro"]-D(h["held"])/h["opening_micro"])
        table.append(dict(signal=s,security_id=i,pair=pair,initial_usd_per_usd=usd,
                          target_usd_per_usd=-usd,initial_bp_per_usd=format(bp,".12f"),
                          target_bp_per_usd=format(-bp,".12f"),net_bp_per_usd=0))
    return table


def log_scale(left,right):
    x,y=(D(r["closing_micro"])/r["opening_micro"] for r in (left,right))
    return D(10000)*(((x/y).ln()/(x-y)) if x!=y else 1/x)


def joint_contrasts(books):
    data={(r["model"],r["signal"]):r for r in books}
    signals=sorted({s for m,s in data})
    results=[]
    for pair in PAIRS:
        a,b=pair.split("-")
        sums=Counter()
        for signal in signals:
            left,right=data[a,signal],data[b,signal]
            def stage(row,key):
                return D(row[key])/row["opening_micro"]
            x,y=(stage(r,"closing_micro") for r in (left,right))
            ratio=(x/y).ln()
            factor=log_scale(left,right)
            values={k+"_bp":factor*(stage(left,"full_"+k)-stage(right,"full_"+k)) for k in TIMING}
            assert abs(sum(values.values())-10000*ratio)<D("1e-36")
            for tag in TIMING[:-1]:
                key="rights_"+tag
                values[key+"_bp"]=factor*(stage(left,key)-stage(right,key))
            values["net_bp"]=10000*ratio
            values["net_micro"]=(left["closing_micro"]-left["opening_micro"])-(right["closing_micro"]-right["opening_micro"])
            results.append(dict(pair=pair,signal=signal,end=left["end"],**values))
            sums.update(values)
        l,r=data[a,signals[-1]],data[b,signals[-1]]
        assert sums["net_micro"]==l["closing_micro"]-r["closing_micro"]
        assert abs(sums["net_bp"]-D(10000)*(D(l["closing_micro"])/r["closing_micro"]).ln())<D("1e-36")
        results.append(dict(pair=pair,signal="ALL",end=l["end"],**sums))
    for moment in [*signals,"ALL"]:
        bm,bh,hm=[r["net_bp"] for r in results if r["signal"]==moment]
        assert abs(bm-bh-hm)<D("1e-36")
    return [{k:(format(v,".12f") if k.endswith("_bp") else v) for k,v in row.items()} for row in results]


def build(out):
    ends,closes,controls=boundary_inputs()
    turns,all_flows,rights=[table("sol_"+str(i),("model","signal")) for i in (1,2,3)]
    joint,affected=join_stages(ends,closes,controls,turns,all_flows,rights)
    with localcontext() as ctx:
        ctx.prec=55
        contrasts=joint_contrasts(joint)
        rates=rate_exposure(joint,affected)
    prices=table("sol_4",("pair",))
    assert set(prices)=={(pair,) for pair in PAIRS}
    bounds=[]
    for row in contrasts:
        if row["signal"]!="ALL":
            continue
        data=prices[row["pair"],]
        assert integer(data["initial_gap_micro"])==row["net_micro"]
        statuses={k:data[k] for k in ("single_status","joint_status")}
        assert set(statuses.values())<={"CROSS","TOUCH","NO","UNKNOWN"}
        if statuses["single_status"]=="CROSS":
            assert statuses["joint_status"] in ("CROSS","UNKNOWN")
        bounds.append(dict(pair=row["pair"],net_micro=row["net_micro"],**statuses))
    examples=role("astra").examples()
    faces=[{k:r[k] for k in ("case","status","rank","dimension")} for r in examples]
    assert faces and len({r["case"] for r in faces})==len(faces)
    # Удержанные после сделки акции объясняют различие двух разбиений
    comparison=read(SOURCE/"results/sol_2/output/cumulative.csv")
    bridge=[]
    for row in contrasts:
        if row["signal"]!="ALL":
            continue
        v,=[r for r in comparison if r["pair"]==row["pair"] and r["end"]==row["end"]]
        kept=D(v["old_actual_bp"])-D(row["until_execution_bp"])
        after=sum(D(row[k+"_bp"]) for k in ("target_after","cash_cut","rejection"))
        assert abs(kept+D(v["new_actual_bp"])-after)<D("1e-10")
        assert abs(D(v["observed_net_bp"])-D(row["net_bp"]))<D("1e-10")
        bridge.append(dict(pair=row["pair"],until_execution_bp=row["until_execution_bp"],
                           held_after_bp=str(kept),new_buy_bp=v["new_actual_bp"],
                           fee_effect_bp=row["fee_effect_bp"],net_bp=row["net_bp"]))
    sys.path.insert(0,str(HERE))
    from cash_bounds import verify
    checks=verify(HQ,read)
    out.mkdir()
    write(out/"ownership.csv",bridge)
    write(out/"witness_check.csv",checks)
    for name,rows in (("book_stages",joint),("pair_stages",contrasts),("prices",bounds),("geometry",faces),("missing_rates",affected),
                      ("coefficient",rates)):
        write(out/(name+".csv"),rows)
    print("MATCH 12 books by signal, 3 pairs, 224 targets, 142 orders, 122 fills,",len(faces),"geometry cases")


if __name__=="__main__":
    build(Path(sys.argv[1]))
