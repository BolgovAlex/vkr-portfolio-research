"""Recheck all 28 masks on both sides of the two exact B8 boundaries."""
import json
import sys
from fractions import Fraction as Q
from hashlib import file_digest
from pathlib import Path

PINS={
    "decimal":"bf2ceb88344bb2cb85d3642089356d2e1209894d8ce89228aaf7f12df5f4ec86",
    "binary64":"83192cc059f3471a4689ead5230f64100ff168e989c6a236f0900db1d834d7a2",
}
BOUNDS={"decimal":"6345679065057466759836/9299583826569033203125",
        "binary64":"436071744885338817505643/639062534424392535900160"}
FALLBACK_WITNESS=5160

def check(ok,what):
    if not ok:
        raise ValueError(what)

def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream,"sha256").hexdigest()

def exact_masks(q,m,h,j,t,unit):
    components=[(a-b)*(before+t*(after-before))/unit
                for a,b,before,after in zip(q,m,h,j)]
    totals=[sum((value for idx,value in enumerate(components,1) if idx!=n),Q(0))
            for n in range(28)]
    score=min(totals)
    return score,[i for i,total in enumerate(totals) if total==score]

def audit(root,name):
    path=root/(name+".independent.json")
    check(digest(path)==PINS[name],"trusted manifest bytes")
    contract=json.loads(path.read_bytes())
    rows=root/"rows.independent.jsonl"
    check(digest(rows)==contract["rows_sha256"],"trusted full stream")
    ranks={"F":contract["F_rank"],"J":contract["J_rank"],"positive":FALLBACK_WITNESS}
    indices={contract["count"]-1-v:k for k,v in ranks.items()}
    few={}
    with rows.open("rb") as file:
        for i,raw in enumerate(file):
            if i in indices:
                few[indices[i]]=json.loads(raw)
    check(set(few)==set(ranks),"known witnesses")
    h,j,unit=(contract[key] for key in ("H","J","unit"))
    margin=Q(contract["e"],unit)
    edge=Q(BOUNDS[name])
    offset=Q(1,10**12)
    cases={}
    for label,t in (
        ("t0",Q(0)),("pinned_guard",Q(17,25)),("immediate_left",edge-offset),
        ("boundary",edge),("immediate_right",edge+offset),("t1",Q(1)),
    ):
        scores={role:exact_masks(*vectors,h,j,t,unit) for role,vectors in few.items()}
        lf,lj,alt=(scores[n][0] for n in ("F","J","positive"))
        maximum=max(lf,lj)
        check(alt<maximum-margin,"witness of positivity cannot affect the two-row comparison")
        front=[(ranks[k],k) for k,(v,_) in scores.items() if v>margin and maximum-v<=margin]
        winner=min(front)[1]
        cases[label]={"t":str(t),"winner":winner,"D_F_minus_D_J_usd":str(lf-lj),
                      "masks_active":{role:masks for role,(_,masks) in scores.items()},
                      "scores_usd":{role:str(score) for role,(score,_) in scores.items()}}
        check(winner==("F" if t<edge else "J"),"local winner")
        check(scores["J"][1]==[21] and scores["F"][1]==[7],"28-mask priorities")
        if t in (0,1):
            check(alt>margin,"strict positivity on both endpoints")
        if t==edge:
            check(lf-lj==margin and lf>margin and lj>margin, "inclusive band tie")
    guard=Q(cases["pinned_guard"]["D_F_minus_D_J_usd"])-margin
    check(guard>0,"guard positive checked across all masks")
    return {"ranks":ranks,"threshold_usd":str(margin),
            "guard_usd":str(guard),"checks":cases,"masks_checked":28}

if __name__=="__main__":
    print(json.dumps({tag:audit(Path(sys.argv[1]),tag) for tag in PINS},indent=2,sort_keys=True))
