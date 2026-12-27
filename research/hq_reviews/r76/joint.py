"""Точные проверки на вымышленных примерах R75"""
from copy import deepcopy
from hashlib import sha256
from decimal import Decimal as D, localcontext, ROUND_HALF_EVEN
from fractions import Fraction as F
import csv
import importlib.util
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
OLD = HERE.parent / "r75"
ROLES = ("astra", "sol_1", "sol_2", "sol_3", "sol_4")
START = 100_000_000_000
MASSES = (1, 4, 4)


def need(ok, *msg):
    if not ok:
        raise ValueError(msg)


def module(role, old=False):
    base = (OLD.parent/"r74" if old else OLD) / "results" / role
    spec = importlib.util.spec_from_file_location(base.parent.parent.name + "_" + role, base / "adapter.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    if old:
        return mod.process
    example = json.loads((base / "output/example.json").read_bytes())
    original = deepcopy(example["request"])
    response = mod.process(example["request"])
    need(example["response"] == response and example["request"] == original, "example", role)
    return mod.process


def call(services, role, op, expected="OK", **kwargs):
    request = dict(op=op, **kwargs)
    original = deepcopy(request)
    answer = services[role](request)
    need(request == original, "mutation", role)
    need(json.loads(json.dumps(answer, allow_nan=False)) == answer, "json", role)
    need(answer["status"] == expected, role, expected, answer.get("reason", ""))
    if expected != "OK":
        need(answer.get("reason"), "reason", role)
    return answer


def save(out, name, rows):
    with (out / (name + ".csv")).open("x", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def log_difference(x,y):
    with localcontext() as ctx:
        ctx.prec=80
        terms = sum(n*(D(a)/D(b)).ln() for n,a,b in zip(MASSES,x,y))
        return str((terms*10000/9).quantize(D("0.000001"),rounding=ROUND_HALF_EVEN))


def risks(api, previous):
    rows = []
    example = dict(H=[100,100,100],B=[90,110,110],M=[100,80,100])
    for name,data in (
        ("changed_order",example),
        ("worst_tie",dict(H=[100,100,100],B=[70,80,90],M=[90,80,70])),
        ("zero",dict(H=[100,100,100],B=[0,80,70],M=[0,80,90])),
        ("missing",dict(H=[0,100,None],B=[70,None,90],M=[None,0,90])),
        ("same",dict.fromkeys("HBM",[90,75,105]))):
        values = {k:[v*10**9 if v is not None else None for v in vector] for k,vector in data.items()}
        result = call(api,"astra","annual_risk",terminal_micro=values,valid_common=True)
        call(api,"astra","annual_risk","STOP",terminal_micro=values,valid_common=False)
        for k,vector in values.items():
            current = result["books"][k]
            ref = call(previous,"astra","loss_limit",terminal_micro=vector)
            need(all(current[s]==ref[s] for s in ("var95_micro","es95_micro","verdict")),name,k)
            for cutoff,field in ((10000,"p10"),(25000,"p25")):
                low = sum(n for n,v in zip(MASSES,vector) if v is not None and START-v>cutoff*10**6)
                high = low+sum(n for n,v in zip(MASSES,vector) if v is None)
                need(list(map(F,current[field]))==[F(low,9),F(high,9)],k,field)
        for pair in ("B-M","B-H","H-M"):
            x,y = (values[k] for k in pair.split("-"))
            obs = result["pairs"][pair]
            both = [(n,a,b) for n,a,b in zip(MASSES,x,y) if None not in (a,b)]
            known = sum(n for n,a,b in both if a<b)
            miss = 9-sum(n for n,a,b in both)
            possible = known+sum(n for n,a,b in zip(MASSES,x,y) if None in (a,b) and b!=0)
            need(F(obs["missing_mass"])==F(miss,9) and
                 list(map(F,obs["p_x_lower"]))==[F(known,9),F(possible,9)],name,pair)
            diff = within = growth = None
            if not miss:
                diff = min(y)-min(x)
                delta = [b-a for _,a,b in both]
                within = max(delta)
                need(min(delta)<=diff<=within,name,pair,"bounds")
                if 0 not in x+y:
                    growth = log_difference(x,y)
            need((obs["var_diff_micro"],obs["paired_var_micro"],obs["expected_log_diff_bp"])
                 ==(diff,within,growth),name,pair,"risk")
            rows.append(dict(example=name,pair=pair,missing_mass=str(F(miss,9)),
                             lower=str(F(known,9)),upper=str(F(possible,9)),
                             var_diff_micro=diff,paired_var_micro=within,expected_log_diff_bp=growth))
    need(rows[0]["var_diff_micro"]==-10000*10**6 and rows[0]["paired_var_micro"]==10000*10**6,
         "opposite")
    return rows


def fingerprint(obj):
    raw = json.dumps(obj,ensure_ascii=False,sort_keys=True,allow_nan=False,separators=(",",":"))
    return sha256(raw.encode()).hexdigest()


def prefix(api):
    with (OLD.parent/"r71/layout/sessions.csv").open(newline="",encoding="utf-8") as file:
        dates = [r["date"] for r in csv.DictReader(file)][:22]
    def make(stage):
        rows = []
        signal = "2019-12-31"
        for i,day in enumerate(dates):
            if i in (0,21):
                signal = dates[i-1] if i else signal
                detail = dict(account=dict(nav_micro=START),stage=dict(signal=signal),
                              verification=dict(flag=True),packet=dict(status="OK"))
                rows.append(dict(kind="decision",date=signal,signal=signal,payload=detail))
            payload = dict(market=dict(cents=1000),income=dict(amount_micro=0),
                           advance=dict(nav_micro=START),orders=[])
            rows.append(dict(kind="session",date=day,signal=signal,payload=payload))
        return dict(model="H",regime="0",stage=stage,rows=rows)
    request = dict(model="H",regime="0",dates=dates,prefix=make("prefix"),year_start=make("year"))
    check = call(api,"sol_2","compare_prefix",**request)
    rows = request["prefix"]["rows"]
    need(check["equal"] and check["rows"]==24 and check["january_sha256"]==fingerprint(rows[:22])
         and check["through_feb03_sha256"]==fingerprint(rows),"prefix")
    answer = []
    for pos,key,value in ((0,"packet",{"status":"STOP"}),(1,"orders",[dict(change=1)]),
                          (13,"income",dict(amount_micro=1)),(21,"market",dict(cents=999)),
                          (22,"verification",dict(flag=1)),(23,"market",dict(cents=1001))):
        q = deepcopy(request)
        q["year_start"]["rows"][pos]["payload"][key] = value
        def first_change(query):
            diff = call(api,"sol_2","compare_prefix","STOP",**query)
            left,right = query["prefix"]["rows"],query["year_start"]["rows"]
            i = next(i for i,(l,r) in enumerate(zip(left,right,strict=True))
                     if fingerprint(l)!=fingerprint(r))
            need(diff["row_index"]==i and diff["key"]==f"rows/{i}","wrong boundary",i)
            old,new = left[i]["payload"],right[i]["payload"]
            field, = [k for k in old if fingerprint(old[k])!=fingerprint(new[k])]
            need((i,field)==(pos,key),"unexpected change",i,field)
            return dict(index=i,date=left[i]["date"],key=field,first_path=f"rows/{i}/payload/{field}",
                        nav_micro=START,reason=diff["reason"])
        observed = first_change(q)
        if pos<23:
            q["year_start"]["rows"][23]["payload"]["income"]["amount_micro"] += 2
            need(observed==first_change(q),"later difference")
        answer.append(observed)
    return answer


def at_signal(api, original, snapshot):
    if fingerprint(snapshot["account"]["rights"])!=fingerprint(original):
        return dict(status="STOP",reason="CLAIM_MISMATCH")
    return call(api,"sol_1","handoff",**snapshot)


def linked(api, previous):
    rows = []
    signal, day, pay = "2019-12-31","2020-01-31","2020-03-02"
    sid = "SYNTHETIC_01"
    fact = dict(signal=signal,date=day,security_id=sid)
    nominal = 10001
    quote = dict(**fact,source_rows="1",source_status="conditional_nominal_vendor_close",
                 source_close_usd="100.01",share_factor_from_anchor="1",basis_failure="false",
                 cash_failure="false",unit="USD",admissible="OK",admissible_close_usd="100.01",
                 unit_evidence="SYNTHETIC",reason="")
    event_id = fingerprint(dict(**fact,scheduled=pay,per_share_micro=500000))
    close_id = fingerprint(quote)
    for factor in (F(1),F(1,2),F(3,2)):
        price = round(factor*nominal)
        projected = {sid:dict(nominal_cents=nominal,cents=price)}
        request = dict(signal=signal,date=day,first=False,closes=[quote],execution=[],
                       projected=dict(closes=projected,execution={}))
        mapped = call(api,"sol_4","quote_map",**request)
        name = f"closes/{signal}/{day}/{sid}"
        link = mapped["mappings"][name]
        need(link==dict(**projected[sid],row_sha256=close_id),"trace")
        changed = dict(quote,reason="SYNTHETIC_CONTROL")
        record = call(api,"sol_4","quote_map",**{**request,"closes":[changed]})
        need(record["mappings"][name]["row_sha256"]!=close_id,"lineage")
        for q in (0,10):
            terms = dict(**fact,scheduled=pay,quantity=q,per_share_micro=500000)
            pair = call(previous,"sol_3","paired_use",**terms,cents=link["cents"],
                        scenario="PLAN_CLOSE_3",execution_day=False,event_sha256=event_id,
                        pinned_event_sha256=event_id,close_sha256=link["row_sha256"],
                        pinned_close_sha256=close_id)
            claims = [dict(security_id=sid,origin=day,planned=pay,amount_micro=q*500000)] if q else []
            close = {sid:price} if q else {}
            obs = dict(**terms,pair=pair,after_quantity=q,earned=claims,prices_cents=close,
                       orders=[],projected_cents=price)
            confirmed = call(api,"sol_3","pair_result",**obs)
            claim = confirmed["claim_micro"]
            equity = confirmed["valuation_micro"]
            need(claim==q*500000 and equity==q*price*10000,"pair")
            if q:
                call(api,"sol_3","pair_result","STOP",**{**obs,"earned":[dict(claims[0],planned=day)]})
            account = dict(model="H",date=day,stock={sid:q} if q else {},marks_cents=close,
                           rights=deepcopy(claims),unsettled=[],cash_micro=90000000000,
                           nav_micro=90000000000+claim+equity)
            marks, projected_all = [], {}
            for i in range(1,17):
                issue = "SYNTHETIC_%02d"%i
                marks.append(dict(signal=day,security_id=issue,active="1",ordinal=str(i),
                                  admission="CONDITIONAL",nominal_mark_admitted="1",
                                  mark_status="conditional_nominal_close",mark_usd="100.01"))
                projected_all[issue] = deepcopy(projected[sid])
            before = dict(model="H",signal=day,account=account,marks=marks,projected=projected_all)
            original = deepcopy(obs["earned"])
            need(confirmed["planned"]==(pay if q else None),"plan")
            result = at_signal(api,original,before)
            need(result["status"]=="OK","claim handoff")
            changed_due = None
            if q:
                for k,v in (("planned","2020-12-30"),("origin","2020-01-30"),
                            ("security_id","SYNTHETIC_02"),("amount_micro",claim+1)):
                    trial = deepcopy(before)
                    trial["account"]["rights"][0][k] = v
                    if k=="amount_micro":
                        trial["account"]["cash_micro"] -= 1
                    need(trial["account"]["nav_micro"]==account["nav_micro"],"nav kept")
                    outcome = at_signal(api,original,trial)
                    need(outcome==dict(status="STOP",reason="CLAIM_MISMATCH"),"claim",k)
                    if k=="planned":
                        need(call(api,"sol_1","handoff",**trial)==result,"sum alone")
                        changed_due = outcome["status"]
            checked = call(previous,"sol_1",**result["check_request"])
            need(checked["equity_micro"]==equity and checked["marks_cents"][sid]==price,"nav")
            if q:
                other = deepcopy(account)
                other["marks_cents"][sid] += 1
                other["cash_micro"] -= q*10000
                call(api,"sol_1","handoff","STOP",**{**before,"account":other})
            initial = account["cash_micro"]+q*nominal*10000
            change = account["nav_micro"]-initial
            need(change==q*(price-nominal)*10000+claim,"bridge")
            rows.append(dict(scale=str(factor),quantity=q,source_cents=nominal,cents=price,
                             change_bp_from_quote=str(F(10000*(price-nominal),nominal)),
                             rounding_micro=str((price-nominal*factor)*q*10000),
                             base_micro=initial,claim_micro=claim,equity_micro=equity,
                             planned=confirmed["planned"],changed_due=changed_due,
                             nav_micro=account["nav_micro"],change_micro=change,
                             change_bp_from_base=str(F(10000*change,initial))))
    return rows


def main(out):
    api = {role:module(role) for role in ROLES}
    previous = {role:module(role,True) for role in ("sol_1","sol_3","astra")}
    data = {"risks":risks(api,previous),"prefix":prefix(api),"handoff":linked(api,previous)}
    out.mkdir()
    for name,rows in data.items():
        save(out,name,rows)
        print("MATCH",name,len(rows))
    print("SYNTHETIC. 0 granted commands and 0 portfolio runs")


if __name__=="__main__":
    main(Path(sys.argv[1]))
