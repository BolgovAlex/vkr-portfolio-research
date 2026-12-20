"""Независимая точная сверка R21. Аргументы ROOT и каталог с input/DATE и DATE/targets.csv."""

import csv, hashlib, json, struct, sys
from fractions import Fraction as Q
from pathlib import Path
from collections import Counter
if not __debug__:
    raise RuntimeError('Запустить без -O')
ROOT = Path(sys.argv[1])
BASE = Path(sys.argv[2])
FEE, CAP, LIM = Q(3,10000), Q(4,5), Q(1,10)
CASES = ("separate/exact","separate/binary64","once/exact","once/binary64")
DAYS = ("2019-12-31","2020-01-31")
def rows(path):
    with path.open(newline="") as stream:
        return list(csv.DictReader(stream))
def solve(a, b):
    M = [list(map(Q, r)) + [Q(v)] for r, v in zip(a,b,strict=True)]
    for i in range(len(M)):
        j = next(k for k in range(i,len(M)) if M[k][i])
        M[i], M[j] = M[j], M[i]
        p = M[i][i]; M[i] = [v/p for v in M[i]]
        for k,r in enumerate(M):
            if k != i and r[i]:
                z = r[i]
                M[k] = [x-z*y for x,y in zip(r,M[i],strict=True)]
    ans = [r[-1] for r in M]
    assert all(sum(x*y for x,y in zip(r,ans,strict=True)) == v for r,v in zip(a,b,strict=True))
    return ans
def scenario(x, q, once):
    a,b,c = q
    knot = (0.,0.05,0.5,0.95,1.)
    val = (max(-1., a+(a-b)/6),a,b,c,c+(c-b)/6)
    if x in knot: return val[knot.index(x)]
    i = next(i for i in range(4) if x < knot[i+1])
    d = x-knot[i]
    s = (val[i+1]-val[i])/(knot[i+1]-knot[i])
    return float(Q(d)*Q(s)+Q(val[i])) if once else d*s+val[i]
def covariance(matrix):
    means = [sum(col)/60 for col in zip(*matrix)]
    centered = [tuple(z-m for z,m in zip(row,means)) for row in matrix]
    cols = list(zip(*centered))
    cov = [[sum(a*b for a,b in zip(u,v))/60 for v in cols] for u in cols]
    diagonal=[]; lower={}
    for i in range(len(cols)):
        for j in range(i):
            lower[i,j]=(cov[i][j]-sum(lower[i,k]*lower[j,k]*diagonal[k] for k in range(j)))/diagonal[j]
        diagonal.append(cov[i][i]-sum(lower[i,k]**2*diagonal[k] for k in range(i)))
        assert diagonal[i]>0
    return means,cov
def one_case(names,matrix,diag,case,kind,account):
    m,cov = covariance(matrix)
    current = {k: (u if case.endswith("/exact") else Q(float(u))) for k,u in account.items()}
    moving = [i for i,k in enumerate(names) if kind[k] not in ("hold","zero")]
    x0 = [current[k] if kind[k] == "hold" else Q(0) for k in names]
    s = [1 if kind[names[i]].endswith("buy") else -1 for i in moving]
    fixed_exit = sum(u for k,u in current.items() if k not in names)
    offset = fixed_exit + sum(current[k] for k in names if kind[k]=="zero") - sum(si*current[names[i]] for si,i in zip(s,moving))
    constraints=[]
    if diag["risky_active"]: constraints.append((CAP,[1]*len(names)))
    for i,k in enumerate(names):
        if kind[k].startswith("top_"): constraints.append((LIM,[int(j==i) for j in range(len(names))]))
    A = [[c[i]+r*FEE*sign for i,sign in zip(moving,s)] for r,c in constraints]
    b = [r*(1-FEE*offset)-sum(a*w for a,w in zip(c,x0)) for r,c in constraints]
    G = [[3*cov[i][j] for j in moving] for i in moving]
    f = [m[i]-sum(3*cov[i][j]*x0[j] for j in range(len(names)))-FEE*sign for i,sign in zip(moving,s)]
    system=[g+[r[i] for r in A] for i,g in enumerate(G)] + [a+[0]*len(A) for a in A]
    ans=solve(system,f+b)
    y=ans[len(moving):]
    assert min(y,default=0)>=0
    for i,z in zip(moving,ans[:len(moving)]): x0[i]=z
    weights = dict(zip(names,x0))
    turnover = fixed_exit+sum(abs(w-current[k]) for k,w in weights.items())
    K=1-FEE*turnover
    assert min(x0)>=0 and K>0 and max(x0)<=LIM*K and sum(x0)<=CAP*K
    assert (sum(x0)==CAP*K) is diag["risky_active"]
    gross=min(K+sum(z*w for z,w in zip(row,x0)) for row in matrix)
    assert gross>=Q(1,10**9)
    bounds = {"capital": K, "turnover": turnover, "exit_turnover": fixed_exit, "gross_min": gross}
    assert all(Q(diag["cases"][case][k])==v for k,v in bounds.items())
    fee_eff=FEE*(1+sum(r*dual for (r,c),dual in zip(constraints,y)))
    details={}
    for i,k in enumerate(names):
        w=x0[i]
        assert (w==LIM*K) is kind[k].startswith("top_")
        residual=m[i]-sum(3*c*x for c,x in zip(cov[i],x0))-sum(c[i]*dual for (r,c),dual in zip(constraints,y))
        if kind[k]=="hold":
            assert w==current[k] and w>0
            slack=fee_eff-abs(residual)
            assert slack>=0 and Q(diag["coordinates"][k]["hold_slack"][case])==slack
            details[k]=(w,slack>0)
        elif kind[k]=="zero":
            assert w==0 and residual<=fee_eff*(-1 if current[k]>0 else 1)
            details[k]=(w,False)
        else:
            sign=1 if kind[k].endswith("buy") else -1
            assert sign*(w-current[k])>0 and residual==fee_eff*sign
            details[k]=(w,False)
    details.update({k:(Q(0),False) for k in current if k not in details})
    return details
answer={}
for day in DAYS:
    folder=BASE/"input"/day
    state,=rows(folder/"state.csv")
    held={r["security_id"]: (int(r["held_shares"]),Q(r["mark_usd"])) for r in rows(folder/"holdings.csv")}
    eq=sum(h*p for h,p in held.values())
    nav=Q(state["nav_usd"])
    assert nav==eq+sum(Q(state[key]) for key in ("settled_usd","unsettled_usd","rights_usd"))
    account={k:h*p/nav for k,(h,p) in held.items()}
    archivesize=len(held)
    fc=json.loads((folder/"forecast.json").read_bytes()); names=fc["ids"]; quant=fc["forecasts"]["history"]
    faces=json.loads((folder/"faces.json").read_bytes()); diag=json.loads((BASE/day/"diagnostics.json").read_bytes())
    match={}
    for case in CASES:
        frame=[[scenario(r,q,case.startswith("once/")) for r,q in zip(row,quant)] for row in fc["ranks"]]
        digest=hashlib.sha256(b"".join(struct.pack("<16d",*row) for row in frame)).hexdigest()
        assert digest==diag["cases"][case]["matrix_sha256"]
        case_answer=one_case(names,[list(map(Q,row)) for row in frame],diag,case,faces["positions"][case],account)
        match[case]=case_answer
    for k,(h,p) in held.items():
        qtys={case:(w*nav/p).__floor__() for case in CASES for w,_ in [match[case][k]]}
        assert qtys==diag["coordinates"][k]["mechanical_lots"]
        if h>0 and all(match[case][k][1] for case in CASES):
            assert all(match[case][k][0]==account[k] for case in CASES if case.endswith("/exact"))
            answer[day,k] = "HOLD",h
        else:
            assert len(set(qtys.values()))==1
            answer[day,k]="CELL",next(iter(qtys.values()))
    actual = {(r["signal"],r["security_id"]):(r["rule_status"],int(r["target_shares"])) for r in rows(BASE/day/"targets.csv")}
    assert actual=={k:v for k,v in answer.items() if k[0]==day}
    print(day,nav,len(held),len(names),Counter(r[0] for r in actual.values()), "4 exact KKT")
    for (_,sid),(status,q) in actual.items():
        if status=="HOLD": print(sid,q, [diag["coordinates"][sid]["mechanical_lots"][k] for k in CASES])
expected=ROOT/"research/hq_reviews/r20/prefix/expected_targets.csv"
if not expected.is_file():
    import subprocess
    data=subprocess.run(["git","show","HEAD:research/hq_reviews/r20/prefix/expected_targets.csv"],cwd=ROOT,check=True,capture_output=True).stdout
else: data=expected.read_bytes()
pin=json.loads((ROOT/"research/hq_reviews/r21/results/sol_1/manifest.json").read_bytes())["check_only"]["sha256"]
assert hashlib.sha256(data).hexdigest()==pin
reference={(r["signal"],r["security_id"]):(r["rule_status"],int(r["target_shares"])) for r in csv.DictReader(data.decode().splitlines()) if r["model"]=="M" and r["signal"] in DAYS}
assert answer==reference
print("PASS independent KKT, 36 keyed reference matches, 4 HOLD/32 CELL, 8 exact certificates")
