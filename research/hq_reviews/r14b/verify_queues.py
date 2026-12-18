from pathlib import Path
import hashlib,json
import sys
if not __debug__:
    raise RuntimeError("Run without -O")
r=Path(__file__).resolve().parent
base=Path(sys.argv[1]).resolve()
def blob(b):return hashlib.sha1(b"blob %d\0"%len(b)+b).hexdigest()
pins={"inputs.json":"7b41d533e3f1c383150d4be7ecbdcb31cbeb3630","lot_check.py":"ad2b6ca5a052c06158afff51896c9b620daac2fc","queues.py":"de84a01b603d07275aee9ca74a8934b23073ca9b","terra_a_2020.csv":"b25d9c0810b43998c45f720c6a3abea28f0458ef","terra_a_2021.csv":"e4853f5bdb14051fe28f1e0beff8baf8ca60fa2a","terra_b_cases.csv":"f41cb1128a81838a3e6f0176383c685c0d5149ce","lot_check.log":"fadeaab005dacada810f107ff7b3e92877b613e3","queues.log":"1d17c1af3186eabc6dccd99982770879f93ed102"}
raw={}
for k,v in pins.items():
 b=(r/k).read_bytes()
 assert blob(b)==v,k
 raw[k]=b
assert hashlib.sha256(raw["inputs.json"]).hexdigest()=="5d22fb63386b059cd0c8c6e9d1ef415793152e0ab9d0283556555dc0fa825753"
m=json.loads(raw["inputs.json"])
src={}
for k,z in m["inputs"].items():
 b=(base/z["path"]).read_bytes()
 assert blob(b)==z["blob"] and hashlib.sha256(b).hexdigest()==z["sha256"],k
 src[k]=b
print("OK",len(raw),"git files",len(src),"inputs")

import subprocess,sys
for stem,args in [("lot_check",[]),("queues",["--check"])]:
 got=subprocess.check_output([sys.executable,"-I","-B",str(r/(stem+".py")),str(base)]+args).replace(b"\r\n",b"\n")
 assert blob(got)==pins[stem+".log"],got
 print(stem,blob(got))

import io,csv,gzip
from collections import Counter
from decimal import Decimal as D,getcontext
from fractions import Fraction as Q
import pyarrow.parquet as pq
def rows(b):return list(csv.DictReader(io.StringIO(b.decode("utf8"))))
def j(k):return json.loads(src[k])
def tab(k,columns):return pq.read_table(io.BytesIO(src[k]),columns=columns,use_threads=False).to_pydict()
t=[rows(raw["terra_"+k+".csv"]) for k in ("a_2020","a_2021","b_cases")]
days=rows(src["ses"])
around={s["session_date"]:(p["session_date"],s["monthly_signal_at_utc"],n["session_date"]) for p,s,n in zip(days,days[1:],days[2:])}
key=lambda r:(r["signal"],r["security_id"])
for subset in t[:2]:
 assert len({x["signal"] for x in subset})==len({x["lag"] for x in subset})==12
 assert len(set(map(key,subset)))==len(subset)
 assert all(around[row["signal"]]==(row["lag"],row["signal_at_utc"],row["planned_session"]) for row in subset)
 assert all(bool(row["signal_symbol"]) for row in subset)
a20,a21,b=t
cond = j("na20")["branches"]
submitted=[(date,id_,int(q)) for book in [cond["historical_standard"],cond["markowitz_standard"],cond["boosted_standard"],j("sli20")["branch"]] for date,_,arr in book["submitted"] for id_,q,_ in arr]
assert (len(submitted),sum(abs(q) for _,_,q in submitted))==(597,35243)
assert len(a20)==214 and set(map(key,a20))==set((s,i) for s,i,_ in submitted)
missing={(x["lag"],x["security_id"]) for x in a20 if not x["earlier_symbol"]}
assert missing=={("2020-08-28","CUSIP.049560105"),("2020-09-29","CUSIP.609207105")}
p=tab("lpath",["date","security_id"])
assert not missing & {(day.strftime("%Y-%m-%d"),id_) for day,id_ in zip(p["date"],p["security_id"])}
assert all(not x["earlier_symbol"] or x["earlier_symbol"]==x["signal_symbol"]==x["execution_symbol"] for x in a20)
assert not {x["lag"] for x in a20} & {z["date"] for z in j("cnn")}
expected={(d,x["security_id"]):x for d,k in j("a_res")["arms"]["equity_then_volume_1bp"]["volume_decisions"].items() for x in k["orders"]}
assert len(expected)==len(a21)==155 and set(expected)==set(map(key,a21))
act=[]
for row in a21:
 x=expected[key(row)]
 if x["lag_volume"] is not None:assert row["scope"]=="check_Q"
 elif x["quantity_after_equity"]==0:assert row["scope"]=="already_zero"
 else:
  assert row["scope"]=="unresolved_active"
  act.append((row["security_id"],x["quantity_after_equity"]))
assert (len(act),len({i for i,q in act}),sum(q<0 for i,q in act))==(103,27,38)
print("A",len(a20),len(a21),len(act),"missing A21 lag",sum(not x["earlier_symbol"] for x in a21))
cases={(x["parent"],int(x["units_before"]),x["case"]) for x in b}
assert len(cases)==len(b)==21 and sum(Q(x["fraction"])!=0 for x in b)==14
for row in b:
 par=row["parent"]
 expected=Q(int(row["units_before"]))*{"VFC":Q(1,7),"MRK":Q(1,10),"HSIC":Q(2,5),"FMC":Q("0.935301")}[par]
 if par=="HSIC":expected=round(expected)
 assert int(row["whole_units"])==int(expected) and Q(row["fraction"])==expected-int(expected)
 assert bool(Q(row["fraction"]))==(row["purpose"]=="cash_rate_needed")
assert len({(x["parent"],x["child"],x["ex"]) for x in b})==4
print("B",len(b),"4 events")
getcontext().prec=60
mar=tab("mar",["signal_date","security_id","close_nominal_candidate_usd","nominal_mark_admitted"])
marks={(d.strftime("%Y-%m-%d"),sid):D(str(z)) for d,sid,z,ok in zip(*mar.values()) if ok}
batch=[]
for model in ["history","average_50_50","boosted_market"]:
 w=json.loads(gzip.decompress(src[model]))["full"]["book"]
 first=j("val")["books"][model]["archive"]["first_difference"]["submitted"]
 d=first["native"][0]
 sig=w["signals"][d]
 held=sig["positions"]
 diff=set(tuple(v) for v in first["archive"][2])^set(tuple(v) for v in first["native"][2])
 (sid,qty,px),=diff
 assert qty=="-1"
 assert int(held[sid])==sum(int(q) for date,i,q,_,_ in w["fills"] if i==sid and date<=d)
 nav=D(sig["nav_usd"])
 dist=(nav*D(sig["targets"][sid])-D(held[sid])*marks[d,sid])/marks[d,sid]
 assert -D('4e-13')<dist<D('4e-13')
 assert (dist<0)==([sid,qty,px] in first["native"][2])
 print(model,d,sid,str(dist)[:15],float(dist))
print("OK")
