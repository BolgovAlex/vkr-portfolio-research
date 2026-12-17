"""Paired forecast loss on the frozen supported S04 rows, not a portfolio backtest."""
from bisect import bisect_right
from decimal import Decimal as D, localcontext
from fractions import Fraction as Q
from hashlib import sha256
from itertools import product
from math import lcm
from pathlib import Path
import io
import runpy
import sys
import pyarrow.parquet as pq

HERE = Path(__file__).resolve().parent
key_file = HERE / "s05_keys.py"
if sha256(key_file.read_bytes()).hexdigest() != "fc6c2a7bbc021155e7d0e6b7fcbdb31efed3d4cde7305b88b93db7a2cc1b6714":
    raise ValueError("coverage code")
api = runpy.run_path(str(key_file))
check = api["check"]
levels = [Q(1,20), Q(1,2), Q(19,20)]


def mean(v):
    return sum(v, Q(0)) / len(v)


def loss(a, x, y):
    return (a-int(y<x))*(y-x)


def usdless(x):
    with localcontext() as ctx:
        ctx.prec = 48
        return format(10000*D(x.numerator)/D(x.denominator), ".8f")


def bootstrap(values):
    n = len(values)
    check(n in (11,12), "calendar")
    parts = [[sum(values[(start+j)%n] for j in range(width)) for start in range(n)]
             for width in (3,3,3,n-9)]
    return sorted(map(sum, product(*parts)))


def ranks(x):
    return [(len(x)*p+39)//40-1 for p in (1,39)]


def kth_pair(x, y, k):
    lo, hi = x[0]+y[0], x[-1]+y[-1]
    while lo < hi:
        mid = (lo+hi)//2
        if sum(bisect_right(y, mid-a) for a in x) >= k:
            hi = mid
        else:
            lo = mid + 1
    return lo


def score(base):
    data, signals, fc, panel, _, _ = api["load"](base)
    complete = {k for k,r in panel.items() if r["outcome_status"] == api["FULL"]}
    cols = ["signal_date","security_id","entry_close_usd","exit_close_usd","units_at_exit",
            "cash_per_entry_unit","gross_holder_return_before_costs"]
    labels = pq.ParquetFile(io.BytesIO(data[2])).read(columns=cols)
    idx = [j for j, r in enumerate(labels.select(cols[:2]).to_pylist()) if api["key"](r) in complete]
    ys, err = {}, Q(0)
    for r in labels.take(idx).to_pylist():
        k = api["key"](r)
        check(k not in ys and k in complete, k)
        p0, p1, shares, cash, y = [Q(r[col]) for col in cols[2:]]
        err = max(err, abs((p1*shares+cash)/p0-1-y))
        check(p0>0 and y>=-1, k)
        ys[k] = y
    check(err <= Q(1,10**12) and set(ys)==complete, "label")
    print("S04 complete",len(ys),"max absolute reconstruction error",format(float(err),".6g"))
    dates = sorted({d for d,_ in complete})
    check(len(dates)==23 and sum(signals[d]=="M04" for d in dates)==12, "date count")
    day_loss, low, high = [], [], []
    for j,a in enumerate(levels):
        stats = []
        for d in dates:
            keys = [k for k in panel if k[0]==d]
            used = [k for k in keys if k in complete]
            miss = [k for k in keys if k not in complete]
            check(len(keys)==16 and all(panel[k]["outcome_status"]==api["GAP"] for k in miss),d)
            by_model, hits = [], []
            for m in (0,1):
                by_model.append(mean([loss(a, fc[k][m][j], ys[k]) for k in used]))
                hits.append(mean([int(ys[k]<=fc[k][m][j]) for k in used]))
            dif = by_model[1]-by_model[0]
            stats.append((*by_model, dif, *hits))
            if j:
                continue
            bound = []
            for k in miss:
                h,b = (r[j] for r in fc[k])
                t = sorted([-a*(b-h),(1-a)*(b-h)])
                check(t == sorted(loss(a,b,y)-loss(a,h,y) for y in (h,b)), "bound")
                bound.append(t)
            day_loss.append(dif)
            low.append((dif*len(used)+sum(t[0] for t in bound))/16)
            high.append((dif*len(used)+sum(t[1] for t in bound))/16)
        for group,sl in (("2020",slice(12)),("2021",slice(12,None)),("both",slice(None))):
            h,b,g,p0,p1 = map(mean,zip(*stats[sl]))
            print(group, a, "pinball bp H B B-H", *(usdless(x) for x in (h,b,g)),
                  "hit rate H B", p0,p1)
    scale = lcm(*(v.denominator for v in day_loss))
    integral = [int(x*scale) for x in day_loss]
    parts = []
    for group,sl in (("2020",slice(12)),("2021",slice(12,None)),("both",slice(None))):
        print(group, "all 16 per date, q05 bound bp", usdless(mean(low[sl])), usdless(mean(high[sl])))
        if group=="both":
            continue
        v, n = integral[sl],len(integral[sl])
        removed = [(Q(sum(v)-sum(v[i:i+3]),(n-3)*scale),dates[sl][i]) for i in range(n-2)]
        print(group, "omit contiguous three, bp", usdless(min(removed)[0]),usdless(max(removed)[0]))
        sample = bootstrap(v)
        parts.append(sample)
        print(group, "circular 95% bp",len(sample),*(usdless(Q(sample[i],scale*n)) for i in ranks(sample)))
    count = len(parts[0])*len(parts[1])
    print("both circular 95% bp",count,*(usdless(Q(kth_pair(*parts,(count*p+39)//40),scale*23))
                                        for p in (1,39)))
    print("No outcomes used for 8 cash-event gaps or 16 censored keys.")


if __name__ == "__main__":
    score(Path(sys.argv[1]))
