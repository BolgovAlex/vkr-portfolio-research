"""Точные проверки на вымышленных примерах R74"""
from copy import deepcopy
from hashlib import sha256
from itertools import product
from fractions import Fraction as F
import csv
import importlib.util
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
OLD = HERE.parent / "r74"
ROLES = ("astra", "sol_1", "sol_2", "sol_3", "sol_4")
START = 100_000_000_000
CUT = 75_000_000_000
MASSES = (1, 4, 4)


def need(ok, *msg):
    if not ok:
        raise ValueError(msg)


def module(role):
    base = OLD / "results" / role
    spec = importlib.util.spec_from_file_location("r74_" + role, base / "adapter.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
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


def verdict(services, values):
    result = call(services, "astra", "loss_limit", terminal_micro=list(values))
    bad = sum(n for n,v in zip(MASSES, values) if v is not None and v < CUT)
    missing = sum(n for n,v in zip(MASSES, values) if v is None)
    label = "FAIL" if bad else "UNKNOWN" if missing else "PASS"
    risk = None if missing else START-min(values)
    need(result["verdict"] == label and result["var95_micro"] == risk
         and result["es95_micro"] == risk, "risk", values)
    for k,n in (("bad_mass", bad), ("missing_mass", missing), ("upper_mass", bad+missing)):
        need(F(result[k]) == F(n, 9), k)
    return dict(bad_mass=str(F(bad,9)), missing_mass=str(F(missing,9)),
                max_bad_mass=str(F(bad+missing,9)), verdict=label,
                var95_micro=risk, es95_micro=risk)


def outcomes(services):
    rows = []
    for values in product([None, 0, CUT-1, CUT, CUT+1, START, START+1], repeat=3):
        data = {"r"+str(i)+"_micro": v for i,v in enumerate(values)}
        rows.append(dict(**data, **verdict(services, values)))
    return rows


def stops(services):
    with (OLD/"m04/calendar.csv").open(encoding="utf-8", newline="") as file:
        schedule = list(csv.DictReader(file))
    need(len(schedule)==126 and all(r["authorization"]=="NOT_GRANTED" for r in schedule), "budget")
    paths = [(k,m) for k in range(3) for m in "HBM"]
    complete = set()
    rows = []
    for i,rec in enumerate(schedule):
        regime, pos = divmod(i, 42)
        pre = pos < 6
        stage = "prefix" if pre else "year"
        num, win = divmod(pos,2) if pre else divmod(pos-6,12)
        model = "HBM"[num]
        need([str(i+1), str(regime), stage, model, str(win+1)] ==
             [rec[key] for key in ("slot","regime","stage","model","window")], "slot", i)
        if not win:
            count = 0
        for reason,act in (("REQUIRED_EXIT","LOCAL_STOP"), ("DEPENDENT_UNKNOWN","LOCAL_STOP"),
                           ("PROOF_ERROR","GLOBAL_STOP"), ("SOURCE_CONFLICT","GLOBAL_STOP"),
                           ("CLOCK","TIME_STOP")):
            answer = call(services, "sol_2", "continuation", stage=stage, outcome=reason, completed=count)
            need(answer["action"]==act and answer["skip_year"] is (pre and act=="LOCAL_STOP")
                 and answer["retain_complete"] is (act!="GLOBAL_STOP"), "stop", i, act)
            if act=="LOCAL_STOP":
                known = set(paths)-{(regime,model)}
            elif act=="TIME_STOP":
                known = complete.copy()
            else:
                known = set()
            # У H в первом режиме зафиксировано вымышленное превышение порога на одну миллионную
            example = [CUT-1 if k==0 else CUT for k in range(3)]
            evidence = [v if (k,"H") in known else None for k,v in enumerate(example)]
            rows.append(dict(slot=i+1, model=model, regime=regime, stage=stage, before=count,
                             reason=reason, action=act, completed_years_before=len(complete),
                             max_useful_years=len(known), **verdict(services, evidence)))
        count += int(rec["transitions"])
        done = win+1 == (2 if pre else 12)
        auth = call(services, "sol_2","continuation",stage=stage,
                    outcome="ORDINARY_REFUSAL", completed=count)
        need(auth["action"]==("ACCEPT" if done else "NEXT"), "day", i)
        if done:
            need(count==(22 if pre else 252), "days", i)
            if not pre:
                complete.add((regime,model))
    need(complete==set(paths), "path layout")
    return rows


def joint(services):
    sid = "SYNTHETIC_01"
    signal, date, pay = "2001-01-03", "2001-01-31", "2001-02-12"
    fact = {"signal":signal, "date":date, "security_id":sid}
    def digest(row):
        return sha256(json.dumps(row,sort_keys=True,ensure_ascii=False,
                                 separators=(",",":")).encode()).hexdigest()
    a = digest(dict(**fact, scheduled=pay, per_share_micro=500000))
    b = digest(dict(**fact, source_cents=10001))
    rows = []
    for regime,factor,price in (("source","1",10001),("0","1/2",5000),
                                 ("1","3/2",15002),("2","100001/100000",10001)):
        entry = dict(phase="close", **fact, status="OK", source_cents="10001",
                     m0_cents="5000",m1_cents="15002",m2_cents="10001")
        projection = dict(**fact, phase="close",scale=factor,regime=regime,nominal_cents=10001,row=entry)
        answer = call(services, "sol_4","project",**projection)
        need(answer["cents"]==price and answer["nominal_cents"]==10001, "projection",regime)
        call(services,"sol_4","project","STOP",**{**projection, "date": pay})
        if price!=10001:
            call(services,"sol_4","project","STOP",**{**projection,"nominal_cents":price})
        for qty in (0,10):
            event = dict(**fact,scheduled=pay,quantity=qty,per_share_micro=500000,cents=price,
                         event_sha256=a,close_sha256=b,pinned_event_sha256=a,pinned_close_sha256=b,
                         scenario="PLAN_CLOSE_3",execution_day=False)
            pair = call(services,"sol_3","paired_use",**event)
            claim = qty*500000
            need(pair["used"] is bool(qty) and pair["claim_micro"]==(claim if qty else None)
                 and pair["mark_cents"]==(price if qty else None)
                 and pair["planned"]==(pay if qty else None), "pair")
            call(services,"sol_3","paired_use","STOP",**{**event, "close_sha256":a})
            securities = [dict(security_id="SYNTHETIC_%02d"%i,active=True,held=0,
                                  mark_cents=12000,prior_cents=None) for i in range(1,17)]
            securities[0].update(held=qty,prior_cents=pair["mark_cents"],mark_cents=answer["cents"])
            equity = qty*price*10000
            nav = 90000000000+claim+equity
            fields = dict(model="H",signal=date,cash_micro=90000000000,pending_micro=0,
                          rights_micro=claim,nav_micro=nav,rows=securities)
            check = call(services,"sol_1","decision_marks",**fields)
            need(check["equity_micro"]==equity and check["marks_cents"][sid]==price, "nav")
            call(services,"sol_1","decision_marks","STOP",**{**fields,"nav_micro":nav+1})
            if qty:
                altered=deepcopy(fields)
                altered["rows"][0]["prior_cents"]+=1
                call(services,"sol_1","decision_marks","STOP",**altered)
            rows.append(dict(regime=regime,scale=factor,quantity=qty,source_cents=10001,cents=price,
                             conflict_visible=price!=10001,claim_micro=claim,equity_micro=equity,
                             nav_micro=nav))
    return rows


def main(out):
    services = {role:module(role) for role in ROLES}
    data = {"bounds":outcomes(services),"limits":stops(services),"marks":joint(services)}
    out.mkdir()
    for name,rows in data.items():
        save(out,name,rows)
        print("MATCH",name,len(rows))
    print("0 granted commands and 0 portfolio runs")


if __name__=="__main__":
    main(Path(sys.argv[1]))
