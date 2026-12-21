"""R23. Сверка четырех расчетов по ключу, от снимка до счета и сравнения задержек"""
from collections import Counter, defaultdict
from fractions import Fraction as F
from hashlib import sha256
from pathlib import Path
import argparse
import csv
import json
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
HQ = HERE.parent / "r23"
ROOT = HERE.parents[2]
RESULTS = HQ / "results"
FEE = F(3, 10000)
DELAYS = (0, 100, 1000)
BASE = json.loads((HERE/"inputs.json").read_text())
FILLS = ("sol_1/output", "sol_2/output", "terra_b/second_attempt", "astra")


def check(ok, *info):
    if not ok:
        raise ValueError(info)


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()


def versions():
    base = BASE["assignment"]
    git("merge-base","--is-ancestor",BASE["integrated"],"HEAD")
    git("diff","--quiet",BASE["integrated"],"--",str(HQ))
    for role, pin in BASE["trees"].items():
        rev, folder = pin["commit"], pin["path"]
        git("merge-base","--is-ancestor",base,rev)
        git("merge-base","--is-ancestor",rev,BASE["integrated"])
        check(git("rev-parse",rev+":"+folder) == pin["tree"] == git("rev-parse","HEAD:"+folder), role)
        check(git("rev-list","--reverse",base+".."+rev).splitlines()[0] == pin["protocol"],role)
        check(len(git("ls-tree","-r","--name-only",rev,folder).splitlines()) == pin["files"],role)
        git("diff","--quiet",base,rev,"--",".",":(exclude)"+folder)


def read(path):
    with path.open(encoding="utf-8",newline="") as src:
        data = list(csv.DictReader(src,strict=True))
    check(data and all(None not in x and None not in x.values() for x in data), path)
    return data


def write(path, data):
    with path.open("w",encoding="utf-8",newline="") as out:
        writer = csv.DictWriter(out, fieldnames=data[0],lineterminator="\n")
        writer.writeheader()
        writer.writerows(data)


def index(rows, *columns):
    result = {}
    for row in rows:
        key = tuple(row[c] for c in columns)
        check(key not in result, "duplicate",key)
        result[key] = row
    return result


def compare(row, key, **want):
    for name,value in want.items():
        field = row[name]
        got = field if isinstance(value,str) else F(field)
        check(got == value, key, name, got, value)


def inputs(folder):
    orders, states = [], {}
    for receipt in read(HQ/"kit.csv"):
        symbol = receipt["symbol"]
        root = folder/symbol
        for file in ("snapshots.jsonl","orders.csv"):
            path = root/file
            check(sha256(path.read_bytes()).hexdigest() == receipt[path.stem+"_sha256"],path)
        for line in (root/"snapshots.jsonl").read_text().splitlines():
            s = json.loads(line)
            key = symbol,s["bound_ns"]
            check(s["symbol"] == symbol and s["status"]=="OK" and key not in states,key)
            check(s["time_ps"] < s["bound_ns"]*1000 == s["time_ps"]+s["age_ps"],key)
            states[key] = s
        orders.extend(read(root/"orders.csv"))
    check(len(states)==108 and len(orders)==2592,"grid")
    return index(orders,"case_id"),states


def execution(order, first, arrival):
    side = order["side"]
    key = order["case_id"]
    d, levels = (1,"asks") if side=="BUY" else (-1,"bids")
    Q, limit = int(order["shares"]),int(order["limit_1e4"])
    def mid(s):
        return F(s["asks"][0][0]+s["bids"][0][0],20000)
    M0, Ma = mid(first),mid(arrival)
    ladder = arrival[levels]
    best = F(ladder[0][0],10000)
    eligible = [(p,n) for p,n in ladder if d*(p-limit)<=0]
    q = min(Q,sum(n for _,n in eligible))
    truncated = q<Q and d*(ladder[-1][0]-limit)<0
    status = "UNKNOWN" if truncated else "FULL" if q==Q else "PARTIAL" if q else "REJECT"
    reason = "DEPTH" if truncated else ""
    top = min(Q,eligible[0][1]) if eligible else 0
    # Суммируем наценки на хвост объема после каждого разрыва цены
    extra, consumed = F(0),0
    for (p,n),(next_p,_) in zip(eligible,eligible[1:]):
        consumed += n
        extra += F(max(q-consumed,0)*d*(next_p-p),10000)
    gross = q*best + d*extra
    fee = gross*FEE
    movement, spread = d*q*(Ma-M0),d*q*(best-Ma)
    slip = spread+extra
    amount = movement+slip
    bp = 10000*slip/(q*Ma) if q else ""
    cap = slip + (Q-q)*d*(F(limit,10000)-Ma) if truncated else slip
    upper = Q if truncated else q
    lo10 = int(q>0 and bp>10)
    hi10 = int(upper>0 and cap*10000>10*upper*Ma)
    fill = dict(case_id=key,status=status,visible_shares=q,unfilled_visible=Q-q,
                gross_usd=gross,fee_usd=fee,vwap_usd=gross/q if q else "",reason=reason)
    costs = dict(status=status,reason=reason,scope="VISIBLE_ONLY" if truncated else "COMPLETE",
                 visible_shares=q,unfilled_visible=Q-q,movement_usd=movement,spread_usd=spread,
                 depth_usd=extra,pre_fee_usd=amount,fee_usd=fee,total_usd=amount+fee,
                 slippage_bps_arrival=bp,depth_bps_arrival=10000*extra/(q*Ma) if q else "")
    for name in ("movement","spread","depth","fee","total"):
        costs[name+"_bps_signal"] = 10000*costs[name+"_usd"]/(q*M0) if q else ""
    initial = Q if d==-1 else 0
    reserve = F(limit*Q,10000)*(1+FEE) if d==1 else 0
    start = dict(status=status,reason=reason,side=side,requested_shares=Q,mark_usd=Ma,
                 initial_shares=initial,initial_settled_usd=reserve,initial_reserved_usd=reserve,
                 initial_nav_usd=reserve+initial*Ma)
    settled = reserve-gross-fee if d==1 else 0
    pending = gross-fee if d==-1 else 0
    nav = settled+pending+(initial+d*q)*Ma
    finish = dict(final_shares=initial+d*q,final_settled_usd=settled,final_unsettled_usd=pending,
                  released_reserve_usd=settled,final_nav_usd=nav,nav_change_usd=-slip-fee,
                  mark_effect_usd=-slip,fee_usd=fee)
    check(nav-start["initial_nav_usd"]==-slip-fee and settled>=0 and extra>=0,key)
    fact = dict(status=status,reason=reason,q_lo=q,q_hi=upper,usd=slip if q else "",bp=bp,
                certain10=lo10,possible10=hi10,l1_status="FULL" if top==Q else "PARTIAL" if top else "REJECT")
    return fill,costs,start,finish,fact,top


def cases(folder):
    orders, states = inputs(folder)
    def table(path):
        result = index(read(RESULTS/path),"case_id")
        check(result.keys()==orders.keys(),path,"case_id set")
        return result
    runs = [table(f+"/fills.csv") for f in FILLS]
    cost = table("terra_b/second_attempt/costs.csv")
    account = table("sol_2/output/ledger.csv")
    visible = index(read(RESULTS/"sol_2/output/visible_ledger.csv"),"case_id")
    coverage = table("terra_a/coverage.csv")
    detail = table("astra/cases.csv")
    groups = defaultdict(dict)
    normalized = []
    unknown = set()
    for k,o in sorted(orders.items()):
        symbol,ms = o["symbol"],int(o["delay_ms"])
        a,b = int(o["signal_ns"]),int(o["arrival_ns"])
        src,arr = states[symbol,a],states[symbol,b]
        fields = dict(symbol=symbol,order_id=o["order_id"],delay_ms=ms,
                      signal_row=src["row"],arrival_row=arr["row"],
                      signal_age_ps=src["age_ps"],arrival_age_ps=arr["age_ps"])
        compare(coverage[k],k,**fields,status="OK",reason="",signal_bound_ns=a,arrival_bound_ns=b)
        fill,costs,start,end,fact,top = execution(o,src,arr)
        for role,run in zip(FILLS,runs):
            check(list(fill)==list(run[k]),role,k)
            compare(run[k],(role,k),**fill)
        normalized.append(fill)
        compare(detail[k],k,**fields,**fact,signal_ns=a,arrival_ns=b,side=o["side"],
                shares=int(o["shares"]),offset_bp=int(o["offset_bp"]))
        compare(cost[k],k,**costs)
        if fact["status"]=="UNKNOWN":
            unknown.add(k)
            compare(account[k],k,**start,basis="UNRESOLVED",**dict.fromkeys(end,""))
            compare(visible[k],k,**start,basis="VISIBLE_ONLY",**end)
        else:
            compare(account[k],k,**start,basis="FINAL",**end)
        series = groups[o["order_id"]]
        check(ms not in series,k)
        series[ms] = dict(**fact,Q=int(o["shares"]),extra=costs["depth_usd"],top=top,symbol=symbol)
    check(unknown==visible.keys() and len(groups)==864,"visible or orders")
    check(all(set(x)==set(DELAYS) for x in groups.values()), "delays")
    return groups,normalized


def summaries(groups):
    astra = index(read(RESULTS/"astra/common.csv"),"symbol","shares","delay_ms")
    sol = index(read(RESULTS/"sol_1/output/depth_summary.csv"),"axis","group")
    summary = []
    def pct(vals,p):
        return sorted(vals)[(len(vals)*p+99)//100-1]
    for ms in DELAYS:
        for symbol in ("ALL","AMZN","INTC","MSFT"):
            rows = [g[ms] for g in groups.values() if symbol in ("ALL",g[ms]["symbol"])]
            total = sum(r["Q"] for r in rows)
            lo,hi,top = (sum(r[f] for r in rows) for f in ("q_lo","q_hi","top"))
            counts = Counter(r["status"] for r in rows)
            hits = [r for r in rows if r["q_lo"]]
            exact = [r for r in hits if r["status"]!="UNKNOWN"]
            extra = sum(r["extra"] for r in hits)
            check(all((r["extra"]>0)==(r["q_lo"]>r["top"]) for r in hits),ms,symbol)
            fields = dict(n=len(rows),full=counts["FULL"],partial=counts["PARTIAL"],
                          reject=counts["REJECT"],unknown=counts["UNKNOWN"],
                          fill_lo=F(lo,total),fill_hi=F(hi,total),l1_fill_lo=F(top,total),
                          more_visible=sum(r["extra"]>0 for r in hits),
                          n_exact_positive=len(exact),over10=sum(r["bp"]>10 for r in exact),
                          above10_lo=sum(r["certain10"] for r in rows),
                          above10_hi=sum(r["possible10"] for r in rows))
            for col in ("bp","usd"):
                for p in (50,95):
                    fields[f"{col}_p{p}"] = pct([r[col] for r in exact],p)
            compare(astra[symbol,"ALL",str(ms)],symbol,**fields)
            if symbol=="ALL":
                compare(sol["DELAY_MS",str(ms)],ms,requested_shares=total,visible_shares_lower=lo,
                        filled_shares_upper=hi,more_than_one_level=fields["more_visible"],
                        mean_depth_cost_visible_usd=extra/len(hits))
            summary.append(dict(symbol=symbol,delay_ms=ms,requested=total,top_shares=top,
                                visible_shares=lo,max_shares=hi,**fields,mean_visible_depth_usd=extra/len(hits)))
    pairs = index(read(RESULTS/"astra/pairs.csv"),"symbol","shares","from_ms","to_ms","cohort")
    exact = [g for g in groups.values() if all(x["status"]!="UNKNOWN" for x in g.values())]
    positive = [g for g in exact if all(x["q_lo"]>0 for x in g.values())]
    rows = []
    for a,b in ((0,100),(0,1000),(100,1000)):
        def diff(g):
            return g[b]["q_lo"]-g[a]["q_lo"]
        n = sum(g[a]["Q"] for g in groups.values())
        denom = sum(g[a]["Q"] for g in exact)
        delta = sum(map(diff,exact))
        lo = sum(g[b]["q_lo"]-g[a]["q_hi"] for g in groups.values())
        hi = sum(g[b]["q_hi"]-g[a]["q_lo"] for g in groups.values())
        bp = [g[b]["bp"]-g[a]["bp"] for g in positive]
        fields = dict(n=len(exact),fewer_exact=sum(diff(g)<0 for g in exact),
                      more_exact=sum(diff(g)>0 for g in exact),fill_delta_exact=F(delta,denom))
        key = ("ALL","ALL",str(a),str(b))
        compare(pairs[key+("three_exact",)],key,**fields)
        compare(pairs[key+("pair",)],key,n=len(groups),fill_delta_lo=F(lo,n),fill_delta_hi=F(hi,n))
        compare(pairs[key+("three_positive",)],key,n=len(bp),delta_bp_p95=pct(bp,95))
        rows.append(dict(from_ms=a,to_ms=b,all_orders=len(groups),all_shares=n,
                         delta_lo=F(lo,n),delta_hi=F(hi,n),exact_orders=len(exact),exact_shares=denom,
                         delta_shares=delta,exact_change=F(delta,denom),fewer=fields["fewer_exact"],
                         more=fields["more_exact"],positive_orders=len(bp),delta_bp_p95=pct(bp,95)))
    return summary,rows


def report(folder,out):
    versions()
    groups,rows = cases(folder)
    summary,pairs = summaries(groups)
    with tempfile.TemporaryDirectory() as tmp:
        norm = Path(tmp)/"fills.csv"
        write(norm,rows)
        exact = sha256(norm.read_bytes()).hexdigest()
    receipt = [dict(path=f+"/fills.csv",rows=len(rows),
                    sha256=sha256((RESULTS/f/"fills.csv").read_bytes()).hexdigest(),
                    normalized_sha256=exact) for f in FILLS]
    out.mkdir()
    for name,data in (("matching",receipt),("depth",summary),("delay",pairs)):
        write(out/(name+".csv"),data)


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input",type=Path)
    parser.add_argument("--out",type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as work:
        root = args.out or Path(work)/"out"
        report(args.input,root)
        if not args.out:
            for file in root.iterdir():
                check(file.read_bytes()==(HERE/file.name).read_bytes(),file.name)
    print("PASS R23: 4 x 2592 rows, 108 snapshots, costs, accounts, depth and paired delays")
