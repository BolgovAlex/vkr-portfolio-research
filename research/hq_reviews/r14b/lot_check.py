"""R14b. Compare the archived submitted sales with the native *target* floor.
The official marked prices in the engines must still be checked in the exact runtime.
"""
import gzip, hashlib, io, json, sys
from pathlib import Path
from decimal import Decimal as D, getcontext
from fractions import Fraction as Q
import pyarrow.parquet as pq

if not __debug__:
    raise RuntimeError("Run without -O")
getcontext().prec=60
root=Path(sys.argv[1])/"research"
p=root/"mop_dynamic_policy"
s=p/"sequential_fill_2021"

def pin(f,h):
    b=f.read_bytes()
    if len(h)==40:
        assert hashlib.sha1(b"blob %d\0"%len(b)+b).hexdigest()==h,f
    else:
        assert hashlib.sha256(b).hexdigest()==h,f
    return b

baseline=json.loads(pin(s/"baseline.json","67319dd31ac1e4722ee1337caac7589698c513b3"))["books"]
validation=json.loads(pin(s/"validation.json","689009a8e44052e6d4ae3da33cab0cea3b8b285b"))["books"]
ref=json.loads(pin(p/"reachable_guard_forecast_blend/result.json","5f5f3156c60572f60e6922150bc89f41908e6081"))["forecasts"]
daily=pin(root/"stage_close/s04_causal/nominal_signal_marks.parquet",
          "262b3d0b4e4c7d841e4f290315a5fff1f7e18a58cb87854d17dd4f9efa772e4e")
marks={}
for row in pq.ParquetFile(io.BytesIO(daily)).read().to_pylist():
    k=(str(row["signal_date"])[:10],row["security_id"])
    if row["nominal_mark_admitted"]:
        assert k not in marks
        marks[k]=row
for model,item in baseline.items():
    (file,h),=item['trace'].items()
    assert file=="native_"+model+".json.gz"
    data=json.loads(gzip.decompress(pin(s/file,h)))['full']
    pre=ref[model]['calendar_2021']['signals']
    batch=validation[model]['archive']['first_difference']['submitted']
    day,seq,*_=batch['archive']
    assert batch['native'][:2]==[day,seq]
    origins={}
    for role,(_,_,orders) in batch.items():
        origins[role]={sid:int(q) for sid,q,_ in orders}
    a,b=origins['archive'],origins['native']
    sid,=[i for i in a.keys()|b.keys() if a.get(i,0)!=b.get(i,0)]
    for date in sorted(d for d in pre if d<=day):
        w=data['risk'][date]
        assert all(pre[date][k]==v for k,v in w['marked_purchase_cap'].items())
        assert w["selected_package"]==pre[date]["selected_package"]=="base"
        if date=="2020-12-31":
            print(model,date,"moment shift",D(w['K_t'])-D(pre[date]['selected_moment']))
    sig=data['book']['signals'][day]
    z=marks[day,sid]
    price=Q(str(z["close_nominal_candidate_usd"]))
    held=int(sig['positions'][sid])
    raw=Q(sig['nav_usd'])*Q(sig['targets'][sid])/price
    actual={u:int(q) for u,q,limit in sig['full_local_orders']}
    assert int(raw)-held==actual.get(sid,0)==b.get(sid,0)
    assert abs(raw-held)<Q(4,10**13)
    print(model,day,sid,z["source_symbol"],"mark",z["close_nominal_candidate_usd"],
          "raw",D(raw.numerator)/D(raw.denominator),"held",held,"archive",a.get(sid,0),"native",b.get(sid,0))
