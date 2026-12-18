"""Print selected development results from the four hash-pinned summary files.
python -I -B money_table.py monthly_effects.csv C4_EVIDENCE_DIRECTORY t2_status.csv
No engine, market data, trading decisions or private logs.
"""
from decimal import Decimal as D, getcontext
from fractions import Fraction as Q
from hashlib import sha256
from pathlib import Path
import csv
import io
import json
import sys

if not __debug__:
    raise RuntimeError("Run without -O")
getcontext().prec = 60
monthly, c4, t2 = map(Path, sys.argv[1:])
def verified(path, digest):
    b = path.read_bytes()
    if sha256(b).hexdigest()!=digest:
        raise ValueError(path.name)
    return b.decode("utf8")


monthly_raw = verified(monthly,"4e99c551e8397243c0fcadbb19a062e101a1dd15d38c4a9f2e6ed4c7beb83aac")
primary = verified(c4/"c4-result.json","6fe5d5d641b11e2f7dd7e8863a6ba607bb86bb7400510b7274f6138d5612b06b")
second = verified(c4/"independent-ledger.json","1f6fa67e909065e83523921e86c600dae66d1ad0e124b426b2bf6ef46adf1a48")
risk_rows = verified(t2,"d72eb78b9d54d020ef417bad8a7db5bfab313870300dc56dca29149fff3c5b36")
buf = io.StringIO()
write = csv.writer(buf,lineterminator="\n").writerow
write(["experiment","window","metric","unit","value"])
def dec(x):
    x=Q(x)
    return D(x.numerator)/D(x.denominator)


def emit(case, window, item, unit, value):
    write([case,window,item,unit,format(dec(value),".12f")])


# Matched terminal log returns on the four separate account paths per policy.
data = list(csv.DictReader(io.StringIO(monthly_raw)))
assert len(data)==48
paths = ["0","1","2","2021"]
terminal = {}
for d in paths:
    group = [r for r in data if r["path"]==d]
    assert len(group)==12 and len({r["start"] for r in group})==12
    for m in ["B","history","equal","no_cap","cap_2_5"]:
        balance = D(100000)
        for i,r in enumerate(group):
            assert not i or r["start"]==group[i-1]["end"]
            assert D(r[m+"_start_usd"])==balance
            balance=D(r[m+"_end_usd"])
            assert balance>0
        terminal[d,m]=balance

for other in ["history","equal","no_cap","cap_2_5"]:
    g = [10000*(terminal[d,"B"]/terminal[d,other]).ln() for d in paths]
    name = "B_minus_"+other
    emit("S09-D3","M04",name,"bp",(g[0]+4*g[1]+4*g[2])/9)
    emit("S09-D3","2021",name,"bp",g[3])
    # Each path has probability greater than 1%, so ES99 equals the worst loss.
    delta = min(terminal[d,other] for d in paths[:3])-min(terminal[d,"B"] for d in paths[:3])
    emit("S09-D3","M04",name+"_ES99_loss","USD",delta)

# P37 July freeze, one subsequent end-of-month valuation, two separate receipts.
x,y=json.loads(primary),json.loads(second)
audit = y["outcome"]
assert x["status"]=="complete" and y["status"]=="verified"
assert x["extension_review_criteria_met"] is y["eligible_for_review_of_extension"] is False
assert y["first_extension_blocker"]=="nonpositive_net_advantage_J_minus_F"
assert x["late_request_count"]==y["archive_terminal_requests_total"]==1
assert x["terminal_sha256"]==y["terminal_sha256"] and audit["rights_to_cash_tamper_rejected"]
assert Q(x["july_nav_usd"])==Q(audit["july"]["nav"])
nav,buys,payoff,comp={},{},{},{}
for name in "JFMS":
    r = x["roles"][name]
    s = audit["branches"][name]
    assert r["book_sha256"]==y["books_sha256_by_role"][name]
    assert r["risk_passed"] and audit["risk_passed"][name]["passed"]
    assert s["calendar_rows"]==44 and r["daily_mark_count_after_signal"]==22
    c = {k:Q(v) for k,v in r["nav_components_usd"].items()}
    nav[name] = c.pop("nav_usd")
    assert c == {k:Q(v) for k,v in s["components"].items()}
    assert len(c)==4 and sum(c.values())==nav[name]==Q(s["nav"])
    comp[name]=c
    buys[name]=Q(r["gross_buys_usd"])
    assert buys[name]==Q(s["gross_buys"])>0
    assert Q(r["buy_fees_usd"])==buys[name]*Q(3,10000)
    payoff[name] = sum(Q(r[k+"_usd"]) for k in ("marked_bought_lots","payments_on_bought_lots",
                                                  "receivables_on_bought_lots"))-buys[name]-Q(r["buy_fees_usd"])
    assert payoff[name]==Q(r["purchase_payoff_usd"])==Q(s["purchase_payoff"])
for name in "FMS":
    label = "J-"+name
    c = x["contrasts"][label]
    d = audit["contrasts"][label]
    assert c["different_execution"] and d["different_execution"]
    for k,v in comp["J"].items():
        assert v-comp[name][k]==Q(c["nav_components_delta_usd"][k])==Q(d["component_deltas"][k])
    diff = nav["J"]-nav[name]
    assert diff==payoff["J"]-payoff[name]==Q(c["nav_delta_usd"])==Q(d["delta_nav_usd"])
    log = dec(nav["J"]/nav[name]).ln()
    assert abs(log-D(c["log_growth_delta"]))<D("1e-45") and D(c["log_growth_delta"])==D(d["delta_log"])
    composition = min(buys["J"],buys[name])*(payoff["J"]/buys["J"]-payoff[name]/buys[name])
    assert composition==Q(c["composition_usd"])==Q(d["composition_usd"])
    assert diff-composition==Q(c["volume_usd"])==Q(d["volume_usd"])
    for field,v in [("NAV",diff),("composition",composition),("volume",diff-composition)]:
        emit("P37-C4","2021-08-31",label+"_"+field,"USD",v)
    emit("P37-C4","2021-08-31",label+"_log","log",log)

# The binding loss is computed once from components. The 1% shock is on remaining equity.
tab = list(csv.DictReader(io.StringIO(risk_rows)))
assert len(tab)==len({r["key"] for r in tab})==90 and len({r["trace_sha256"] for r in tab})==85
loss = {}
for row in tab:
    assert row["status"]=="PASS" and row["trace_seen_sha256"]==row["trace_sha256"]
    v,a,w,c,s = [Q(row[field+"_usd"]) for field in ("nav","equity","R","settled_cash","unsettled_sales")]
    assert v==a+w+c+s and w>=0
    z = 100000-v+Q(26,125)*a+w
    assert z==Q(row["loss_after_writeoff_usd"])<=10000
    loss[row["key"]]=z
assert max(loss,key=loss.get)=="2018-04-30/0/kelly/pair_24"
emit("M05-T2","A_B_C","worst_loss","USD",max(loss.values()))
emit("M05-T2","A_B_C","slack","USD",10000-max(loss.values()))
sys.stdout.buffer.write(buf.getvalue().encode("ascii"))
