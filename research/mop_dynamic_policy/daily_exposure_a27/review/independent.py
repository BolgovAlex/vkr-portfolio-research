"""Независимый пересчет A27 в рациональной арифметике по байтам Git."""
import csv
from collections import Counter, defaultdict
from datetime import datetime
from fractions import Fraction as F
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys

import pyarrow as pa
import pyarrow.parquet as pq

MOD = "research/mop_dynamic_policy/daily_exposure_a27"
FROZEN = "51370553cf3a4a058d2c5d30f0c8abad2d914785"
ORIGIN, END = "2019-12-31", "2020-12-31"
MODELS = {"H":"historical_standard","B":"boosted_standard","M":"markowitz_standard"}
STOCKS, NAME = F(4,5), F(1,10)
FEE = F(3,10000)

def insist(ok, message):
    if not ok:
        raise ValueError(message)

def git(repo, reference):
    return subprocess.check_output(["git", "-C", str(repo), "show", reference])

def inputs(repo):
    pins = json.loads(git(repo, FROZEN+":"+MOD+"/inputs.json"))
    data = {}
    for group in pins.values():
        for key, pin in group["files"].items():
            blob = git(repo, group["rev"]+":"+pin["path"])
            insist(hashlib.sha256(blob).hexdigest()==pin["sha256"], (key,"sha256"))
            framed = ("blob "+str(len(blob))+"\0").encode()+blob
            insist(hashlib.sha1(framed).hexdigest()==pin["git_blob"], (key,"git blob"))
            data[key]=blob
    insist(len(data)==33,"33 inputs")
    previous=json.loads(data["a25_manifest"])["base"]["files"]
    insist(previous==pins["base"]["files"],"common BASE pins")
    controls=json.loads(data["r18_pins"])
    for k in ("a25_cash","a25_components","a25_issues","a25_orders","a25_stages"):
        p=pins["a25"]["files"][k]
        insist(controls[p["path"]]==p["sha256"],(k,"R18 control"))
    return data

def rows(raw):
    return list(csv.DictReader(io.StringIO(raw.decode("utf-8"))))

def idx(sequence, key):
    answer={}
    for x in sequence:
        k=key(x)
        insist(k not in answer,("duplicate",k))
        answer[k]=x
    return answer

def date(value):
    return value.date().isoformat() if isinstance(value,datetime) else value

def scan(raw, keys, columns, past=True):
    days=sorted(keys)
    for i in range(0,len(days),24):
        clauses=[]
        for d in days[i:i+24]:
            if keys[d]:
                t=datetime.fromisoformat(d)
                clause=[("date","==",t),("security_id","in",sorted(keys[d]))]
                if past:
                    clause.append(("signal_date","<",t))
                clauses.append(clause)
        if clauses:
            tab=pq.read_table(pa.BufferReader(raw),columns=columns,filters=clauses,use_threads=False)
            yield from tab.to_pylist()

def active_marks(data, closekeys, exkeys):
    fields=["date","security_id","signal_date","event_type","basis_failure","cash_failure",
            "source_symbol","cash_usd","split_ratio","payable_on"]
    ex={}
    for label in ("events","corrections"):
        for r in scan(data[label],exkeys,fields):
            k=(date(r["date"]),r["security_id"],date(r["signal_date"]))
            if label=="corrections":
                insist(k in ex,("correction without event",k))
            ex[k]=r
    for r in rows(data["continuation_events"]):
        k=(r["date"],r["security_id"],r["signal_date"])
        if k[1] in exkeys.get(k[0],()):
            insist(k not in ex,("duplicate continuation event",k))
            ex[k]=r
    needed_ex=defaultdict(set)
    for d,sid,_ in ex:
        needed_ex[d].add(sid)
    latest={}
    for r in scan(data["daily_marks"],needed_ex,["date","security_id","signal_date"]):
        k=(date(r["date"]),r["security_id"])
        latest[k]=max(latest.get(k,""),date(r["signal_date"]))
    marks={}
    for r in scan(data["daily_marks"],closekeys,["date","security_id","signal_date",
                    "nominal_close_candidate_usd","basis_failure","cash_failure",
                    "share_factor_from_anchor","quote_status"]):
        k=(date(r["date"]),r["security_id"])
        if k not in marks or r["signal_date"]>marks[k]["signal_date"]:
            marks[k]=r
    overrides={}
    for label in ("cash_r2","cash_r3"):
        overrides.update({(r["date"],r["security_id"]):r for r in rows(data[label])})
    final={}
    for (d,s,anchor),r in ex.items():
        key=d,s
        if anchor!=latest.get(key):
            continue
        insist(r["event_type"]=="dividends" and F(str(r["split_ratio"]))==1 and not r["basis_failure"],
               ("unresolved share basis",key))
        if r["cash_failure"]:
            overlay=overrides.get(key)
            insist(overlay is not None and overlay["symbol"]==r["source_symbol"],("cash overlay",key))
            rate,pay=F(overlay["amount_usd"]),overlay["pay_date"]
        else:
            rate,pay=F(str(r["cash_usd"])),date(r["payable_on"])
        insist(pay>=d and rate>0,("dividend terms",key))
        final[key]=(rate,pay)
    wanted={(d,k) for d,s in closekeys.items() for k in s}
    insist(set(marks)==wanted,("mark coverage",len(marks),len(wanted)))
    answer={}
    for k,r in marks.items():
        insist(r["nominal_close_candidate_usd"]>0 and not r["basis_failure"] and (not r["cash_failure"] or k in final)
               and r["share_factor_from_anchor"]==1 and r["quote_status"]=="conditional_nominal_vendor_close",
               ("date/nominal mark",k,r["cash_failure"],r["basis_failure"],r["quote_status"], k in final))
        answer[k]=F(str(r["nominal_close_candidate_usd"]))
    return answer,final

def episode_spans(values):
    """Выделить подтвержденные отрезки с учетом возможных разрывов."""
    spans=[]
    previous_ok=0
    j=1
    while j<len(values):
        g=values[j]
        if g is not None and g>=0:
            previous_ok=j
        if g is None or g>=0:
            j+=1
            continue
        lo=j
        while j<len(values) and values[j] is not None and values[j]<0:
            j+=1
        hi=j-1
        next_ok=next((k for k in range(j,len(values)) if values[k] is not None and values[k]>=0),None)
        spans.append((lo,hi,previous_ok,next_ok))
    return spans

def build(repo):
    data=inputs(repo)
    cal=idx((r for r in rows(data["sessions"]) if ORIGIN<=r["session_date"]<=END),lambda x:x["session_date"])
    dates=sorted(cal)
    insist(len(dates)==254 and dates[0]==ORIGIN and dates[-1]==END,"calendar")
    at={d:j for j,d in enumerate(dates)}
    control_orders=idx(rows(data["a25_orders"]),lambda x:(x["model"],x["signal"],x["security_id"]))
    daily_marks_needed,exs=defaultdict(set),defaultdict(set)
    settlements=idx(rows(data["trade_dates"]),lambda r:r["trade_date"])
    archive=json.loads(data["book"],parse_float=str)["branches"]
    models,qtys,events_by_book,days_by_book,orders={},{},{},{},{}
    for model,name in MODELS.items():
        b=archive[name]
        dly=idx(b["daily"],lambda x:x["date"])
        insist(list(dly)==dates and not b["signals"][ORIGIN]["positions"],("book window",model))
        signals=set(b["signals"])
        h, by_day=Counter(),defaultdict(list)
        found={}
        for d,s,q,p,c in b["fills"]:
            insist(ORIGIN<d<=END and d in at,("fill date",d))
            q,p,c=F(q),F(p),F(c)
            insist(q and q.denominator==1 and p>0 and c==abs(q)*p*FEE,(model,d,s,"fill"))
            found[d,s]=(q,p,c)
            by_day[d].append((s,q,p,c))
        anchors={}
        for signal,_,batch in b["submitted"]:
            execution=dates[at[signal]+1]
            anchors[execution]=signal
            for s,q,band in batch:
                q,band=F(q),F(band)
                reference=control_orders.pop((model,signal,s))
                insist(F(reference["signed_order"])==q and F(reference["order_limit_usd"])==band
                       and reference["execution"]==execution,(model,signal,s,"submitted"))
                fill=found.pop((execution,s),None)
                if fill:
                    insist(fill==(F(reference["archived_fill"]),F(reference["fill_price_usd"]),
                                  F(reference["commission_usd"])) and fill[0]==q
                           and (fill[1]<=band if q>0 else fill[1]>=band),(model,signal,s,"A25 fill"))
                else:
                    insist(reference["status"]=="no_archived_fill" and F(reference["archived_fill"])==0,
                           (model,signal,s,"refusal"))
        insist(len(anchors)==12 and not found,("A25 key coverage",model))
        qtys[model]={}
        for d in dates:
            exs[d].update(s for s,q in h.items() if q)
            for s,q,_,_ in by_day[d]:
                h[s]+=q
                insist(h[s]>=0,(model,d,s,"negative holdings"))
            qtys[model][d]={s:q for s,q in h.items() if q}
            daily_marks_needed[d].update(qtys[model][d])
            if d in signals:
                insist({s:F(q) for s,q in b["signals"][d]["positions"].items()}==qtys[model][d],
                       (model,d,"signal positions"))
        models[model]=(dly,by_day,signals,anchors)
    insist(not control_orders,"extra A25 order")
    marks,terms=active_marks(data,daily_marks_needed,exs)
    results,issues,all_episodes={},{},[]
    for model,(arch,by_day,signals,anchors) in models.items():
        bookqty=qtys[model]
        sids=sorted(set().union(*(h.keys() for h in bookqty.values())))
        series={k:[] for k in ["80","10","either",*sids]}
        rights,unsettled=[],[]
        settled=F(100000)
        results[model],issues[model],orders[model]={},{},by_day
        prior={}
        for j,d in enumerate(dates):
            files=by_day[d]
            old=bookqty[dates[j-1]] if j else {}
            released=sum((amount for due,amount in unsettled if due<=d),F())
            settled+=released
            unsettled=[(due,a) for due,a in unsettled if due>d]
            accrued=F()
            for s,q0 in old.items():
                if (d,s) in terms:
                    rate,pay=terms[d,s]
                    ent=q0*rate
                    accrued+=ent
                    rights.append((pay,ent))
                    events_by_book.setdefault(model,[]).append((d,s,"dividend_entitlement",ent,q0,rate,pay))
            fee=F()
            for s,q,p,c in files:
                fee+=c
                if q>0:
                    insist(settled>=q*p+c,(model,d,"settled affordability"))
                    settled-=q*p+c
                else:
                    due=settlements[d]["candidate_first_open_with_proceeds"]
                    insist(due>d,(model,d,"settlement"))
                    unsettled.append((due,-q*p-c))
            paid=sum((a for due,a in rights if due<=d),F())
            settled+=paid
            rights=[(due,a) for due,a in rights if due>d]
            calc_unsettled=sum((a for _,a in unsettled),F())
            calc_rights=sum((a for _,a in rights),F())
            cur=bookqty[d]
            equities={s:q*marks[d,s] for s,q in cur.items()}
            value=sum(equities.values(),F())
            nav=settled+calc_unsettled+calc_rights+value
            observed=arch[d]
            insist((nav,value,settled,calc_unsettled,calc_rights,len(cur),len(rights))==
                   tuple(F(observed[a]) for a in ("nav_usd","marked_positions_usd","settled_cash_usd",
                       "unsettled_sales_usd","dividend_receivables_usd","position_count","receivable_count")),
                   (model,d,"daily audit"))
            unit_prices={s:marks[d,s] for s in cur}
            margins={s:NAME*nav-equities.get(s,F()) for s in sids}
            agg=STOCKS*nav-value
            worst=min(cur,key=lambda s:(margins[s],s)) if cur else ""
            nm=margins[worst] if worst else NAME*nav
            day={"nav":nav,"stocks":value,"settled":settled,"pending":calc_unsettled,"rights":calc_rights,
                 "stock_slack":agg,"issue_slack":nm,"worst":worst,"signal":d in signals,
                 "execution_session":d in anchors,"fills":len(files),"accrued":accrued,"paid":paid,
                 "released":released,"fee":fee,"claim_count":len(rights)}
            if j:
                active = set(old)|set(cur)
                by_sid={s:(q,p,c) for s,q,p,c in files}
                old_value=F()
                sale_gain,buy_gain,kept_gain,qty_change=F(),F(),F(),F()
                for s in active:
                    q0=old.get(s,F())
                    q1=cur.get(s,F())
                    p0=marks[dates[j-1],s] if q0 else F()
                    p1=marks[d,s] if q1 else F()
                    q,p,_=by_sid.get(s,(F(),F(),F()))
                    sold=max(-q,F())
                    bought=max(q,F())
                    old_value+=q0*p0
                    kept_gain+=(q0-sold)*(p1-p0)
                    sale_gain+=sold*(p-p0)
                    buy_gain+=bought*(p1-p)
                    qty_change+=bought*p1-sold*p0
                insist(value-old_value==kept_gain+qty_change and nav-prior["nav"]==
                       kept_gain+sale_gain+buy_gain-fee+accrued,(model,d,"boundary USD bridge"))
                day.update(retained_mark=kept_gain,sale_price=sale_gain,buy_mark=buy_gain,
                           quantity_value=qty_change,nav_change=nav-prior["nav"])
            results[model][d]=day
            issues[model][d]={s:(cur.get(s,F()),unit_prices.get(s),margins[s]) for s in sids}
            for k,slack in (("80",agg),("10",nm),("either",min(agg,nm)),*margins.items()):
                series[k].append(slack)
            prior=day
        for k,vals in series.items():
            navs=[results[model][d]["nav"] for d in dates]
            for a,b,lo,hi in episode_spans(vals):
                ru=min(range(a,b+1),key=lambda j:(vals[j],j))
                rf=min(range(a,b+1),key=lambda j:(vals[j]/navs[j],j))
                reference=max((d for d in anchors if d<dates[a]),default=None)
                all_episodes.append({"model":model,"limit":k,"start":dates[a],"last_excess":dates[b],
                    "previous":dates[a-1],"sessions":b-a+1,"duration_upper":(hi if hi is not None else len(dates))-lo-1,
                    "recovery":dates[hi] if hi is not None else None,"right_censored":hi is None,
                    "minimum_usd":vals[ru],"minimum_usd_date":dates[ru],
                    "minimum_ratio":vals[rf]/navs[rf],"minimum_ratio_date":dates[rf],
                    "with_fills":bool(results[model][dates[a]]["fills"]),
                    "signal":dates[a] in signals,"execution_session":dates[a] in anchors,
                    "previous_close":reference,
                    "previous_close_ok":vals[at[reference]]>=0 if reference is not None else None})
    stage_ref=[x for x in rows(data["a25_stages"]) if x["stage"] in ("start","close")]
    insist(len(stage_ref)==72,"72 stage records")
    for x in stage_ref:
        d=x["signal"] if x["stage"]=="start" else x["execution"]
        obs=results[x["model"]][d]
        for field,k in (("nav_usd","nav"),("stocks_usd","stocks"),("settled_usd","settled"),
                       ("pending_sales_usd","pending"),("rights_usd","rights"),
                       ("risk_slack_usd","stock_slack"),("name_slack_usd","issue_slack")):
            insist(F(x[field])==obs[k],("A25 stage",x["model"],d,k))
        insist(x["worst_issue"]==obs["worst"],("A25 worst",x["model"],d))
    refs=rows(data["a25_issues"])
    insist(len(refs)==666,"666 positions")
    for x in refs:
        m,s=x["model"],x["security_id"]
        for phase,d,unit in (("start",x["signal"],"held_at_signal"),
                             ("close",x["execution"],"verified_close_units")):
            daily=results[m][d]
            q,p,g=issues[m][d].get(s,(F(),None,NAME*daily["nav"]))
            insist(q==F(x[unit]) and (q*p if q else 0)==F(x[f"{phase}_equity_usd"])
                   and g==F(x[f"{phase}_10pct_slack_usd"]),("A25 issue",m,d,s,phase))
    controls=rows(data["close"])
    insist(len(controls)==36,"36 R18 flags")
    for r in controls:
        m,d=r["model"],r["execution"]
        for flag,day in (("start_ok",r["signal"]),("close_ok",d)):
            x=results[m][day]
            insist(int(r[flag])==int(min(x["stock_slack"],x["issue_slack"])>=0),("R18",flag,m,day))
    counts={}
    for m,days in results.items():
        counts[m]=[sum(days[d]["stock_slack"]<0 for d in dates[1:]),
                   sum(days[d]["issue_slack"]<0 for d in dates[1:]),
                   sum(min(days[d]["stock_slack"],days[d]["issue_slack"])<0 for d in dates[1:])]
    counts["union"]=[sum(any(results[m][d][f]<0 for m in results) for d in dates[1:])
                    for f in ("stock_slack","issue_slack")]
    insist(len(marks)==3413 and sum(len(qtys[m][d]) for m in MODELS for d in dates[1:])==7767,"mark footprint")
    priority={}
    for model,(arch,by_day,signals,anchors) in models.items():
        tests=[("DG","2020-01-02","CUSIP.256677105"),("CAG","2020-08-03","CUSIP.205887102")]
        if model=="H":
            tests.append(("H_80pct","2020-11-02",None))
        a25_fixed=idx((r for r in rows(data["a25_stages"]) if r["stage"]=="trade_price_fee"),
                      lambda r:(r["model"],r["execution"]))
        a25_issues=idx(refs, lambda r:(r["model"],r["signal"],r["security_id"]))
        for name,d,sid in tests:
            signal=anchors[d]
            today,prior=results[model][d],results[model][signal]
            eq0=prior["stocks"]
            nav0=prior["nav"]
            for s,q,p,c in by_day[d]:
                signal_mark=F(a25_issues[model,signal,s]["signal_mark_usd"])
                nav0+=q*(signal_mark-p)-c
                eq0+=q*signal_mark
            frozen=a25_fixed[model,d]
            insist((eq0,nav0)==(F(frozen["stocks_usd"]),F(frozen["nav_usd"])),
                   (model,d,"independent fixed-mark start"))
            factor=NAME if sid else STOCKS
            prior_quantity,fill_quantity,quantity=F(),F(),F()
            payoff,per_share,payable,ex_units=F(),None,None,None
            if sid:
                prior_quantity=issues[model][signal].get(sid,(F(),))[0]
                fill_quantity=sum((q for s,q,p,c in by_day[d] if s==sid),F())
                quantity,mark,_=issues[model][d].get(sid,(F(),None,None))
                field=a25_issues.get((model,signal,sid))
                if field is None:
                    insist(not any((prior_quantity,fill_quantity,quantity)) and
                           not any(event[:2]==(d,sid) for event in events_by_book[model]),
                           (model,d,sid,"absent reference requires no holding, trade, or entitlement"))
                    amount0=F()
                else:
                    amount0=(prior_quantity+fill_quantity)*F(field["signal_mark_usd"])
                amount1=quantity*mark if quantity else F()
                events=[event for event in events_by_book[model] if event[:2]==(d,sid)]
                if events:
                    _,_,_,payoff,ex_units,per_share,payable=events[0]
            else:
                amount0,amount1=eq0,today["stocks"]
            own=amount1-amount0
            other=today["stocks"]-eq0-own
            accrued=today["accrued"]
            start=factor*nav0-amount0
            end=factor*today["nav"]-amount1
            insist(nav0+own+other+accrued==today["nav"] and
                   start+(factor-1)*own+factor*other+factor*accrued==end,(model,name,"A25 witness bridge"))
            priority[f"{name}:{model}"]={"date":d,"signal":signal,"quantity_before":prior_quantity,
                "quantity_fill":fill_quantity,"quantity_close":quantity,"close_nav":today["nav"],"prior_fixed_nav":nav0,
                "own_price":own,"other_price":other,"new_rights":accrued,"this_right":payoff,
                "units_before_ex":ex_units,"payable":payable,"specific_rate":per_share,"slack_before":start,
                "slack_own_effect":(factor-1)*own,"slack_other_effect":factor*other,
                "slack_rights_effect":factor*accrued,"slack_close":end}
    return {"days":results,"issues":issues,"episodes":all_episodes,"counts":counts,
            "accrual":events_by_book,"priority":priority,"fills":orders,
            "clearing":{d: r["candidate_first_open_with_proceeds"] for d,r in settlements.items() if ORIGIN<d<=END}}

def main(argv):
    repo,out=argv[1:]
    result=build(repo)
    Path(out).write_text(json.dumps(result,sort_keys=True,default=str)+"\n")
    print("PASS independent 33 inputs, 759 marked closes, 3 opening rows, 72 A25 stages, 666 A25 issues, 72 R18 flags and 7 priority bridges")
    print("Days",result["counts"])
    for m in MODELS:
        print(m,Counter("issue" if x["limit"].startswith("CUSIP.") else x["limit"] for x in result["episodes"] if x["model"]==m))
    for x in result["episodes"]:
        if (x["limit"]=="CUSIP.256677105" and x["start"]=="2020-01-02") or (
            x["model"],x["limit"],x["start"])==("H","80","2020-11-02"):
            print(x)
if __name__=="__main__":
    main(sys.argv)
