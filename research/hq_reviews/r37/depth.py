"""Полный перебор хвостов продаж по цене лимита, суммы считаются в целых центах"""
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[3]))

from research.hq_reviews.r37.decision import X, Z, V, Q, index, rows, emit, require

SCENARIOS = {"AT":(0,"need_at_mark"),"BELOW":(-1,"need_cent_below"),"ABOVE":(1,"need_cent_above")}
KEY = ("model","security_id")


def feasible(width,qty,slack):
    # Каждая следующая акция в хвосте снижает чистую выручку строго на 9997 × (P - L) / 10000
    if not width:
        yield ()
        return
    step = 9997*width[0]
    for n in range(min(qty[0],slack//step)+1):
        for suffix in feasible(width[1:],qty[1:],slack-step*n):
            yield (n,)+suffix


def one(key,items,controls,ref,vectors):
    model,scenario = key
    shift,column = SCENARIOS[scenario]
    names = [x["symbol"] for x in items]
    qty = [int(x["shares"]) for x in items]
    marks = [int(100*Q(x["mark_usd"])) for x in items]
    limit = [int(x["sell_limit_cents"]) for x in items]
    price = [s+shift for s in marks]
    width = [p-l for p,l in zip(price,limit)]
    require(min(width)>0 and all(Q(x["mark_usd"])*100==s for x,s in zip(items,marks)),key)
    capital = sum(n*s for n,s in zip(qty,marks))
    first = sum(n*p for n,p in zip(qty,price))
    slack = 9997*first-9990*capital
    def loss(d):
        return Q(10000)-Q(9997*(first-sum(a*b for a,b in zip(width,d))),capital)
    def personal(i,d):
        return Q(10000)-Q(9997*(price[i]*qty[i]-width[i]*d),marks[i]*qty[i])
    def violations(d):
        return tuple(i for i,v in enumerate(d) if personal(i,v)>10)
    private = tuple(qty[i]-int(controls[model,x["security_id"]][column]) for i,x in enumerate(items))
    require(all(personal(i,n)<=10<personal(i,n+1) for i,n in enumerate(private)),key,"individual")
    possible = list(feasible(width,qty,slack))
    radius = max(map(sum,possible))
    border = [d for d in possible if sum(d)==radius]
    counts = [len(violations(d)) for d in border]
    minimum = sum(qty)-radius
    require(ref["status"]=="PASS" and int(ref["min_total_k"])==minimum and
            int(ref["sum_individual_min_k"])==sum(qty)-sum(private) and
            int(ref["counter_difference"])==radius-sum(private) and
            (min(counts),max(counts))==(int(ref["min_violations"]),int(ref["max_violations"])),key)
    # При еще одной акции вне первой цены достаточно проверить минимальную потерю по всем хвостам
    cost = sum(sorted(w for n,w in zip(qty,width) for _ in range(n))[:radius+1])
    best = 10000-Q(9997*(first-cost),capital)
    require(minimum>0 and best>10 and best==Q(ref["best_one_less_loss_bps"]),key,"one fewer")
    for mode in ("MIN_VIOLATIONS","MAX_VIOLATIONS","ONE_LESS","INDIVIDUAL_MINIMA"):
        group = [vectors[model,scenario,mode,x["security_id"]] for x in items]
        d = tuple(qty[i]-int(r["first_shares"]) for i,r in enumerate(group))
        for i,r in enumerate(group):
            require(r["symbol"]==names[i] and int(r["quantity"])==qty[i] and 0<=d[i]<=qty[i] and
                    Q(r["mark_usd"])*100==marks[i] and Q(r["limit_usd"])*100==limit[i] and
                    Q(r["assumed_first_price_usd"])*100==price[i] and int(r["individual_min_k"])==qty[i]-private[i]
                    and Q(r["personal_loss_bps"])==personal(i,d[i]) and
                    r["personal_exceeds_10_bps"]==("YES" if personal(i,d[i])>10 else "NO") and
                    int(r["total_first_shares"])==sum(qty)-sum(d) and Q(r["book_loss_bps"])==loss(d) and
                    all(r[f"actual_{k}"]=="UNKNOWN" for k in ("first_price","depth","execution","slippage")),key,mode)
        if mode=="ONE_LESS":
            require(sum(d)==radius+1 and loss(d)==best,key,mode)
        elif mode=="INDIVIDUAL_MINIMA":
            require(d==private and not violations(d),key,mode)
        else:
            extreme = min(counts) if mode.startswith("MIN") else max(counts)
            require(d in border and len(violations(d))==extreme and
                    loss(d)==Q(ref["loss_"+mode.lower()+"_bps"]),key,mode)
    worst,i,tail = max((personal(i,d[i]),i,d) for d in border for i in violations(d))
    return dict(model=model,scenario=scenario,shares=sum(qty),separate_minimum=sum(qty)-sum(private),
                package_minimum=minimum,feasible_vectors=len(possible),boundary_vectors=len(border),
                min_excess_count=min(counts),max_excess_count=max(counts),max_loss_symbol=names[i],
                max_loss_first=qty[i]-tail[i],max_loss_total=qty[i],max_personal_bp=str(worst),
                same_vector_package_bp=str(loss(tail)),best_one_less_bp=str(best),
                tail_vector="|".join(f"{n}={v}" for n,v in zip(names,tail)),actual_slippage="UNKNOWN")


def run(out):
    positions = index(rows(X/"r35/inputs/limits.csv"),KEY)
    controls = index(rows(Z/"inputs/depth.csv"),KEY)
    summary = index(rows(V/"comparison.csv"),("model","scenario"))
    vectors = index(rows(V/"vectors.csv"),("model","scenario","witness","security_id"))
    require(len(positions)==11 and positions.keys()==controls.keys() and len(summary)==9 and len(vectors)==132,"keys")
    result = []
    for model in "HBM":
        items = [r for (m,_),r in positions.items() if m==model]
        for scenario in SCENARIOS:
            key = model,scenario
            result.append(one(key,items,controls,summary[key],vectors))
    emit(out/"depth.csv",result)
    print("MATCH 9 minima, 132 witness rows,",sum(r["boundary_vectors"] for r in result),"boundary vectors")


if __name__=="__main__":
    run(Path(sys.argv[1]))
