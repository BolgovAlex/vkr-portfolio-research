"""Входы трех задач, кассовые границы и фиксация лимитов до обращения к ценам марта"""
import csv
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parents[2]))

from research.hq_reviews.r34.boundary import prepare
from research.hq_reviews.r34.ledger import ROOT, X, Q, LAST, digest, emit, index, require, rows, text
from research.hq_reviews.r34.results.astra import preflight

Z = X/"r34"
A,L,S,V,W = [Z/"results"/p/"output" for p in ("astra","sol_1","sol_2","terra_a","terra_b")]
K = ("model","signal","security_id")
FEE = Q(3,10000)


def pins():
    refs = index(rows(HERE/"inputs/kit.csv"),("path",))
    for (file,),ref in refs.items():
        require(digest((ROOT/file).read_bytes())==ref["sha256"],file)
    return len(refs)


def panel(packet,name):
    return index(csv.DictReader(packet.files[name].decode().splitlines()),("security_id",))


def bind(model,ref,job,control,intake,commands,temp):
    slot,_,bound = prepare(model)
    r = preflight.stage(ROOT,slot,bound,temp/model)
    require(r["status"]=="PASS" and r["step"]=="PREPARED" and not r["issued"] and
            r["authorization"]=="NOT_GRANTED" and r["searches"]==0 and r["submission"]=="STOP" and
            r["proof_status"]=="UNKNOWN" and r["description"]==commands[slot["slot"]] and
            not r["description"]["executed"],model,"stage")
    for k in ("account_sha256","snapshot_sha256","queue_sha256","inventory_sha256","forecast_sha256",
              "packet_lock_sha256","authorization","slot","signal"):
        require(r[k]==job[k]==ref[k]==intake[k],model,k)
    require(r["inventory_sha256"]==r["ledger_sha256"]==r["bound_sha256"] and
            ref["previous"]==intake["previous"]==slot["previous_slot"] and
            ref["nav_usd"]==r["nav_usd"] and intake["settled_usd"]==r["settled_usd"],model,"snapshot")
    for k in ("positions","held","active","exits","scenarios","weight","nav_usd","settled_usd",
              "command_sha256","order_sha256","status","step","method","mode","previous_slot","searches"):
        require(str(r[k])==job[k],model,k)
    for name,value in bound.packet.files.items():
        require(digest(value)==r["hashes"][name]==job[name.split(".")[0]+"_sha256"],model,name)
    expected = [(i,c) for i in ("separate","once") for c in ("exact","binary64")]
    require(r["cases"]==[i+"/"+c for i,c in expected] and job["representations"]=="4",model,"cases")
    for i,c in expected:
        line = control[model,i,c]
        require(line["matrix_sha256"]==r["matrices"][i] and line["matrix_file_sha256"]==r["matrix_files"][i]
                and all(line[k]==job[k] for k in ("slot","signal","status","authorization","searches","order_sha256",
                                                   "command_sha256","weight","active","scenarios")),model,i,c)
    return bound.packet


def run(out):
    n = pins()
    jobs = index(rows(A/"jobs.csv"),("model",))
    cases = index(rows(A/"cases.csv"),("model","interpolation","current"))
    commands = json.loads((ROOT/A/"commands.json").read_bytes())
    intake = index(rows(L/"intake.csv"),("model",))
    refs = index(rows(Z/"inputs/next.csv"),("model",))
    exits = index(rows(Z/"inputs/exits.csv"),K)
    forced = index(rows(L/"forced.csv"),K)
    caps = index(rows(L/"cash_caps.csv"),K)
    require(len(jobs)==len(intake)==len(refs)==len(commands)==3 and len(cases)==12 and len(caps)==48
            and len(exits)==11 and exits.keys()==forced.keys(),"coverage")
    limits,summary = [],[]
    with TemporaryDirectory() as work:
        for model in "HBM":
            job = jobs[model,]
            packet = bind(model,refs[model,],job,cases,intake[model,],commands,Path(work))
            state, = csv.DictReader(packet.files["state.csv"].decode().splitlines())
            holds,marks = panel(packet,"holdings.csv"),panel(packet,"marks.csv")
            require(holds.keys()==marks.keys() and len(marks)==int(job["positions"]) and
                    state["model"]==model and state["signal"]==LAST and state["nav_usd"]==job["nav_usd"] and
                    all(state[f]==intake[model,][f] for f in ("settled_usd","unsettled_usd","rights_usd")),model)
            cash,nav = Q(state["settled_usd"]),Q(state["nav_usd"])
            equity,leaving,net = Q(0),Q(0),Q(0)
            active,held,count = 0,0,0
            for (sid,),mark in sorted(marks.items()):
                key = model,LAST,sid
                row = holds[sid,]
                p,q = Q(mark["mark_usd"]),int(row["held_shares"])
                require(p==Q(row["mark_usd"])>0 and q>=0 and mark["active"] in ("0","1"),key)
                equity += p*q
                held += q>0
                if mark["active"]=="1":
                    active += 1
                    cap = caps[key]
                    cents = int(105*p)
                    unit = Q(cents,100)*(1+FEE)
                    buy = cash//unit
                    rest = cash-buy*unit
                    expected = dict(mark_usd=p,buy_limit_cents=cents,settled_usd=cash,unit_with_fee_usd=unit,
                                max_buy_shares=buy,reserve_usd=unit*buy,free_usd=rest,shortfall_next_usd=unit-rest)
                    require(0<=rest<unit and all(Q(cap[k])==v for k,v in expected.items()),key,"cap")
                    continue
                count += 1
                source,check = exits[key],forced[key]
                cents = -((-95*p)//1)
                proceeds = Q(cents,100)*q*(1-FEE)
                require(q==int(source["shares"])==int(check["shares"])>0 and
                        p==Q(source["mark_usd"])==Q(check["mark_usd"]) and check["symbol"]==source["symbol"]
                        and int(check["sell_limit_cents"])==cents and Q(check["mark_value_usd"])==q*p and
                        Q(check["net_at_limit_usd"])==proceeds,key)
                limits.append(dict(model=model,signal=LAST,security_id=sid,symbol=source["symbol"],shares=q,
                              mark_usd=text(p),sell_limit_cents=cents,authorization="NOT_GRANTED"))
                leaving += q*p
                net += proceeds
            require(nav==equity+cash+Q(state["unsettled_usd"])+Q(state["rights_usd"]) and
                    active==16 and held==int(job["held"]) and count==int(job["exits"]),model,"account")
            summary.append(dict(model=model,slot=job["slot"],nav_usd=text(nav),cash_usd=text(cash),
                    equity_usd=text(equity),inactive=count,inactive_usd=text(leaving),share_of_equity=str(leaving/equity),
                    conditional_net_at_limits_usd=text(net),active=active,representations=4,authorization="NOT_GRANTED"))
    require(len(limits)==11 and len({r["security_id"] for r in limits})==4,"limits")
    emit(out/"limits.csv",limits)
    emit(out/"books.csv",summary)
    print("MATCH",n,"pins, 3 OWN inputs, 12 cases, 48 cash caps, 11 limits, 0 searches")


if __name__=="__main__":
    run(Path(sys.argv[1]))
