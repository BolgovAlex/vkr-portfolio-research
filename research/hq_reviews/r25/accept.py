"""Штаб R24. Точная сверка общих рядов, крайних сценариев и денежных счетов"""
from collections import defaultdict
from fractions import Fraction as F
from itertools import product
from pathlib import Path
import argparse
import csv
import hashlib
import json
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
HQ = HERE.parent/"r24"
ROOT = HERE.parents[2]
SRC, TEAM = HQ/"inputs", HQ/"results"
PIN = json.loads((HERE/"inputs.json").read_text())
RATES = ("0","1","10","100","LIMIT")
MODES = ("FULL_CAP","FREE_CAP")
PAIRS = ("B-H","H-M","B-M")
BOOKS = "HBM"
FEE = F(3,10000)
CONTROLS = ("terra_a","terra_b/second_attempt","sol_1/output","sol_2/output","astra")


def check(ok,*context):
    if not ok:
        raise ValueError(context)


def git(*args):
    return subprocess.check_output(["git",*args],cwd=ROOT,text=True).strip()


def versions():
    base = PIN["assignment"]
    git("merge-base","--is-ancestor",PIN["integrated"],"HEAD")
    git("diff","--quiet",PIN["integrated"],"--",str(HQ))
    for role,info in PIN["trees"].items():
        rev,p = info["commit"],info["path"]
        git("merge-base","--is-ancestor",base,rev)
        git("merge-base","--is-ancestor",rev,PIN["integrated"])
        check(git("rev-parse",rev+":"+p)==info["tree"]==git("rev-parse","HEAD:"+p),role)
        check(git("rev-list","--reverse",base+".."+rev).splitlines()[0]==info["protocol"],role)
        check(len(git("ls-tree","-r","--name-only",rev,p).splitlines())==info["files"],role)
        git("diff","--quiet",base,rev,"--",".",":(exclude)"+p)


def rows(path):
    with path.open(encoding="utf-8",newline="") as src:
        items = list(csv.DictReader(src,strict=True))
    check(items and all(None not in x and None not in x.values() for x in items),path)
    return items


def write(path,data):
    with path.open("w",encoding="utf-8",newline="") as dest:
        writer = csv.DictWriter(dest,fieldnames=data[0],lineterminator="\n")
        writer.writeheader()
        writer.writerows(data)


def table(file,n,fields):
    data = rows(TEAM/file)
    result = {tuple(r[k] for k in fields.split()):r for r in data}
    check(len(result)==len(data)==n,file,"keys")
    return result


def compare(row,**expected):
    for col,value in expected.items():
        check((row[col] if isinstance(value,str) else F(row[col]))==value,col,value,row[col])


def pools():
    groups = {}
    accounts = {}
    equity = defaultdict(F)
    for r in rows(SRC/"positions.csv"):
        equity[r["execution"],r["model"]] += int(r["held"])*F(r["close_usd"])
    for r in rows(SRC/"accounts.csv"):
        key = r["execution"],r["model"]
        accounts[key] = {k:F(v) for k,v in r.items() if k.endswith("_usd")}
        accounts[key]["equity"] = equity[key]
        accounts[key]["signal"] = r["signal"]
    for r in rows(SRC/"orders.csv"):
        key = r["execution"],r["security_id"],r["side"]
        d = 1 if r["side"]=="BUY" else -1
        C,L = F(r["close_usd"]),F(r["limit_usd"])
        _,_,_,Q = groups.setdefault(key,(d,C,L,dict.fromkeys(BOOKS,0)))
        check(groups[key][:3]==(d,C,L) and not Q[r["model"]] and d*(L-C)>=0,key)
        Q[r["model"]] = int(r["qty"])
    check(len(groups)==32 and len(accounts)==6,"input grid")
    return groups,accounts


def cap(group,radius):
    d,c,l,_ = group
    return d*(l-c) if radius=="LIMIT" else min(d*(l-c),c*int(radius)/10000)


def fill(group,qty,k,t,u):
    d,c,_,Q = group
    check(0<=t<=k<=max(Q.values()) and u>=0,k,t)
    q = min(k,qty)
    p = max(q-t,0)*u
    g = q*c+d*p
    return q,p,g,FEE*g


def local(group,rate,mode,weights):
    # После сведения к ступеням достаточно вершин разбиения по количествам книг
    Q = group[3]
    points = {0,*Q.values()}
    u = cap(group,rate)
    values = []
    for k in ([max(points)] if mode=="FULL_CAP" else points):
        for t in points:
            if t<=k:
                values.append(sum(a*(p+fee) for m,a in weights.items()
                                  for q,p,gross,fee in [fill(group,Q[m],k,t,u)]))
    return min(values),max(values)


def account(a,fills):
    cash = a["signal_cash_usd"]
    pending,walk,fees,equity = 0,0,0,a["equity"]
    for (d,c),(q,p,g,f) in fills:
        equity += d*q*c
        walk += p
        fees += f
        if d==1:
            cash -= g+f
        else:
            pending += g-f
    check(cash>=0 and cash>=a["signal_cash_usd"]-a["reserved_usd"],"funding")
    cash += a["payment_after_trades_usd"]
    rights = a["closing_rights_usd"]
    nav = cash+pending+equity+rights
    check(nav==a["archive_nav_usd"]+a["archive_fee_usd"]-walk-fees,"NAV")
    return dict(cash_usd=cash,pending_usd=pending,equity_usd=equity,rights_usd=rights,
                walk_usd=walk,fee_usd=fees,nav_usd=nav,return_bp=10000*(nav/a["signal_nav_usd"]-1))


def evidence(groups,accounts):
    ctx = "execution pair radius mode"
    ctrl = table("astra/controls.csv",670,"execution security_id side model radius mode")
    checks = table("astra/control_accounts.csv",60,"execution radius mode model")
    ledger = table("sol_2/output/ledger.csv",60,"execution radius mode model")
    pools_a = table("terra_a/pools.csv",32,"execution security_id side")
    shared = table("astra/bounds.csv",60,ctx)
    separate = table("terra_b/second_attempt/independent.csv",60,ctx)
    costs = table("terra_b/second_attempt/costs.csv",60,"execution radius mode model")
    pieces = table("sol_1/output/local.csv",960,"execution security_id side pair radius mode")
    states = table("astra/accounts.csv",360,ctx+" edge model")
    orders = table("astra/witness_fills.csv",5760,ctx+" edge security_id side model")
    witness = table("astra/witnesses.csv",1920,ctx+" edge security_id side")
    ties = table("astra/zero.csv",486,ctx+" security_id side")
    limits = table("astra/thresholds.csv",24,"execution pair mode series")
    verified,zeros = [],0
    for day,rate,mode in product(sorted({k[0] for k in groups}),RATES,MODES):
        subset = {k:g for k,g in groups.items() if k[0]==day}
        books = {m:accounts[day,m] for m in BOOKS}
        def scale(m):
            return 10000/books[m]["signal_nav_usd"]
        def base(m):
            a = books[m]
            return scale(m)*(a["archive_nav_usd"]+a["archive_fee_usd"])
        for m,a in books.items():
            batch = []
            for key,group in subset.items():
                d,c,l,Q = group
                N = max(Q.values())
                compare(pools_a[key],N=N,C=c,L=l,q_H=Q["H"],q_M=Q["M"],q_B=Q["B"],status="OK")
                k = N if mode=="FULL_CAP" else N//2
                trade = fill(group,Q[m],k,k//2,cap(group,rate))
                batch.append(((d,c),trade))
                if Q[m]:
                    q,p,g,f = trade
                    compare(ctrl[key+(m,rate,mode)],qty=Q[m],capacity=k,filled=q,walk_usd=p,gross_usd=g,fee_usd=f)
            j = day,rate,mode,m
            result = account(a,batch)
            compare(checks[j],**result)
            compare(ledger[j],status="PASS",closing_cash_usd=result["cash_usd"],sales_pending_usd=result["pending_usd"],
                    closing_equity_usd=result["equity_usd"],walk_usd=result["walk_usd"],fee_usd=result["fee_usd"],
                    nav_usd=result["nav_usd"],nav_from_archive_usd=result["nav_usd"],nav_from_positions_usd=result["nav_usd"])
            lo,hi = map(sum,zip(*(local(g,rate,mode,{m:1}) for g in subset.values())))
            compare(costs[j],total_min=lo,total_max=hi)
        for pair in PAIRS:
            x,y = pair.split("-")
            j = day,pair,rate,mode
            baseline = base(x)-base(y)
            old = scale(x)*books[x]["archive_nav_usd"]-scale(y)*books[y]["archive_nav_usd"]
            common = [baseline,baseline]
            bounds = []
            for key,g in subset.items():
                edges = local(g,rate,mode,{x:-scale(x),y:scale(y)})
                compare(pieces[key+(pair,rate,mode)],lower_bp=edges[0],upper_bp=edges[1])
                for i,v in enumerate(edges):
                    common[i] += v
            for i,edge in enumerate(("LO","HI")):
                bounds.append(baseline-scale(x)*F(costs[day,rate,mode,x][("total_max","total_min")[i]])+
                              scale(y)*F(costs[day,rate,mode,y][("total_min","total_max")[i]]))
            compare(separate[j],archive_difference_bps=old,lower_bps=bounds[0],upper_bps=bounds[1])
            delta = bounds[1]-bounds[0]-common[1]+common[0]
            check(bounds[0]<=common[0]<=common[1]<=bounds[1],j)
            crossing = common[0]<=0<=common[1]
            compare(shared[j],archive_bp=old,common_lo_bp=common[0],common_hi_bp=common[1],
                    independent_lo_bp=bounds[0],independent_hi_bp=bounds[1],narrowing_bp=delta,
                    common_zero_attained="YES" if crossing else "NO")
            for edge,target in [("LO",common[0]),("HI",common[1])]+([("ZERO",0)] if crossing else []):
                trades = defaultdict(list)
                for key,g in subset.items():
                    d,c,l,Q = g
                    idx = j+(edge,)+key[1:]
                    r = ties.pop(j+key[1:]) if edge=="ZERO" else witness[idx]
                    k,u = int(r["capacity"]),cap(g,rate)
                    check(mode!="FULL_CAP" or k==max(Q.values()),idx)
                    compare(r,close_usd=c,tail_price_usd=c+d*u)
                    if edge=="ZERO":
                        w = F(r["weight_hi"])
                        check(0<=w<=1,idx)
                        t1,t2 = int(r["t_lo"]),int(r["t_hi"])
                    else:
                        w,t1,t2 = 0,int(r["at_close"]),0
                    for m,qty in Q.items():
                        one,two = fill(g,qty,k,t1,u),fill(g,qty,k,t2,u)
                        trade = tuple(a+(b-a)*w for a,b in zip(one,two))
                        if edge!="ZERO":
                            q,p,gross,fee = trade
                            compare(orders[idx+(m,)],qty=qty,filled=q,walk_usd=p,gross_usd=gross,fee_usd=fee)
                        trades[m].append(((d,c),trade))
                outcome = {m:account(books[m],trades[m]) for m in BOOKS}
                if edge!="ZERO":
                    for m in BOOKS:
                        compare(states[j+(edge,m)],**outcome[m])
                else:
                    zeros += 1
                check(outcome[x]["return_bp"]-outcome[y]["return_bp"]==target,j,edge)
            verified.append(dict(signal=books[x]["signal"],execution=day,pair=pair,radius=rate,mode=mode,
                                 archive_bp=old,common_lo=common[0],common_hi=common[1],
                                 separate_lo=bounds[0],separate_hi=bounds[1],narrowing_bp=delta,
                                 common_strict=int(not crossing),separate_strict=int(not bounds[0]<=0<=bounds[1])))
    check(not ties and zeros==33,"ties")
    first = []
    for (day,pair,mode,series),row in sorted(limits.items()):
        group = [r for r in verified if (r["execution"],r["pair"],r["mode"])==(day,pair,mode)]
        name = "common" if series=="common" else "separate"
        check([r["radius"] for r in group]==list(RATES),day,pair)
        loss = next(r["radius"] for r in group if not r[name+"_strict"])
        reverse = next(r["radius"] for r in group if min(r[k]*r["archive_bp"] for k in (name+"_lo",name+"_hi"))<0)
        compare(row,first_loss=loss,first_opposite=reverse)
        first.append(dict(execution=day,pair=pair,mode=mode,series=series,first_loss=loss,first_opposite=reverse))
    return verified,first


def run(folder):
    versions()
    digests = {hashlib.sha256((TEAM/name/"controls.csv").read_bytes()).hexdigest() for name in CONTROLS}
    check(len(digests)==1,"controls")
    data,first = evidence(*pools())
    folder.mkdir()
    write(folder/"intervals.csv",data)
    write(folder/"first.csv",first)
    print("PASS 5 x 670 controls",digests.pop())
    print("PASS 60 ledger checks, 960 local bounds, 120 edges, 5760 fills, 360 balances, 33 exact ties")


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        dest = args.out or Path(tmp)/"report"
        run(dest)
        if not args.out:
            for path in dest.iterdir():
                check(path.read_bytes()==(HERE/path.name).read_bytes(),path.name)
