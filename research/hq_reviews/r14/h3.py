"""S05: identify a paired lower-tail contrast with censored dividend values.
python -I -B h3.py BASE HQ13/research/hq_reviews/r13
"""
from fractions import Fraction as Q
from hashlib import sha256
from pathlib import Path
from math import lcm
import csv
import io
import runpy
import sys

import pyarrow.parquet as pq

if not __debug__:
    raise RuntimeError("Run without -O")

base, hq = map(Path, sys.argv[1:])
def verified(path, digest):
    data = path.read_bytes()
    if sha256(data).hexdigest() != digest:
        raise ValueError(path)
    return data


verified(hq/'s05_score.py', 'e96c66f27d44ec78929550454ef6347600011fbaa14f59d842b45fd0649d213a')
api = runpy.run_path(str(hq/'s05_score.py'))
meta = api["api"]
mean, loss, bp = (api[k] for k in ("mean","loss","usdless"))
cash_file = verified(hq/"dividends_8.csv", "2d92ed497d62676a3a63e7e5a35174e51ab8c0961e4c6eca349d3854976aed32")
daily = verified(base/"research/data_foundation/s04/development_daily_paths.parquet",
                 "e997e112023fa8bd402d964c39ed833775eb96c6ddcc4ff3c346d2526169574c")
marks = verified(base/"research/stage_close/s04_causal/nominal_signal_marks.parquet",
                 "262b3d0b4e4c7d841e4f290315a5fff1f7e18a58cb87854d17dd4f9efa772e4e")
buf, signals, fc, panel, _, records = meta["load"](base)
key = meta["key"]
assert records == list(csv.reader(io.StringIO(cash_file.decode("ascii"))))[1:]
terms = {(z[0],z[1]):z[2:] for z in records}
assert len(terms) == 8
alpha = Q(1,20)


def relevant(raw, keys):
    f = pq.ParquetFile(io.BytesIO(raw))
    cols = f.read(columns=["signal_date","security_id"])
    pos = [i for i,rec in enumerate(cols.to_pylist()) if key(rec) in keys]
    return f.read().take(pos).to_pylist()


def q05(k, y):
    (h,*_), (b,*_) = fc[k]
    return loss(alpha,b,y)-loss(alpha,h,y)


full = {k for k,v in panel.items() if v["outcome_status"] == meta["FULL"]}
assert not full & set(terms) and len(full)==360
rows = relevant(buf[2], full | set(terms))
assert len(rows)==len({key(r) for r in rows})==368
assert all(k[0] != "2021-11-30" for k in full | set(terms))
prices = relevant(daily, terms)
scales = relevant(marks, terms)
old,extra = {},{}
margins = {}
for r in sorted(rows, key=key):
    k = key(r)
    p,u,n,x = (Q(r[a]) for a in ("entry_close_usd","exit_close_usd","units_at_exit","cash_per_entry_unit"))
    assert min(p,u,n)>0
    y0 = (u*n+x)/p-1
    if k in full:
        y = Q(r["gross_holder_return_before_costs"])
        assert abs(y0-y)<=Q(1,10**12)
        old[k] = q05(k,y)
        continue
    symbol,entry,end,ex,layer,amount,pay = terms[k]
    assert r["outcome_status"]==meta["GAP"] and r["gross_holder_return_before_costs"] is None
    assert x==0 and n==1 and k[0]<entry<ex<=end<=pay and Q(amount)>0
    track = {str(z["date"])[:10]:z for z in prices if key(z)==k}
    assert [min(track), max(track)]==[entry,end] and len(track)==r["windows"]
    assert {d for d,z in track.items() if z["cash_failure"]}=={ex}
    assert all(not z["basis_failure"] and z["share_factor_from_anchor"]==1 for z in track.values())
    assert [track[d]["nominal_close_candidate_usd"] for d in (entry,end)]==[p,u]
    mark, = [v for v in scales if key(v)==k]
    assert mark["source_symbol"]==symbol and mark["nominal_mark_admitted"]
    assert abs(mark["provider_to_nominal_scale"]-{"T":1.324,"MRK":1.048,"O":1.032}[symbol])<1e-6
    h,b = (z[0] for z in fc[k])
    margins[k] = y0-max(h,b)
    # From here up both piecewise-linear losses have slope alpha.
    assert margins[k]>0
    assert q05(k,y0) == q05(k,y0+Q(amount)/p) == alpha*(h-b)
    extra[k] = q05(k,y0)
    print(k[0],symbol,"floor gap bp",bp(margins[k]),"contrast bp",bp(extra[k]))
print("minimum",min(margins,key=margins.get),bp(min(margins.values())))

dates = sorted({d for d,i in old})
assert len(dates)==23 and sum(signals[d]=="M04" for d in dates)==12
data = []
for d in dates:
    v = [z for (s,_),z in old.items() if s==d]
    a = [z for (s,_),z in extra.items() if s==d]
    assert len(v)+len(a)==16
    core = mean(v)
    shift = -len(a)*core/16
    addition = sum(a,Q(0))/16
    assert core+shift+addition==mean(v+a)
    data.append((core,shift,addition,mean(v+a)))

for title,arr in (("M04",data[:12]),("2021",data[12:]),("both",data)):
    print(title,"core reweight increment total (bp)",*(bp(mean(z)) for z in zip(*arr)))
Y = [r[-1] for r in data]
scale = lcm(*(v.denominator for v in Y))
parts = []
for seq in (Y[:12],Y[12:]):
    samp = api["bootstrap"]([int(x*scale) for x in seq])
    parts.append(samp)
    print("blocks",len(seq),*(bp(Q(samp[j],len(seq)*scale)) for j in api["ranks"](samp)))
pairs = len(parts[0])*len(parts[1])
print("joint",pairs,*(bp(Q(api["kth_pair"](*parts,(pairs*p+39)//40),scale*23)) for p in (1,39)))
