"""Приемка R35. Передача сертификатов и границы одинаковых покупок в январе"""
import csv
from pathlib import Path
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parents[2]))

from research.hq_reviews.r31.results.astra import fixtures
from research.hq_reviews.r34.boundary import prepare
from research.hq_reviews.r34.ledger import ROOT, X, Q, LAST, digest, emit, index, require, rows, text
from research.hq_reviews.r35.results.astra import evidence
from research.hq_reviews.r35.results.sol_1 import feasibility

Z = X/"r35"
A,L,S,V,W = [Z/"results"/p/"output" for p in ("astra","sol_1","sol_2","terra_a","terra_b")]
PILOT = X/"r25/pilot/nominal"
JAN = "2020-01-31"
MICRO = Q(1,1000000)


def pins():
    refs = index(rows(HERE/"inputs/kit.csv"),("path",))
    for (name,),item in refs.items():
        require(digest((ROOT/name).read_bytes())==item["sha256"],name)
    return len(refs)


def read_table(raw):
    return list(csv.DictReader(raw.decode("utf-8").splitlines()))


def january(model,bound,report,answer,ref):
    require(report["targets"]==(ROOT/PILOT/"decisions"/f"{model}_{JAN}"/"targets.csv").read_bytes(),model)
    targets = index(read_table(report["targets"]),("security_id",))
    holdings = index(read_table(bound.packet.files["holdings.csv"]),("security_id",))
    state, = read_table(bound.packet.files["state.csv"])
    require(targets.keys()==holdings.keys() and state["model"]==model and state["signal"]==JAN,model)
    marks = {r["security_id"]:r["source_symbol"] for r in rows(X/"r25/results/sol_1/output/marks.csv")
             if r["signal"]==JAN}
    archived = index([r for r in rows(PILOT/"full/orders.csv") if r["model"]==model and r["signal"]==JAN],
                     ("security_id",))
    cash = Q(state["settled_usd"])
    delta,unit = {},{}
    for (sid,),target in targets.items():
        held = holdings[sid,]
        require(target["model"]==held["model"]==model and target["signal"]==held["signal"]==JAN,sid)
        delta[sid] = int(target["target_shares"])-int(held["held_shares"])
        unit[sid] = Q(int(105*Q(held["mark_usd"])),100)*Q(10003,10000)
    buys = {s:n for s,n in delta.items() if n>0}
    total = sum(unit[s]*n for s,n in buys.items())
    require(0<cash<total,model,"archive reduced")
    def vector(funds):
        return {s:min(n,n*funds//total) for s,n in buys.items()}
    active = vector(cash)
    package = {s:n for s,n in {**delta,**active}.items() if n}
    require(package=={sid:int(r["signed_order"]) for (sid,),r in archived.items()},model,"orders")
    reserved = sum(unit[s]*n for s,n in active.items())
    # Полный перебор точек смены хотя бы одного целого количества
    points = sorted({total*i/n for n in buys.values() for i in range(n+1)})
    lo = max(t for t in points if t<=cash)
    hi = min(t for t in points if t>cash)
    require(vector(lo)==active==vector(hi-MICRO) and vector(lo-MICRO)!=active!=vector(hi),model,"ends")
    require(answer["lower_inclusive"] is True and answer["upper_inclusive"] is False,model)
    fields = dict(settled_usd=cash,required_full_cash_usd=total,cash_limited_reserve_usd=reserved,
                  lower_usd=lo,upper_usd=hi,next_increase_usd=hi-cash)
    require(all(Q(answer[k])==v==Q(ref[k]) for k,v in fields.items()),model,"interval")
    before,after = vector(lo-MICRO),vector(hi)
    lower = [s for s,n in active.items() if before[s]!=n]
    upper = [s for s,n in active.items() if after[s]!=n]
    require(tuple(lower)==answer["lower_security_ids"] and tuple(upper)==answer["upper_security_ids"],model)
    # Минимальное изменение кассы с точностью до миллионной доллара
    up = -((cash-hi)//MICRO)*MICRO
    down = ((cash-lo)//MICRO+1)*MICRO
    require(vector(cash+up-MICRO)==active==vector(cash-down+MICRO) and
            vector(cash+up)==after and vector(cash-down)==before,model)
    require(len(upper)==len(lower)==1 and reserved<=cash,model)
    u,d = upper[0],lower[0]
    return dict(model=model,signal=JAN,targets=len(targets),orders=len(package),
                cash_usd=text(cash),before_scaling_usd=text(total),reserve_usd=text(reserved),
                unused_usd=text(cash-reserved),lower_included_usd=str(lo),upper_excluded_usd=str(hi),
                min_decrease_usd=text(down),lost_symbol=marks[d],lost_from=active[d],lost_to=before[d],
                min_increase_usd=text(up),added_symbol=marks[u],added_from=active[u],added_to=after[u],
                status="ARCHIVE_TEST_ONLY",submission="STOP")


def run(out):
    n = pins()
    schedule = index(rows(X/"r29/inputs/slots.csv"),("model","path","signal"))
    steps = index(rows(X/"r32/results/astra/output/steps.csv"),("model","signal"))
    proof = index(rows(A/"certificates.csv"),("model",))
    intervals = index(rows(L/"cash_intervals.csv"),("model",))
    readiness = index(rows(A/"readiness.csv"),("model",))
    next_data = index(rows(X/"r34/inputs/next.csv"),("model",))
    require(len(proof)==len(intervals)==len(readiness)==len(next_data)==3,"books")
    results,stops = [],[]
    with tempfile.TemporaryDirectory() as work:
        for m in "HBM":
            slot = schedule[m,"nominal",JAN]
            packet = fixtures.samples.packet(ROOT,slot,"OWN")
            files = fixtures.recorded(ROOT,slot)
            answer = evidence.check(ROOT,slot,packet,files,Path(work))
            ctrl = steps[m,JAN]
            lock,target = ctrl["packet_lock_sha256"],ctrl["targets_sha256"]
            cash = feasibility.inspect(slot,packet,answer,lock_sha256=lock,targets_sha256=target)
            require(answer["status"]==cash["status"]=="PASS" and cash["submission"]=="STOP" and
                    proof[m,]["certificates"]=="4" and answer["authorization"]==cash["authorization"]=="NOT_GRANTED",m)
            for k in ("targets_sha256","packet_lock_sha256"):
                require(ctrl[k]==answer[k]==cash[k]==proof[m,][k]==intervals[m,][k],m,k)
            results.append(january(m,packet,answer,cash,intervals[m,]))
            changed = dict(answer,targets=answer["targets"]+b" ",targets_sha256=digest(answer["targets"]+b" "))
            refusal = feasibility.inspect(slot,packet,changed,lock_sha256=lock,targets_sha256=target)
            require(refusal["status"]=="STOP" and "targets" not in refusal,m,"replaced targets")
            s,_,bound = prepare(m)
            lock = next_data[m,]["packet_lock_sha256"]
            for label,response in (("MISSING",{}),("JANUARY",files)):
                report = evidence.check(ROOT,s,bound,response,Path(work))
                status = "UNKNOWN" if label=="MISSING" else "STOP"
                check = feasibility.inspect(s,bound,report,lock_sha256=lock,targets_sha256=None)
                require(s==schedule[m,"nominal",LAST] and check["status"]==report["status"]==status
                        and "targets" not in report and check["submission"]=="STOP"
                        and "lower_usd" not in check and check["authorization"]=="NOT_GRANTED",m,report["step"])
                if label=="MISSING":
                    require(ready_matches(readiness[m,],report,lock),m)
                stops.append(dict(model=m,signal=LAST,input_case=label,step=report["step"],evidence=status,
                                  consumer=check["status"],submission=check["submission"],authorization="NOT_GRANTED"))
    require(sum(r["targets"] for r in results)==58 and len(stops)==6,"coverage")
    emit(out/"cash.csv",results)
    emit(out/"february.csv",stops)
    print("MATCH",n,"pins, 12 certificates, 58 January targets, 3 cash intervals, 3 altered tables rejected, 6 February refusals")


def ready_matches(row,report,lock):
    return row["packet_lock_sha256"]==lock and row["issued"]=="False" and all(
        row[k]==report[k] for k in ("model","signal","status","step","reason","scope","authorization"))


if __name__=="__main__":
    run(Path(sys.argv[1]))
