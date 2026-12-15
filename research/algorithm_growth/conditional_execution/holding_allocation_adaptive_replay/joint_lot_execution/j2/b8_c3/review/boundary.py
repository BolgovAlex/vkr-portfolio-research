"""Independent exact proof on [0,1] for both signed manifests."""
import itertools
import json
import math
import sys
from fractions import Fraction as Q
from hashlib import file_digest
from pathlib import Path

EXPECTED={
    "decimal":"bf2ceb88344bb2cb85d3642089356d2e1209894d8ce89228aaf7f12df5f4ec86",
    "binary64":"83192cc059f3471a4689ead5230f64100ff168e989c6a236f0900db1d834d7a2",
}

def must(test, why):
    if not test:
        raise ValueError(why)

def checksum(path):
    with path.open("rb") as stream:
        return file_digest(stream,"sha256").hexdigest()

def line_set(q,m,h,j):
    terms=[(i,(a-b)*before,(a-b)*(after-before))
           for i,(a,b,before,after) in enumerate(zip(q,m,h,j),1) if a!=b]
    s0=sum(a for _,a,_ in terms)
    s1=sum(b for _,_,b in terms)
    return [(0,s0,s1)]+[(i,s0-a,s1-b) for i,a,b in terms]

def min_info(lines, point):
    return min((a*point.denominator + b*point.numerator, idx) for idx,a,b in lines)

def pieces(lines):
    changes={Q(0),Q(1)}
    for (_,a,b),(_,c,d) in itertools.combinations(lines,2):
        if b!=d:
            t=Q(c-a,b-d)
            if 0<t<1:
                changes.add(t)
    cmap={idx:(a,b) for idx,a,b in lines}
    steps=[]
    changes=sorted(changes)
    for left,right in itertools.pairwise(changes):
        line=cmap[min_info(lines,(left+right)/2)[1]]
        if steps and steps[-1][2:]==line:
            steps[-1]=(steps[-1][0],right,*line)
        else:
            steps.append((left,right,*line))
    return steps

def can_contend(lines, segment, margin):
    left,right,a0,b0=segment
    for _,a,b in lines:
        a+=margin-a0
        b-=b0
        good_left=a*left.denominator+b*left.numerator>=0
        good_right=a*right.denominator+b*right.numerator>=0
        if not (good_left or good_right):
            return False
        if not good_left:
            left=Q(-a,b)
        elif not good_right:
            right=Q(-a,b)
    return True

def choose(models,t,e):
    scores={i:min_info(lines,t) for i,lines in models.items()}
    ceiling=max(v for v,mask in scores.values())
    margin=e*t.denominator
    allowed=[i for i,(v,_) in scores.items() if v>margin and ceiling-v<=margin]
    winner=min(allowed) if allowed else None
    return winner,scores,ceiling

def add_root(points, base, slope, left, right):
    if slope:
        x=Q(-base,slope)
        if left<x<right:
            points.add(x)

def inspect(models,segments,margin,unit,expected_winner):
    pts={Q(0),Q(1)}
    for left,right,a,b in segments:
        pts.update((left,right))
        add_root(pts,a-margin,b,left,right)
    for a,b in itertools.combinations(segments,2):
        lo=max(a[0],b[0])
        hi=min(a[1],b[1])
        if lo>=hi:
            continue
        base,slope=a[2]-b[2],a[3]-b[3]
        for gap in (0,-margin,margin):
            add_root(pts,base-gap,slope,lo,hi)
    pts=sorted(pts)
    def selection(t):
        return choose(models,t,margin)[0]
    must(selection(Q(1))==expected_winner,"winner at t=1")
    edge=Q(0)
    closed=True
    for i in range(len(pts)-1,-1,-1):
        right=pts[i]
        if selection(right)!=expected_winner:
            edge=right
            closed=False
            break
        if i and selection((pts[i-1]+right)/2)!=expected_winner:
            edge=right
            break
    pos=pts.index(edge)
    near={"at":edge,"t0":Q(0),"t1":Q(1)}
    if pos:
        near["left_interval"]=(pts[pos-1]+edge)/2
    if pos+1<len(pts):
        near["right_interval"]=(edge+pts[pos+1])/2
    selected_other=None
    for label in ("at","left_interval"):
        if label in near:
            candidate=selection(near[label])
            if candidate!=expected_winner:
                selected_other=candidate
                break
    proof={}
    for label,point in near.items():
        rank,scores,maximum=choose(models,point,margin)
        relevant={}
        for i in {expected_winner,selected_other,rank} - {None}:
            cents,mask=scores[i]
            lines=models[i]
            tied=[ident for ident,a,b in lines if a*point.denominator+b*point.numerator==cents]
            relevant[i]={"mask":mask,"score_usd":str(Q(cents,point.denominator*unit)),"tied_representatives":tied}
        proof[label]={"t":str(point),"winner":rank,"fallback":rank is None,
                     "G_usd":str(Q(maximum,point.denominator*unit)),"relevant":relevant}
    return {
        "domain":["0","1"],"left":str(edge),"closed":closed,"right":"1","right_closed":True,
        "endpoint_winner":expected_winner,"competing_rank":selected_other,
        "arrangement_cells":2*len(pts)-1,"witness_details":proof,
        "adjacent_endpoints":[str(pts[pos-1]) if pos else None,str(pts[pos+1]) if pos+1<len(pts) else None],
    }

def audit(root):
    contracts={}
    for key,pin in EXPECTED.items():
        source=root/(key+".independent.json")
        must(checksum(source)==pin, "manifest hash "+key)
        contracts[key]=json.loads(source.read_bytes())
    common=contracts["decimal"]
    other=contracts["binary64"]
    must(
        {k:v for k,v in common.items() if k not in {"threshold","unit","H","J","e"}}
        =={k:v for k,v in other.items() if k not in {"threshold","unit","H","J","e"}},
        "the two runs must use the exact same rows and geometry",
    )
    unit=math.lcm(*(x["unit"] for x in contracts.values()))
    coeff=lambda x,k:[v*(unit//x["unit"]) for v in x[k]]
    h,j=(coeff(common,k) for k in ("H","J"))
    must(h==coeff(other,"H") and j==coeff(other,"J"),"same coefficients")
    margins={k:v["e"]*(unit//v["unit"]) for k,v in contracts.items()}
    rows=root/"rows.independent.jsonl"
    must(rows.stat().st_size==common["bytes"] and checksum(rows)==common["rows_sha256"],"full input rows")
    w=common["J_rank"]
    with rows.open("rb") as stream:
        focus=next(itertools.islice(stream,common["count"]-1-w,None))
    w_lines=line_set(*json.loads(focus),h,j)
    w_pieces=pieces(w_lines)
    retained={}
    endpoint_scores={}
    fallback_witness=[]
    max_e=max(margins.values())
    with rows.open("rb") as stream:
        for index,raw in enumerate(stream):
            rank=common["count"]-1-index
            q,m=json.loads(raw)
            lines=line_set(q,m,h,j)
            score1=min(a+b for _,a,b in lines)
            if score1>min(margins.values()):
                endpoint_scores[rank]=score1
                if score1>max_e and min(a for _,a,_ in lines)>max_e:
                    fallback_witness.append(rank)
            if any(can_contend(lines,segment,max_e) for segment in w_pieces):
                retained[rank]=lines
    must(index+1==common["count"],"full row count")
    result={"scope":["0","1"],"rows":common["count"],"rows_sha256":common["rows_sha256"],
            "retained":len(retained),"excluded":common["count"]-len(retained),"w_min_segments":len(w_pieces),
            "positive_endpoints_witness_count":len(fallback_witness),
            "positive_endpoints_witness_rank":min(fallback_witness,default=None),
            "screen":"For each segment of the exact lower envelope of J, intersect all closed linear inequalities D_i >= D_J - e_max. A row is excluded only if every intersection is empty.",
            "checks":{}}
    segments=[seg for lines in retained.values() for seg in pieces(lines)]
    for label,e in margins.items():
        full_max=max(endpoint_scores.values())
        winner=min(rank for rank,score in endpoint_scores.items() if score>e and full_max-score<=e)
        must(winner==w,"whole list endpoint")
        result["checks"][label]=inspect(retained,segments,e,unit,w)
        result["checks"][label]["full_endpoint_score_usd"]=str(Q(full_max,unit))
    return result

if __name__=="__main__":
    print(json.dumps(audit(Path(sys.argv[1])),indent=2,sort_keys=True))
