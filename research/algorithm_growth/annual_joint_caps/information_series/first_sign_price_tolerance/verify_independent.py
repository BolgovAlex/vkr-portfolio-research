from bisect import bisect_right
from collections import Counter
from fractions import Fraction as F
from functools import lru_cache
from hashlib import sha256
from itertools import combinations, permutations, product
from pathlib import Path
import gzip
import json
import sys

annual = Path(sys.argv[1])
stage = annual / "information_series/first_sign_price_tolerance"
def load(path):
    if path.suffix == ".gz":
        return json.loads(gzip.decompress(path.read_bytes()), parse_float=F)
    return json.loads(path.read_bytes(), parse_float=F)
def digest(path):
    return sha256(path.read_bytes()).hexdigest()
pland, resd = digest(stage/"protocol.json"), digest(stage/"result.json")
assert pland == "913fadbc22bc366ddb801fbe15bc13e3fff1fd2c0928da07fe6db40b9a972ed6"
assert resd == "d3d419ce099a6aa018e3db45916a218b9b60d37b023d403865c1dcd72b8194c4"
plan, actual = load(stage/"protocol.json"), load(stage/"result.json")
for file, expected in plan["input_sha256_relative_to_annual_joint_caps"].items():
    assert digest(annual/file) == expected
assert actual["protocol_sha256"] == pland
threshold = F(1,100)
assert F(actual["risk_limit"]) == threshold and F(actual["terminal_equity_haircut"]) == F(1,5)
assert F(actual["loss_event_strictly_greater_than_usd"]) == 10000
raw = load(annual/"calibration.json")["regimes"]
marks = {x["id"]: tuple(x["levels"][:2]) for x in raw}
mass = {x["id"]: F(x["weight"]) for x in raw}
assert sum(mass.values()) == 1 and len(set(tuple(x["levels"]) for x in raw)) == len(raw) == 3
bound = {i: abs(a-b)/(a+b) for i,(a,b) in marks.items()}
for i,(a,b) in marks.items():
    record=actual["mode_marks"][str(i)]
    assert [a,b,mass[i],bound[i]] == list(map(F,[record[k] for k in ("initial","first","mass","sign_switch_eps")]))
def possible(eps):
    options={}
    for i,(a,b) in marks.items():
        signs={int(b*(1+j*eps)>a*(1+k*eps)) for j,k in product([-1,1],repeat=2)}
        options[i]=tuple(sorted(signs))
    up={tuple(i for i,yes in enumerate(bits) if yes) for bits in product(*(options[i] for i in range(3)))}
    return options,up
bounds=sorted([F(0),*bound.values(),F(1)])
regions=[]
groups=[]
for l,r in zip(bounds,bounds[1:]):
    for kind,x1,x2,v in [("point",l,l,l),("open",l,r,(l+r)/2)]:
        options,allow=possible(v)
        if allow not in groups: groups.append(allow)
        regions.append((kind,x1,x2,v,groups.index(allow),{str(k):["up" if sign else "other" for sign in b] for k,b in options.items()}))
assert regions==[(z["kind"],F(z["left"]),F(z["right"]),F(z["probe"]),z["partition_set"],z["allowed_signs"]) for z in actual["epsilon_regions"]]
assert groups==[set(map(tuple, choices)) for choices in actual["partition_sets_up_modes"]]
assert all(x < y for x,y in zip(groups,groups[1:]))
rawplan=load(annual/"protocol.json")
allbooks=load(annual/"transfer/paths.json.gz")
allbooks[rawplan["origin"]]=load(annual/"paths.json.gz")
assert sorted(allbooks)==["2017-03-31","2018-04-30","2020-12-31"]
masks=rawplan["families"]
assert masks=={"series":["pair_12","pair_34"],"separated":["pair_13","pair_24"]}
methods=("kelly","markowitz")
caps=(0,20,40,60,80)
kinds=(*masks,"mixed")
events={}
date_masks={}
decs=0
for origin,books in allbooks.items():
    for book in books:
        i=book["mode"]
        assert F(book["market"]["weight"])==mass[i] and min(book["scheduled_exec"])==origin
        date_masks[origin,i]={k:v["dates"] for k,v in book["masks"].items()}
        assert date_masks[origin,i]['base']==[]
        for meth,cap in product(methods,caps):
            for mask,acc in book["results"][f"conservative/{meth}/{cap}"].items():
                assert acc["complete"] and acc["marks"]==253 and acc["stop"] is None
                loss=100000-F(acc["nav_usd"])
                assert F(acc["loss_usd"])==loss
                events[origin,meth,cap,i,mask]=int(loss + F(acc["retained_equity_usd"])/5>10000)
                decs+=1
assert decs == len(events) == 450

def normalize(curve):
    result=[]
    for x,y in curve:
        while len(result)>=2:
            a,b=result[-2];c,d=result[-1]
            if (d-b)*(x-c)!=(y-d)*(c-a):break
            result.pop()
        result.append((x,y))
    return tuple(result)
def readcurve(o):return normalize(tuple((F(q),F(y)) for q,y in o))
def risk(curve,q):
    for (a,b),(c,d) in zip(curve,curve[1:]):
        if a<=q<=c: return b+(q-a)*(d-b)/(c-a)
    raise ValueError(q)
@lru_cache(None)
def maximum(pieces):
    if len(pieces)==1:return pieces[0]
    knots=sorted({x for p in pieces for x,y in p})
    pts=set(knots)
    for left,right in zip(knots,knots[1:]):
        lines={(risk(p,left), risk(p,right)) for p in pieces}
        for (u,v),(s,t) in combinations(lines,2):
            a=s-u;b=t-v
            if a*b<0:
                pts.add(left+(right-left)*a/(a-b))
    return normalize((x,max(risk(p,x) for p in pieces)) for x in sorted(pts))
def maxof(rows):return maximum(tuple(sorted(set(rows))))
def cells_for(up):
    return tuple(c for c in [tuple(up),tuple(i for i in range(3) if i not in up)] if c)
def alternatives(kind):return tuple(masks) if kind=="mixed" else (kind,)
vertices=0
def cell_envelope(origin,meth,cap,kind,cells):
    global vertices
    pieces=set()
    base_risk=sum(mass[i]*events[origin,meth,cap,i,"base"] for i in mass)
    weights={c:sum(mass[i] for i in c) for c in cells}
    for families in product(alternatives(kind),repeat=len(cells)):
        increments={}
        for c,family in zip(cells,families):
            increments[c]=sum(mass[i]*(sum(F(events[origin,meth,cap,i,k],2) for k in masks[family])-events[origin,meth,cap,i,"base"]) for i in c)
        for order in permutations(cells):
            x,y=F(0),base_risk
            points=[(x,y)]
            for c in order:
                x+=weights[c];y+=increments[c]
                points.append((x,y))
            pieces.add(normalize(points));vertices+=1
    return maxof(pieces)
def intervals(curve):
    runs=[]
    for (a,b),(c,d) in zip(curve,curve[1:]):
        if min(b,d)>threshold:continue
        l,r=a,c
        if max(b,d)>threshold:
            cut=a+(c-a)*(threshold-b)/(d-b)
            if d>b:r=cut
            else:l=cut
        if runs and runs[-1][1]==l:runs[-1]=(runs[-1][0],r)
        else:runs.append((l,r))
    return runs
old=load(annual/"information_series/result.json.gz")["risk_rows"]
oldmix=load(annual/"information_series/family_composition/result.json")["risks_by_calendar"]
controls=(F(1,50),F(1,20),F(1,2),F(97,100))
eq=[0]*4
changed={}
profiles={}
envs={}
legacy=0
for meth,cap,kind in product(methods,caps,kinds):
    key=f"{meth}/{cap}/{kind}"
    backing={}
    perfect={}
    for origin in allbooks:
        for up in groups[-1]:
            backing[origin,up]=cell_envelope(origin,meth,cap,kind,cells_for(up))
        perfect[origin]=cell_envelope(origin,meth,cap,kind,((0,),(1,),(2,)))
        for info,indep in [("full_path",perfect[origin]),("first_sign",backing[origin,(2,)])]:
            local=f"{origin}/{meth}/{cap}/1/5/{info}"
            frozen=old[local+"/"+kind]["upper"] if kind!="mixed" else oldmix[local]["mixed_family_risk"]
            assert indep==readcurve(frozen)
            legacy+=1
    full=maxof(perfect.values())
    earlier=None
    for s,allowed in enumerate([*groups,None]):
        if allowed is None: envelope=full
        else:envelope=maxof(v for (o,up),v in backing.items() if up in allowed)
        idx=actual["curve_index"][key]
        desc=actual["curves"][idx["by_partition_set"][s] if allowed is not None else idx["full_path"]]
        assert envelope==readcurve(desc["upper"]), (key,s)
        admissible=intervals(envelope)
        assert [tuple(map(F,a)) for a in desc["fixed_q_closed_intervals"]]==admissible
        guaranteed=admissible[0][1] if admissible and admissible[0][0]==0 else None
        assert (str(guaranteed) if guaranteed is not None else None)==desc["uncertain_q_through"]
        for q in controls:
            r=risk(envelope,q)
            assert r==F(desc["control_risk"][str(q)])
            if s<4 and r<=threshold:profiles.setdefault((meth,kind,q,s),[]).append(cap)
        if s==4:continue
        eq[s]+=envelope==full
        assert all(risk(envelope,x)<=risk(full,x) for x,y in envelope+full)
        if earlier is not None:
            diffs=[risk(envelope,x)-risk(earlier,x) for x,y in envelope+earlier]
            assert min(diffs)>=0
            if max(diffs)>0:changed[key,s]=max(diffs)
        envs[key,s]=envelope
        earlier=envelope
assert eq==actual["full_path_equal_curves_by_partition_set"]==[16,20,30,30]
assert len(changed)==len(actual["transition_laws"])==16
assert set((z["method_cap_family"],z["partition_set"]) for z in actual["transition_laws"])==set(changed)
for meth,kind,q,s in product(methods,kinds,controls,range(4)):
    assert profiles.get((meth,kind,q,s),[]) == actual["passing_caps_by_partition_set"][meth+"/"+kind][str(q)][s]
for rec in actual["transition_laws"]:
    key=rec["method_cap_family"]
    meth,cap,kind=key.split("/");cap=int(cap)
    origin=rec["calendar_origin"];stage_id=rec["partition_set"];up=tuple(rec["up_modes"]);q=F(rec["q"]);assert up in groups[stage_id]
    acc_risk=F(0); refusal=F(0);day_prob=Counter(); date_maps=[]
    for i in range(3):
        label="up" if i in up else "other"
        family=rec["family_by_cell"][label];assert family in alternatives(kind)
        cell=[j for j in range(3) if (j in up)==(i in up)]
        proportion=F(rec["mass_by_cell"][label])/sum(mass[j] for j in cell)
        assert 0<=proportion<=1
        probs={"base":(1-proportion)*mass[i],**{mask:proportion*mass[i]/2 for mask in masks[family]}}
        assert sum(probs.values())==mass[i]
        for mask,p in probs.items():
            acc_risk+=events[origin,meth,cap,i,mask]*p
            if mask!="base":refusal+=p
            for day in date_masks[origin,i][mask]:day_prob[day]+=p
    assert refusal==q and sum(F(x) for x in rec["mass_by_cell"].values())==q
    assert len(day_prob)==4 and all(v==q/2 for v in day_prob.values())
    assert {str(i+1):str(day_prob[day]) for i,day in enumerate(sorted(day_prob))}==rec["per_date_refusal_mass"]
    prev=risk(envs[key,stage_id-1],q)
    assert acc_risk==F(rec["exceedance"])==risk(envs[key,stage_id],q)
    assert prev==F(rec["previous_risk"]) and acc_risk-prev==changed[key,stage_id]
def compact(k,s):
    return [[str(a),str(b)] for a,b in intervals(envs[k,s])]
summary={"protocol_sha256":pland,"result_sha256":resd,"thresholds_mode_order":{str(k):str(v) for k,v in sorted(bound.items(),key=lambda x:x[1])},"price_partitions":len(groups),"strict_loss_flags":decs,"positive_flags":sum(events.values()),"entire_frozen_reference_curves":legacy,"full_and_binary_aggregate_curves":len(envs)+30,"vertex_chains":vertices,"admission_closed_interval_and_prefix_comparisons":150,"control_risks":600,"cap_set_comparisons":96,"changing_witnesses":len(changed),"full_path_matches":eq,"selected_admission":{k:[compact(k,0),compact(k,1)] for k in ["kelly/60/series","kelly/80/series","kelly/80/separated","kelly/80/mixed"]},"PASS":True}
print(json.dumps(summary,ensure_ascii=False,indent=2))
