"""Independent, read-only S05-H3 reviewer. Run with BASE and HQ13 directories.
Uses only the S04 development archive. No trading engine, network or resampling RNG.
"""
import csv
from collections import defaultdict, Counter
from fractions import Fraction as Q
import hashlib
import io
import json
import math
from pathlib import Path
import sys
import pyarrow.parquet as pq

if not __debug__:
    raise RuntimeError("run without -O")
base, hq = map(Path, sys.argv[1:])
def pin(path, digest, blob=None):
    raw = path.read_bytes()
    assert hashlib.sha256(raw).hexdigest()==digest, path
    if blob:
        assert hashlib.sha1(b"blob %d\0"%len(raw)+raw).hexdigest()==blob, path
    return raw

def csv_rows(raw):
    return list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))
def tables(raw):
    for batch in pq.ParquetFile(io.BytesIO(raw)).iter_batches():
        yield from batch.to_pylist()
def key(r):
    return str(r["signal_date"])[:10], r["security_id"]
def date(r,k):
    return str(r[k])[:10]
def fmt(x):
    return f"{float(x):.12f}"
def avg(xs):
    return sum(xs,Q())/len(xs)

meta=json.loads(pin(hq/"s05_inputs.json","09de5e5b4501426e686d86ff3bfdc35be35977edfe4266943d1ac7c4aa213934"))
assert meta["revision"]=="f434111fe22c259a61ba0f2f3e01042a452af96c"
buf=[pin(base/r["path"],r["sha256"],r["blob"]) for r in meta["inputs"]]
daily=pin(base/"research/data_foundation/s04/development_daily_paths.parquet",
          "e997e112023fa8bd402d964c39ed833775eb96c6ddcc4ff3c346d2526169574c","9307db21631ce127a24d6d3c1da91cecb9a34b67")
marks=pin(base/"research/stage_close/s04_causal/nominal_signal_marks.parquet",
          "262b3d0b4e4c7d841e4f290315a5fff1f7e18a58cb87854d17dd4f9efa772e4e","101fbe5029ee4483f62b74bd9ef2f88ce92f6989")
claims=csv_rows(pin(hq/"dividends_8.csv","2d92ed497d62676a3a63e7e5a35174e51ab8c0961e4c6eca349d3854976aed32"))
b1={(d["signal"],d["security_id"]):d for d in claims}
assert len(claims)==len(b1)==8 and sum(d["exit"]==d["scheduled_pay"] for d in claims)==3
assert Counter((x["ticker"],Q(x["amount_usd"])) for x in claims)==Counter({
    ("T",Q("0.52")):3, ("O",Q("0.235")):2, ("MRK",Q("0.61")):1, ("MRK",Q("0.65")):2})
def js(i):
    return json.loads(buf[i],parse_float=Q)["signals"]
ranks=js(8)|js(9)|js(10)
fcast={}
years=[]
for i in [0,1]:
    batch=js(i)
    years.append(sorted(batch))
    for day,params in batch.items():
        assert params["last_train_exit"]<day and params["ids"]==ranks[day]["ids"]
        assert len(set(params["ids"]))==len(params["ids"])==16
        for n,sec in enumerate(params["ids"]):
            fcast[day,sec]=tuple(params["forecasts"][kind][n][0] for kind in ("history","boosted_market"))
assert len(fcast)==384 and list(map(len,years))==[12,12] and years[1].pop()=="2021-11-30"
def grouped(rows,keys):
    out=defaultdict(list)
    for r in rows:
        k=key(r)
        if k in keys:
            out[k].append(r)
    return out
def unique(rows,keys):
    g=grouped(rows,keys)
    assert set(g)==set(keys) and all(len(v)==1 for v in g.values())
    return {k:v[0] for k,v in g.items()}
panel=unique(tables(buf[2]),fcast)
payload="".join(",".join([*k,panel[k]["outcome_status"]])+"\n" for k in sorted(panel))
assert hashlib.sha256(payload.encode()).hexdigest()==meta["status_sha256"]
event=unique(tables(buf[3]),b1)
fixed=grouped(tables(buf[4]),b1)
path=grouped(tables(daily),b1)
nom=unique(tables(marks),b1)
gap_floor={}
def check_gap(k,x):
    r=b1[k]
    assert (r["signal"],r["security_id"])==k==key(x)
    e=event[k]
    s=r["ticker"]
    t=r["ex_date"]
    assert e["event_type"]=="dividends" and e["source_symbol"]==s and date(e,"date")==t
    assert e["cash_failure"] and not e["basis_failure"] and e["split_ratio"]==1 and e["cash_usd"]==0
    assert x["blocked_events"]==1 and x["unpriced_days"]==0 and x["cash_per_entry_unit"]==0
    assert x["units_at_exit"]==x["initial_share_factor"]==1 and x["gross_holder_return_before_costs"] is None
    assert k[0]<date(x,"entry")==r["entry"]<t<=date(x,"end")==r["exit"]<=r["scheduled_pay"]
    dp=sorted(path[k],key=lambda p:p["date"])
    assert len(set(p["date"] for p in dp))==int(x["windows"])==len(dp)
    for p in dp:
        assert not p["basis_failure"] and p["share_factor_from_anchor"]==1
    assert [date(p,"date") for p in dp if p["cash_failure"]]==[t]
    for p,u,a in [(dp[0],"entry","entry_close_usd"),(dp[-1],"exit","exit_close_usd")]:
        assert date(p,"date")==r[u] and x[a]==p["nominal_close_candidate_usd"]
    scale=nom[k]["provider_to_nominal_scale"]
    assert nom[k]["source_symbol"]==s and nom[k]["nominal_mark_admitted"]
    assert abs(scale-{"T":1.324,"O":1.032,"MRK":1.048}[s])<1e-6
    terms=[]
    for p in fixed.get(k,[]):
        assert date(p,"date")==t and p["source_symbol"]==s and not p["cash_failure"] and not p["basis_failure"]
        a=Q(str(p["cash_usd"]))
        pay=date(p,"payable_on")
        assert any(z["source_symbol"]==s and z["event_date"]==t and z["pay_date"]==pay
                   and Q(z["amount_or_ratio"])==a for z in csv_rows(buf[5]))
        terms.append(("corrections",a,pay))
    for i,tag in [(6,"R2"),(7,"R3")]:
        for p in csv_rows(buf[i]):
            if (p["security_id"],p["date"])==(k[1],t):
                assert p["symbol"]==s
                terms.append((tag,Q(p["amount_usd"]),p["pay_date"]))
    assert terms==[(r["layer"],Q(r["amount_usd"]),r["scheduled_pay"])]
    # Nominal per incoming share. The price scale does not multiply this amount.
    y0=Q(x["exit_close_usd"])/Q(x["entry_close_usd"])-1
    y1=y0+terms[0][1]/Q(x["entry_close_usd"])
    h,b=fcast[k]
    gap_floor[k]=y0-max(h,b)
    assert gap_floor[k]>0 and y1>y0
    assert loss(y1,b)-loss(y1,h)==loss(y0,b)-loss(y0,h)==(h-b)/20
    print(k[0],s,"floor_margin_bp",fmt(10000*gap_floor[k]),"y1",fmt(y1),"delta_bp",fmt(500*(h-b)))
    return y1
def loss(y,x):
    return max(y-x,19*(x-y))/20
observed={}
alternative={}
err=Q()
for k,x in sorted(panel.items()):
    status=x["outcome_status"]
    if k[0]=="2021-11-30":
        assert status=="censored_at_development_end"
        continue
    if k in b1:
        assert status=="holder_event_incomplete"
        y=check_gap(k,x)
    else:
        assert status=="complete_conditional_holder_path"
        y=Q(x["gross_holder_return_before_costs"])
        old=(Q(x["exit_close_usd"])*Q(x["units_at_exit"])+Q(x["cash_per_entry_unit"]))/Q(x["entry_close_usd"])-1
        err=max(err,abs(y-old))
        observed[k]=y
    alternative[k]=y
assert err<Q(1,10**12) and len(observed)==360 and len(alternative)==368 and len(gap_floor)==8
print("minimum margin bp",fmt(10000*min(gap_floor.values())),"max reconstruction error",float(err))

# Each fault is injected into an in-memory copy after all file hashes passed.
t=("2020-09-30","CUSIP.00206R102")
def reject(obj,field,fault):
    old=obj[field]
    try:
        obj[field]=fault
        try:
            check_gap(t,panel[t])
        except AssertionError:
            return
        raise RuntimeError("fault accepted: "+field)
    finally:
        obj[field]=old
reject(b1[t],"security_id","CUSIP.58933Y105")
reject(b1[t],"amount_usd","0.68848")
reject(b1[t],"scheduled_pay","2020-11-03")
reject(b1[t],"ex_date",b1[t]["entry"])
reject(panel[t],"cash_per_entry_unit",0.52)
reject(path[t][1],"share_factor_from_anchor",1.324)
reject(nom[t],"provider_to_nominal_scale",1.0)
reject(event[t],"cash_usd",0.52)
print("eight negative controls rejected")

# Exact empirical distribution by convolution of sums of paired calendar blocks.
def dist(xs):
    n=len(xs)
    count=Counter({0:1})
    for s in range(0,n,3):
        length=min(n-s,3)
        terms=Counter(sum((xs+xs)[j:j+length]) for j in range(n))
        result=Counter()
        for v1,c1 in count.items():
            for v2,c2 in terms.items():
                result[v1+v2]+=c1*c2
        count=result
    assert sum(count.values())==n**4
    return count
def quant(a,b):
    # Integer bisection. Count pairs <= target by monotone two-pointer sweep.
    sa=list(sorted(a.items()))
    sb=list(sorted(b.items()))
    nt=sum(a.values())*sum(b.values())
    def le(x):
        i=len(sb)-1
        m=sum(b.values())
        c=0
        for y,w in sa:
            while i>=0 and sb[i][0]+y>x:
                m-=sb[i][1]
                i-=1
            if m==0:
                break
            c+=w*m
        return c
    out=[]
    for q in (1,39):
        rank=(nt*q+39)//40
        l=min(a)+min(b)
        r=max(a)+max(b)
        while l<r:
            mid=(l+r)//2
            if le(mid)>=rank:
                r=mid
            else:
                l=mid+1
        assert le(l-1)<rank<=le(l)
        out.append(l)
    return out

for name,rows in [("primary",observed),("conditional",alternative)]:
    by_day=defaultdict(list)
    for k,y in rows.items():
        by_day[k[0]].append(tuple(10000*loss(y,v) for v in fcast[k]))
    tab={d:[avg(t) for t in zip(*v)] for d,v in by_day.items()}
    contrast={d:b-h for d,(h,b) in tab.items()}
    scale=math.lcm(*(x.denominator for x in contrast.values()))
    ds=[dist([int(contrast[d]*scale) for d in year]) for year in years]
    for label,dates,a,b in [("M04",years[0],ds[0],{0:1}),("2021",years[1],ds[1],{0:1}),("all",years[0]+years[1],*ds)]:
        n=len(dates)
        p0,p1=[avg([tab[d][j] for d in dates]) for j in (0,1)]
        qs=[Q(x,scale*n) for x in quant(a,b)]
        print(name,label,sum(len(by_day[d]) for d in dates),"history",fmt(p0),"boost",fmt(p1),
              "delta",fmt(p1-p0),"interval",*map(fmt,qs),"exact",p1-p0,*qs)
        if label=="all":
            impact=[]
            for yr in years:
                for j in range(len(yr)-2):
                    impact.append(avg([contrast[d] for d in dates if d not in yr[j:j+3]]))
            print(name,"delete pooled",len(impact),fmt(min(impact)),fmt(max(impact)))
