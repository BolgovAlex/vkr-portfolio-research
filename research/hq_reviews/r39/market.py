"""Совместное влияние двух разных источников неопределенности на NAV"""
from collections import defaultdict
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[3]))
from research.hq_reviews.r39.joint import Q, X, V, W, index, rows, text, require, emit

PAIRS = ("H-B","H-M","B-M")
SHIFT = {"BELOW":-1, "AT":0, "ABOVE":1}
MICRO = 10**6


def rights(nav):
    # Если x и y - суммы прав, общая доля списания двигает разность на y-x
    # Раздельные доли расширяют каждый край на delta * min(x,y)
    events = defaultdict(dict)
    for r in rows(X/"r37/results/terra_b/output/rights.csv"):
        key = r["security_id"],r["origin"],r["symbol"]
        events[key][r["model"]] = Q(r["amount_usd"])
    require(len(events)==6 and all(len(e)==3 for e in events.values()),"rights")
    ref = index(rows(W/"curves.csv"), ("pair","scope"))
    vectors = defaultdict(list)
    for item in rows(W/"witnesses.csv"):
        vectors[item["pair"],item["scope"],item["target"]].append(item)
    require(len(ref)==6 and len(vectors)==28,"coverage")
    result = {}
    for pair in PAIRS:
        a,b = pair.split("-")
        base = nav[a]-nav[b]
        for scope in ("FE_ONLY","ALL_EVENTS"):
            selected = {i:e for i,e in events.items() if scope=="ALL_EVENTS" or i[2]=="FE"}
            low = sum(min(0,e[b]-e[a]) for e in selected.values())
            high = sum(max(0,e[b]-e[a]) for e in selected.values())
            slope = sum(min(e[a],e[b]) for e in selected.values())
            r = ref[pair,scope]
            require((base,base+low,-slope,base+high,slope)==tuple(Q(r[name+"_usd"]) for name in
                    ("baseline","lower_intercept","lower_delta_coefficient","upper_intercept","upper_delta_coefficient")),
                    pair,scope)
            require((pair=="H-M")== (r["tie_status"]=="REACHABLE"),pair)
            targets = {"LOWER_D0":base+low,"UPPER_D0":base+high,
                       "LOWER_D1":base+low-slope,"UPPER_D1":base+high+slope}
            if pair=="H-M":
                tie = -(base+high)/slope
                require(0<tie<1 and tie==Q(r["tie_delta_min"])==Q(r["strict_infimum_delta"])
                        and r["strict_infimum_attained"]=="NO",pair)
                targets.update(TIE_MIN=0,STRICT_SAMPLE=base+high+slope*Q(r["strict_sample_delta"]))
            else:
                require(base+high+slope<0 or base+low-slope>0,pair)
            for name,target in targets.items():
                sample = index(vectors.pop((pair,scope,name)),("security_id","origin","symbol","coefficient_model"))
                require(len(sample)==18,pair,name)
                d = Q(next(iter(sample.values()))["delta"])
                total = base
                require(0<=d<=1 and (name!="TIE_MIN" or d==tie),pair,name)
                for key,e in events.items():
                    coef = {}
                    for m in "HBM":
                        v = sample[*key,m]
                        coef[m] = Q(v["coefficient"])
                        require(Q(v["amount_usd"])==e[m] and Q(v["delta"])==d and 0<=coef[m]<=1
                                and Q(v["achieved_difference_usd"])==target and v["actual_credit"]=="UNKNOWN",key)
                    require(abs(coef[a]-coef[b])<=d,key)
                    if key in selected:
                        total += e[b]*coef[b]-e[a]*coef[a]
                    else:
                        require(coef[a]==coef[b]==0,key)
                require(total==target and (name!="STRICT_SAMPLE" or total>0),pair,name,total)
            result[pair,scope] = low,high,slope
    require(not vectors,"extra witness")
    return result


def extrema(assets,cap,common):
    # Потери в миллионных долях USD. Стартуем с полной первой цены
    size = len(assets)
    start = [sum(q[j]*(10000*s-9997*p) for q,s,p,l in assets) for j in (0,1)]
    room = [sum(q[j]*s*10 for q,s,p,l in assets)-start[j] for j in (0,1)]
    require(min(room)>=0,"first price cannot satisfy cap")
    def deltas(i):
        (a,b),s,p,l = assets[i]
        step = 9997*(p-l)
        require(step>0,"price order")
        if common:
            for d in range(max(a,b),-1,-1):
                yield max(0,a-d)*step,max(0,b-d)*step
        else:
            yield a*step,0
            yield 0,b*step
    if not cap:
        # Без ограничения по всей книге каждый выпуск отделим от остальных
        parts = [[y-x for x,y in deltas(i)] for i in range(size)]
        return tuple(start[1]-start[0]+sum(fn(block) for block in parts) for fn in (min,max))
    if not common:
        def worst(j,i,remaining):
            if i==size:
                return 0
            q,s,p,l = assets[i]
            step = 9997*(p-l)
            return max(k*step+worst(j,i+1,remaining-k*step) for k in range(min(q[j],remaining//step)+1))
        return start[1]-start[0]-worst(0,0,room[0]), start[1]-start[0]+worst(1,0,room[1])
    def shared(i,left,right):
        if i==size:
            yield start[1]-start[0]+(room[1]-right)-(room[0]-left)
            return
        for x,y in deltas(i):
            if x>left or y>right:
                break
            yield from shared(i+1,left-x,right-y)
    points = list(shared(0,*room))
    return min(points),max(points)


def compare(nav,curves):
    amounts = defaultdict(dict)
    prices = {}
    for r in rows(X/"r35/inputs/limits.csv"):
        i = r["security_id"]
        amounts[i][r["model"]] = int(r["shares"])
        mark = 100*Q(r["mark_usd"])
        price = int(mark),int(r["sell_limit_cents"])
        require(mark.denominator==1 and price==prices.setdefault(i,price),i)
    keys = ("pair","scenario","mode","cap")
    ref = index(rows(V/"comparisons.csv"),keys)
    w = index(rows(V/"witnesses.csv"),keys+("witness","security_id"))
    require(len(amounts)==4 and len(ref)==36 and len(w)==288,"depth")
    combined = []
    for key,r in ref.items():
        pair,scenario,mode,cap = key
        a,b = pair.split("-")
        base = nav[a]-nav[b]
        common = mode=="COMMON"
        limited = cap=="TRUE"
        require(pair in PAIRS and cap in ("TRUE","FALSE") and mode in ("COMMON","INDEPENDENT")
                and r["status"]=="OK" and r["execution"]==r["actual_depth"]==r["slippage"]=="UNKNOWN",key)
        ids = sorted(amounts)
        assets = [((amounts[i].get(a,0),amounts[i].get(b,0)),s,s+SHIFT[scenario],l) for i in ids for s,l in (prices[i],)]
        lo,hi = [base+Q(x,MICRO) for x in extrema(assets,limited,common)]
        # Любой прирост от лимита кратен 9997 миллионным USD
        limit = base*MICRO+sum((q[1]-q[0])*(10000*s-9997*l) for q,s,p,l in assets)
        require(Q(r["initial_delta_usd_exact"])==base and limit%9997!=0 and r["zero_status"]=="NOT_ATTAINABLE",key)
        for tag,amount in (("MIN",lo),("MAX",hi)):
            loss = [0,0]
            total = [0,0]
            require(amount==Q(r[tag.lower()+"_delta_usd_exact"]),key,tag,amount)
            for i,(q,s,p,l) in zip(ids,assets,strict=True):
                v = w[*key,tag,i]
                if common:
                    d = int(v["common_depth_shares"])
                    require(0<=d<=max(q),i)
                for j,side in enumerate(("a","b")):
                    k = int(v["first_price_qty_"+side])
                    require(int(v["q_"+side])==q[j] and 0<=k<=q[j] and (not common or min(q[j],d)==k),i)
                    val = 10000*q[j]*s-9997*(k*p+(q[j]-k)*l)
                    require(Q(v["loss_"+side+"_usd_exact"])==Q(val,MICRO),i)
                    loss[j] += val
                    total[j] += q[j]*s
            require(base+Q(loss[1]-loss[0],MICRO)==amount and
                    (not limited or all(x<=10*t for x,t in zip(loss,total))),key,tag)
        # Для независимых глубин без порога строим точное равенство H и M.
        # Все продажи по первой цене, кроме части FE в M по лимиту
        deferred = share = offset = ""
        if lo<0<hi:
            require(pair=="H-M" and not common and not limited,key)
            fe, = {t["security_id"] for t in rows(X/"r35/inputs/limits.csv") if t["symbol"]=="FE"}
            q,_,p,l = assets[ids.index(fe)]
            first = base+Q(sum((n[1]-n[0])*(10000*s-9997*price) for n,s,price,_ in assets),MICRO)
            step = Q(9997*(p-l),MICRO)
            deferred = (-first)//step+1
            offset = first+step*deferred
            diff = -curves[pair,"FE_ONLY"][0]
            require(0<deferred<=q[1] and 0<offset<=diff and lo<=offset<=hi,key)
            share = offset/diff
            require(offset-share*diff==0,key)
        for scope in ("FE_ONLY","ALL_EVENTS"):
            lower,upper,slope = curves[pair,scope]
            # По каждой паре глубина и доли списания выбираются независимо друг от друга
            floor,ceiling = lo+lower,hi+upper
            if deferred:
                require(floor<0<ceiling and 0<share<=1,key)
                boundary, reversal = 0,"AT_ZERO"
            else:
                require(floor>0 or ceiling<0,key)
                distance = min(abs(floor),abs(ceiling))
                boundary = distance/slope if distance<=slope and slope else None
                reversal = "ABOVE_TIE" if distance<slope else "NOT_REACHABLE"
            combined.append(dict(pair=pair,scenario=scenario,mode=mode,cap=cap,scope=scope,
                                 depth_min_usd=text(lo),depth_max_usd=text(hi),shared_min_usd=text(floor),
                                 shared_max_usd=text(ceiling),min_usd=text(floor-slope),max_usd=text(ceiling+slope),
                                 tie_delta=str(boundary) if boundary is not None else "NOT_REACHABLE",
                                 strict_reversal=reversal,zero_delta_m_fe_at_limit=deferred,
                                 zero_delta_before_usd=text(offset),zero_delta_fe_haircut=str(share),
                                 execution="UNKNOWN",credit="UNKNOWN"))
    require(len(combined)==72,"joint")
    return combined


if __name__=="__main__":
    nav = {r["model"]:Q(r["nav_usd"]) for r in rows(X/"r35/inputs/books.csv")}
    result = compare(nav,rights(nav))
    emit(Path(sys.argv[1])/"combined.csv",result)
    print("MATCH 6 rights curves, 504 rows, 36 depth ranges, 288 rows, 72 joint ranges")
