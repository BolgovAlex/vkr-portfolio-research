"""Recreate research queues from published development inputs, without running a strategy.

python -I -B queues.py BASE --check
python -I -B queues.py BASE --out NEW_DIRECTORY
"""
import argparse
import csv
from collections import Counter
from datetime import datetime
from fractions import Fraction as Q
import gzip
from hashlib import sha1,sha256
import io
import json
from pathlib import Path
import pyarrow.parquet as pq

if not __debug__:
    raise RuntimeError("Run without -O")
here=Path(__file__).resolve().parent
cli=argparse.ArgumentParser()
cli.add_argument("root",type=Path)
how=cli.add_mutually_exclusive_group(required=True)
how.add_argument("--check",action="store_true")
how.add_argument("--out",type=Path)
args=cli.parse_args()
raw=(here/"inputs.json").read_bytes()
assert sha256(raw).hexdigest()=="5d22fb63386b059cd0c8c6e9d1ef415793152e0ab9d0283556555dc0fa825753"
manifest=json.loads(raw)
assert manifest["revision"]=="f434111fe22c259a61ba0f2f3e01042a452af96c"
src={}
for k,m in manifest["inputs"].items():
    b=(args.root/m["path"]).read_bytes()
    assert sha256(b).hexdigest()==m["sha256"], k
    assert sha1(b"blob %d\0"%len(b)+b).hexdigest()==m["blob"], k
    src[k]=b
print("source hashes",len(src))
def jsonfile(k):
    return json.loads(src[k])
def csvfile(b):
    return csv.DictReader(io.StringIO(b.decode("utf-8-sig")))
def parquet(k,cols):
    return pq.ParquetFile(io.BytesIO(src[k])).read(columns=cols).to_pylist()
def table(keys,rows):
    result=io.StringIO()
    w=csv.writer(result,lineterminator="\n")
    w.writerow(keys.split())
    w.writerows(rows)
    return result.getvalue().encode("ascii")


# Terra A receives issue/date keys only. No account data, strategy returns or execution flags.
calendar={r["session_date"]:r["monthly_signal_at_utc"] for r in csvfile(src["ses"])}
days=sorted(calendar)
def dates(d):
    i=days.index(d)
    assert calendar[d] and days[i-1]<d<days[i+1]<"2022-01-01"
    return days[i-1],calendar[d],days[i+1]
cross_dates={r["date"] for r in jsonfile("cnn")}
full=jsonfile("na20")["branches"]
books=[full[k] for k in ("historical_standard","boosted_standard","markowitz_standard")]
books.append(jsonfile("sli20")["branch"])
rows20=[]
for book in books:
    assert len(book["submitted"])==12
    own=[]
    for d,_,orders in book["submitted"]:
        for sid,qty,_ in orders:
            assert Q(qty).denominator==1 and Q(qty)!=0
            own.append((d,sid,int(qty)))
    assert len(own)==len({(d,sid) for d,sid,q in own})==book["summary"]["submitted_lines"]
    rows20.extend(own)
keys20=sorted({(d,sid) for d,sid,q in rows20})
assert len(rows20)==597 and len(keys20)==214 and sum(abs(q) for _,_,q in rows20)==35243
assert sum(jsonfile("cap20")["unique_submitted_keys"].values())==len(keys20)
assert {dates(d)[2] for d,_ in keys20}<=cross_dates
assert not {dates(d)[0] for d,_ in keys20}&cross_dates

# Screen prior identity with the last eligible earlier signal. No backfill from later symbols.
marks={}
for row in parquet("mar",["signal_date","security_id","source_symbol","nominal_mark_admitted"]):
    key=(str(row["signal_date"])[:10],row["security_id"])
    if row["nominal_mark_admitted"] and row["source_symbol"]:
        assert key not in marks
        marks[key]=row["source_symbol"]
lag={}
for row in parquet("lpath",["signal_date","date","security_id","basis_failure"]):
    prev,d,sid=str(row["signal_date"])[:10],str(row["date"])[:10],row["security_id"]
    assert prev<d
    if (d,sid) not in lag or prev>lag[d,sid][0]:
        lag[d,sid]=prev,row["basis_failure"]
execution={}
for r in csvfile(gzip.decompress(src["lagId"])):
    if r["source_symbol"]:
        assert execution.setdefault((r["day"],r["security_id"]),r["source_symbol"])==r["source_symbol"]
def past(t,sid):
    prev,failed=lag.get((t,sid),(None,True))
    return "" if failed else marks.get((prev,sid),"")
out20=[]
for d,sid in keys20:
    early,cut,nextday=dates(d)
    symbol=past(early,sid)
    assert marks[d,sid]==execution[nextday,sid]
    assert not symbol or symbol==marks[d,sid]
    out20.append((early,d,cut,nextday,sid,symbol,marks[d,sid],execution[nextday,sid]))
gaps=[(z[0],z[4]) for z in out20 if not z[5]]
assert gaps==[("2020-08-28","CUSIP.049560105"),("2020-09-29","CUSIP.609207105")],gaps
print("2020",len(rows20),"submitted",len(keys20),"distinct",len(gaps),"without earlier symbol")

# Reverse limit order on the fixed 2021 account. Never substitute non-Q volume.
reports=jsonfile("al_res")
chain=jsonfile("a_res")["arms"]["equity_then_volume_1bp"]["volume_decisions"]
ftp={r["file"]:r for r in jsonfile("ftp")}
receipts={r["date"]:r for r in jsonfile("sour")}
assert len(ftp)==len(receipts)==len(chain)==12
a21=[]
missing21=[]
for d,batch in sorted(chain.items()):
    early,cut,nextday=dates(d)
    old=reports["by_signal"][d]
    assert (early,cut,nextday)==(old["lag"],old["signal_at_utc"],old["execution"])
    t=receipts[early]
    audit=ftp[t["file"]]
    assert t["sha256"]==audit["sha256"] and t["published_at_utc"] is None
    assert datetime.fromisoformat(audit["ftp_last_modified_at_utc"])<datetime.fromisoformat(cut)
    for row in batch["orders"]:
        sid=row["security_id"]
        volume=row["lag_volume"]
        qty=row["quantity_after_equity"]
        assert qty==row["quantity_after_volume_limit"]
        assert volume==reports["lag_closing_cross_shares"][d].get(sid)
        if volume is None:
            assert row["ceiling_share_count"] is None
            if qty:
                missing21.append((d,sid,qty))
        else:
            assert volume>0 and abs(qty)<=volume//10000==row["ceiling_share_count"]
        category="check_Q" if volume is not None else ("unresolved_active" if qty else "already_zero")
        a21.append((early,d,cut,nextday,sid,past(early,sid),marks.get((d,sid),""),category))
a21.sort()
c=Counter(r[-1] for r in a21)
assert len(a21)==len({(r[1],r[4]) for r in a21})==155
assert c=={"check_Q":34,"unresolved_active":103,"already_zero":18},c
assert len({s for _,s,_ in missing21})==27 and sum(q<0 for _,_,q in missing21)==38
print("2021",len(a21),"candidates",dict(sorted(c.items())),"missing Q is not zero")

# Fractional claim controls. Pending amounts and settlement times are not imputed.
terms=jsonfile("ch_news")["events"]
controls=jsonfile("ticker19")["events"]
B=[]
for event in terms:
    parent,child=event["parent"],event["child"]
    cases=controls[parent]["cases"]
    assert len(cases)==6
    for case in cases:
        n=case["parent_shares"]
        v=Q(event["ratio"])*n
        whole=int(v+Q(1,2)) if parent=="HSIC" else int(v)
        claim=0 if parent=="HSIC" else v-whole
        assert Q(case["exact_proportional_entitlement"])==v
        assert case["locked_child_shares"]==whole and Q(case["unknown_cash_fraction"])==claim
        B.append((parent,child,event["ex"],"quantity_control",n,whole,str(claim),
                  "cash_rate_needed" if claim else "no_fractional_cash_control"))
stress=jsonfile("o_res")
assert stress["strict_status"]=="blocked_until_locked_rights_reconciled"
for name,item in sorted(stress["conditional_position_bases"].items()):
    n=int(item["record_date_parent_units"])
    assert n==int(item["regular_way_before_ex_parent_units"])
    assert n==sum(Q(q) for d,sid,q,_,_ in item["pre_distribution_fills"] if d<"2021-06-03" and sid=="CUSIP.58933Y105")
    q=Q(n,10)
    assert q==Q(item["regular_way_model_fraction"])==Q(item["record_date_hypothetical_fraction"])<1
    B.append(("MRK","OGN","2021-06-03",name,n,0,str(q),"cash_rate_needed"))
assert len(B)==21 and sum(z[-1]=="cash_rate_needed" for z in B)==14
print("fraction cases",len(B),"nonzero",14,"zero controls",7)
# Check only the prior third-party witness. Do not assign a rate to the model.
krs=[r for r in csvfile(src["krs"]) if r["security_id"] in {"58933Y105","68622V106"}]
assert len(krs)==8 and len({z["account"] for z in krs})==4
for account in set(r["account"] for r in krs):
    cash,adj=sorted((r for r in krs if r["account"]==account),key=lambda r:r["code"])
    assert cash["code"]=="CD" and adj["code"]=="SW" and not cash["contract_settle_date"]
    assert cash["trade_date"]=="2021-06-22" and adj["trade_date"]=="2021-06-11"
    assert Q(cash["base_amount"])==-Q(adj["shares"])*Q("33.30")
print("4 third-party pairs. No evidence of account credit.")

basecols="lag signal signal_at_utc planned_session security_id earlier_symbol signal_symbol "
outputs={"terra_a_2020.csv":table(basecols+"execution_symbol",out20),
         "terra_a_2021.csv":table(basecols+"scope",a21),
         "terra_b_cases.csv":table("parent child ex case units_before whole_units fraction purpose",sorted(B))}
if args.out:
    args.out.mkdir(parents=True,exist_ok=False)
for f,content in outputs.items():
    if args.check:
        assert (here/f).read_bytes()==content,f
    else:
        (args.out/f).write_bytes(content)
    print(f,sha256(content).hexdigest())
