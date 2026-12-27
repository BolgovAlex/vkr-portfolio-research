"""Совместное предложение по денежному событию и цене, без разрешения на применение"""
from copy import deepcopy
from fractions import Fraction
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import order_gate as g
from probe import require, digest, bridge as b

SOURCE = g.HQ/"r61"
PLAN = SOURCE/"scenario.json"
PIN = "f83465176d77d9bf8e33be6bde4c9766f082fd3c3ce12a821cae1cb9d20481f5"
SCENARIO = "PLAN_CLOSE_3"
SCOPE = dict(scope="SCENARIO_ONLY",authorization="NOT_GRANTED")
MONEY = {"cash_per_share_usd","source_cash_usd","scheduled_date","source_status","cash_failure",
         "usability","event_evidence","pay_after_window","pay_after_year"}
PRICE = {"cash_failure","admissible","admissible_close_usd","reason"}


def role(name):
    spec = spec_from_file_location("r61_"+name,SOURCE/"results"/name/"adapter.py")
    mod = module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def identity(row):
    return row["signal"],row["date"],row["security_id"]


def fingerprint(row):
    return sha256(json.dumps(row,ensure_ascii=False,sort_keys=True,allow_nan=False,
                             separators=(",",":")).encode()).hexdigest()


def assumptions():
    require(digest(PLAN)==PIN, "PLAN_CHANGED")
    plan = json.loads(PLAN.read_bytes())
    require(plan["protocol_sha256"]==digest(SOURCE/"SCENARIO.md") and
            plan["terms_sha256"]==digest(SOURCE/"terms.json"), "TERMS_CHANGED")
    rows = {identity(r)[:2]:r for r in plan["rows"]}
    require(len(rows)==len(plan["rows"])==3, "PLAN_DATES")
    return rows


def sources(data, assumption):
    signal,day,sid = identity(assumption)
    key = signal,day
    require(day in data.grid[signal][0][1:] and not data.execution.get(key),"EXECUTION_DAY")
    answer = {}
    for part,table in (("event",data.events),("close",data.closes)):
        rows = [r for r in table[key] if r["security_id"]==sid]
        require(len(rows)==1 and identity(rows[0])==identity(assumption),part+"/KEY")
        answer[part] = deepcopy(rows[0])
    return answer


def propose(path, assumption, originals, modules):
    signal,day,sid = identity(assumption)
    key = "/".join(identity(assumption))
    require(path in ("nominal","zero") and assumption["scenario"]==SCENARIO and
            all(assumption[k]==v for k,v in SCOPE.items()),key+"/SCOPE")
    result = dict(path=path,scenario=SCENARIO,key=key,assumption=deepcopy(assumption),
                  original=deepcopy(originals),proposals={},**SCOPE)
    for part in ("event","close"):
        row = originals[part]
        require(identity(row)==identity(assumption) and fingerprint(row)==assumption[part+"_sha256"],
                key+"/"+part+"/SOURCE")
        request = dict(path=path,scenario=SCENARIO,signal=signal,date=day,security_id=sid,
                       original=row,assumption=assumption)
        work = deepcopy(request)
        proposal = modules[part](work)
        require(work==request and proposal.get("status")=="OK",key+"/"+part+"/PROPOSAL")
        expected = dict(key=key,original_sha256=fingerprint(row),
                        assumption_sha256=fingerprint(assumption),**SCOPE)
        require(all(proposal[k]==v for k,v in expected.items()),key+"/"+part+"/LINK")
        result["proposals"][part] = proposal
    return result


def verify(pair, end):
    a = pair["assumption"]
    key = "/".join(identity(a))
    require(pair["key"]==key and a["date"]<=end and
            all(pair[k]==v for k,v in SCOPE.items()), key+"/PAIR")
    for part,fields in (("event",MONEY),("close",PRICE)):
        row = pair["original"][part]
        part_plan = pair["proposals"][part]
        require(part_plan["key"]==key and part_plan["status"]=="OK" and
                all(part_plan[k]==v for k,v in SCOPE.items()) and
                part_plan["assumption_sha256"]==fingerprint(a) and
                part_plan["original_sha256"]==a[part+"_sha256"]==fingerprint(row),key+"/LINK")
        changes = part_plan["changes"]
        require(set(changes)==fields and fields<=row.keys() and
                all(type(v) is str for v in changes.values()),key+"/FIELDS")
    event = pair["proposals"]["event"]["changes"]
    price = pair["proposals"]["close"]["changes"]
    require(price==dict(cash_failure="false",admissible="OK",reason="",
                        admissible_close_usd=pair["original"]["close"]["source_close_usd"])
            and Fraction(price["admissible_close_usd"])==Fraction(a["nominal_close_usd"]),key+"/PRICE")
    raw = pair["original"]["event"]
    require(raw["source_cash_usd"]=="0.0" and raw["cash_failure"]=="True" and
            raw["usability"]=="STOP" and raw["actual_payment"]==raw["cash_available"]=="UNKNOWN" and
            event["source_status"]=="cash_amount_and_payable_supported" and
            event["usability"]=="CONDITIONAL" and event["cash_failure"]=="False" and
            event["scheduled_date"]==a["scheduled"] and
            event["event_evidence"]=="SCENARIO_ONLY/PLAN_CLOSE_3/"+fingerprint(a) and
            Fraction(event["cash_per_share_usd"])==Fraction(event["source_cash_usd"])==
            Fraction(a["historical_share_usd"])>0,key+"/TERMS")
    require(event["pay_after_window"]==str(int(a["scheduled"]>end)) and
            event["pay_after_year"]==str(int(a["scheduled"]>"2020-12-30")),key+"/PLAN")
    return fingerprint(pair)


def proposals():
    modules = dict(event=role("sol_3").propose,close=role("sol_4").propose)
    plan = assumptions()
    records = {}
    for path in ("nominal","zero"):
        data = b.Data(path)
        for (signal,day),a in plan.items():
            pair = propose(path,a,sources(data,a),modules)
            verify(pair,data.grid[signal][0][-1])
            require(pair["original"]==sources(data,a),pair["key"]+"/MUTATION")
            records[path,signal,day] = pair
    for signal,day in plan:
        other = records["zero",signal,day]
        require(dict(other,path="nominal")==records["nominal",signal,day],"CHANNELS")
    return list(records.values())
