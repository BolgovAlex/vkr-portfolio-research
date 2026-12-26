"""Достижимость номинала в центах и различие между минимумом и гарантией"""
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[3]))

from research.hq_reviews.r38.joint import X, Z, V, Q, index, rows, emit, require, text

KEY = ("model","scenario","criterion")
SHIFT = {"BELOW":-1,"AT":0,"ABOVE":1}


def frontier(items,scenario):
    q = tuple(int(r["shares"]) for r in items)
    s = tuple(int(100*Q(r["mark_usd"])) for r in items)
    l = tuple(int(r["sell_limit_cents"]) for r in items)
    p = tuple(v+SHIFT[scenario] for v in s)
    indices = range(len(q))
    require(all(p[i]>l[i]>0 and Q(items[i]["mark_usd"])*100==s[i] for i in indices),"cents")
    def nominal(k):
        return sum(a*b for a,b in zip(s,k))
    def loss(k):
        return [10000*q[i]*s[i]-9997*(k[i]*p[i]+(q[i]-k[i])*l[i]) for i in indices]
    full = nominal(q)
    def cases(k,start,cutoff):
        amount = nominal(k)
        if cutoff is not None and amount<cutoff:
            return
        costs = loss(k)
        book = sum(costs)<=10*full
        personal = all(costs[i]<=10*q[i]*s[i] for i in indices)
        yield amount,k,book,personal
        # Каждый следующий шаг снижает D и ухудшает выручку. За первым отказом
        # по книге нет проходов и нет более дорогого нарушения ни одного критерия
        if not book and cutoff is None:
            return
        for i in range(start,len(q)):
            if k[i]:
                yield from cases(k[:i]+(k[i]-1,)+k[i+1:],i,cutoff)
    near = list(cases(q,0,None))
    # Для проверки совпадений D нужны также отказы внутри достижимой зоны
    cutoff = min(d for d,k,b,_ in near if b)
    all_high = list(cases(q,0,cutoff))
    return q,s,l,p,nominal,loss,near,all_high


def run(out):
    positions = index(rows(X/"r35/inputs/limits.csv"),("model","security_id"))
    previous = index(rows(Z/"inputs/depth.csv"),("model","scenario"))
    limits = index(rows(V/"boundaries.csv"),KEY)
    vectors = index(rows(V/"vectors.csv"),KEY+("point","security_id"))
    require((len(positions),len(previous),len(limits),len(vectors))==(11,9,18,198),"coverage")
    result = []
    for model in "HBM":
        items = [r for (m,_),r in positions.items() if m==model]
        ids = [r["security_id"] for r in items]
        for scenario in SHIFT:
            q,s,l,p,nominal,loss,near,all_high = frontier(items,scenario)
            ref = previous[model,scenario]
            require(sum(b for _,_,b,_ in near)==int(ref["feasible_vectors"]) and
                    min(sum(k) for _,k,b,_ in near if b)==int(ref["package_minimum"]),model,scenario)
            for criterion,col in (("BOOK",2),("PERSONAL",3)):
                key = model,scenario,criterion
                row = limits[key]
                first = min(t[0] for t in near if t[col])
                last_bad = max(t[0] for t in near if not t[col])
                guarantee = min(t[0] for t in near if t[0]>last_bad)
                passed = {t[0] for t in all_high if t[col]}
                failed = {t[0] for t in all_high if not t[col]}
                require(min(passed)==first and min(d for d in passed if d>last_bad)==guarantee and
                        not any(d>=guarantee for d in failed),key,"guarantee")
                require((first,last_bad,guarantee,guarantee)==tuple(int(row[k]) for k in
                        ("min_pass_D_cents","max_violation_D_cents","next_D_cents","guarantee_from_D_cents")),key)
                for name,d in (("MIN_PASS",first),("MAX_VIOLATION",last_bad),("NEXT_D",guarantee)):
                    w = [vectors[*key,name,sid] for sid in ids]
                    k = tuple(int(v["first_shares"]) for v in w)
                    costs = loss(k)
                    ok = [costs[i]<=10*q[i]*s[i] for i in range(len(k))]
                    book = Q(sum(costs),nominal(q))
                    require(nominal(k)==d and (book<=10 if criterion=="BOOK" else all(ok))==(name!="MAX_VIOLATION"),key,name)
                    for i,v in enumerate(w):
                        require(0<=k[i]<=q[i] and (q[i],s[i],l[i],p[i],d)==tuple(int(v[f]) for f in
                                ("quantity","mark_cents","limit_cents","assumed_first_price_cents","D_cents"))
                                and Q(v["personal_loss_bps"])==Q(costs[i],q[i]*s[i])
                                and Q(v["book_loss_bps"])==book and v["actual_slippage"]=="UNKNOWN",key,name,ids[i])
                result.append(dict(model=model,scenario=scenario,criterion=criterion,
                                   minimum_usd=text(Q(first,100)),largest_failure_usd=text(Q(last_bad,100)),
                                   guarantee_usd=text(Q(guarantee,100)),gap_usd=text(Q(guarantee-first,100)),
                                   below_guarantee_passes=len([d for d in passed if d<guarantee]),
                                   equal_D_different_outcome=len(passed&failed),actual_depth="UNKNOWN"))
    emit(out/"depth.csv",result)
    print("MATCH 18 boundaries, 198 witness rows, same D with both outcomes",
          sum(r["equal_D_different_outcome"] for r in result))


if __name__=="__main__":
    run(Path(sys.argv[1]))
