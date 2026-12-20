"""Independent exact check of the N5 price and fill box."""
import csv
from collections import Counter, defaultdict
from fractions import Fraction as F
from functools import lru_cache
import hashlib
import json
from itertools import product
from unittest.mock import patch
from pathlib import Path
import sys

FEE = F(3, 10_000)
PORT, NAME = F(4, 5), F(1, 10)
R17 = "research/hq_reviews/r17/"
R18 = "research/hq_reviews/r18/"
N4 = "research/mop_dynamic_policy/robust_buy_reduction_n4/results/"
PINS = {
    R17 + "packets.csv": "ba85a2dfc7ef3d049f5d2ec78718fc641b7916cc62c3c3f61d939eacf08bb635",
    R17 + "limits.csv": "37e335183f02e5e46b352c666a85312f580550f9cf02a331046a2f797a980a65",
    N4 + "frontiers.csv": "de44b6d02b08ab5ca074cbaf8a760feedc5db9a2cf91724d676a26509b9fca70",
    R18 + "joint.csv": "1c79187f097872ccb98ff3ba934d081ac07352d99986a09eaebdb0916a3c5695",
}
KEY = "model", "signal", "rule"
MODES = "mark", "limit"
BASIS = 0, 1, 10, 100


def read(root, rel):
    data = (root / rel).read_bytes()
    if hashlib.sha256(data).hexdigest() != PINS[rel]:
        raise ValueError(f"source hash: {rel}")
    return list(csv.DictReader(data.decode().splitlines()))


def key(row, fields=KEY):
    return tuple(row[k] for k in fields)


def state(groups, starts, ident):
    rows = sorted(groups[ident], key=lambda r: r["security_id"])
    origin = starts[ident]
    return (F(origin["nav_usd"]), F(origin["cash_usd"]), tuple(
        (r["security_id"], int(r["held"]), F(r["mark"]), int(r["sent"]),
         F(r["limit"]) if r["limit"] else F(r["mark"])) for r in rows))


def widths(rows, alpha):
    return tuple((q * alpha.numerator) // alpha.denominator if q > 0 else abs(q)
                 for _, _, _, q, _ in rows)


def alpha_points(rows):
    return sorted({F(0), F(1)} | {F(k, q) for _, _, _, q, _ in rows if q > 0 for k in range(1, q)})


def deal_price(row, mode):
    return row[2] if mode == "mark" else row[4]


def signed_units(row):
    return int(row[3] > 0) - int(row[3] < 0)


def value_at(nav, cash, rows, mode, r, signed):
    stocks = [(h + x) * p * (1 + z) for (_, h, p, _, _), x, z in zip(rows, signed, r, strict=True)]
    deal = tuple(deal_price(t, mode) for t in rows)
    # This balance includes existing and new sale receivables only as capital, not as available cash.
    nonstock = nav - sum(h * p for _, h, p, _, _ in rows)
    nonstock -= sum((x + FEE * abs(x)) * a for x, a in zip(signed, deal, strict=True))
    after = nonstock + sum(stocks)
    spent = sum(x * a * (1 + FEE) for x, a in zip(signed, deal, strict=True) if x > 0)
    reserve = sum(x * row[4] * (1 + FEE) for x, row in zip(signed, rows, strict=True) if x > 0)
    return after, cash - spent, cash - reserve, PORT * after - sum(stocks), [NAME * after - v for v in stocks]


def systems(nav, cash, rows, mode, rho, force_sales, reserve_at_limit=True):
    nonstock = nav - sum(h*p for _, h, p, _, _ in rows)
    specs = [("NAV", F(1), set()), ("ALL", PORT, {t[0] for t in rows})]
    specs.extend((t[0], NAME, {t[0]}) for t in rows)
    entries = []
    for name, cap, targets in specs:
        oriented = [(-rho if cap > (t[0] in targets) else rho) for t in rows]
        valued = [t[2] * (1 + r) for t, r in zip(rows, oriented, strict=True)]
        opening = cap * nonstock + sum((cap - (t[0] in targets)) * t[1] * v
                                        for t, v in zip(rows, valued, strict=True))
        rhs, mask = [], []
        for t, v in zip(rows, valued, strict=True):
            s = signed_units(t)
            diff = (cap - (t[0] in targets)) * s * v - cap * (s + FEE * abs(s)) * deal_price(t, mode)
            on = bool(s and (diff < 0 or (s < 0 and force_sales)))
            rhs.append(diff if on else F(0))
            mask.append(on)
        entries.append((name, opening, tuple(rhs), tuple(mask), tuple(oriented)))
    cost = tuple(-(1 + FEE) * (t[4] if reserve_at_limit else deal_price(t, mode)) if t[3] > 0 else F(0)
                 for t in rows)
    entries.append(("CASH", cash, cost, tuple(t[3] > 0 for t in rows), (F(0),) * len(rows)))
    return entries


def vals(entries, qty):
    return tuple(opening + sum(x * a for x, a in zip(rhs, qty, strict=True) if x and a)
                 for name, opening, rhs, mask, oriented in entries)


def valid(entries, qty, rows):
    return (all(x > 0 if spec[0] == "NAV" else x >= 0
                for spec, x in zip(entries, vals(entries, qty), strict=True))
            and all(h >= n for (_, h, _, q, _), n in zip(rows, qty, strict=True) if q < 0))


def select_boundaries(nav, cash, rows, mode, rho, force_sales, reserve_at_limit=True):
    entries = systems(nav, cash, rows, mode, rho, force_sales, reserve_at_limit)
    alphas = alpha_points(rows)

    def test(i):
        return valid(entries, widths(rows, alphas[i]), rows)

    if not test(0):
        return None, alphas[0], entries
    if test(len(alphas) - 1):
        return alphas[-1], None, entries
    lo, hi = 0, len(alphas) - 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if test(mid):
            lo = mid
        else:
            hi = mid
    return alphas[lo], alphas[hi], entries


def actual_witness(nav, cash, rows, mode, entries, choice, idx, reserve_at_limit=True):
    label, _, _, mask, oriented = entries[idx]
    qty = widths(rows, choice)
    signed = [signed_units(t)*n if on else 0 for t, n, on in zip(rows, qty, mask, strict=True)]
    after, available, reserve, risky, names = value_at(nav, cash, rows, mode, oriented, signed)
    metrics = (after, risky, *names, reserve if reserve_at_limit else available)
    assert metrics[idx] == vals(entries, qty)[idx], (label, choice, metrics[idx])
    return {"limit": label, "slack": metrics[idx],
            "fill": {t[0]: x for t, x in zip(rows, signed, strict=True) if x},
            "valuation": {t[0]: t[2] * (1 + z) for t, z in zip(rows, oriented, strict=True)}}


def boundary_summary(nav, cash, rows, mode, rho, force_sales, reserve_at_limit=True):
    left, first_bad, entries = select_boundaries(nav, cash, rows, mode, rho, force_sales, reserve_at_limit)
    result = {"last_left": left, "first_bad": first_bad, "failures": [], "last_qty": None}
    if left is not None:
        qty = widths(rows, left)
        buy = [n for t, n in zip(rows, qty, strict=True) if t[3] > 0]
        trimmed = [max(0, t[3]) - n if t[3] > 0 else 0 for t, n in zip(rows, qty, strict=True)]
        result.update(status="FULL" if first_bad is None else "REDUCED" if any(buy) else "ZERO_ONLY",
                      last_qty=qty, limit_reserve=sum(n*t[4]*(1+FEE) for t,n in zip(rows,qty,strict=True) if t[3]>0),
                      removed_shares=sum(trimmed),
                      removed_mark=sum(m*t[2] for m,t in zip(trimmed,rows,strict=True)),
                      min_slacks=vals(entries, qty))
    else:
        result["status"] = "STOP"
    if first_bad is not None:
        qty = widths(rows, first_bad)
        bad_slacks = vals(entries, qty)
        for i, v in enumerate(bad_slacks):
            if v < 0 or (i == 0 and v == 0):
                result["failures"].append(actual_witness(nav, cash, rows, mode, entries, first_bad, i, reserve_at_limit))
        assert result["failures"] or any(t[1] < n for t,n in zip(rows,qty,strict=True) if t[3] < 0)
    return result


def joint_radius(nav, cash, rows, mode, qty, target):
    """Use successive directly valued price corners and right derivatives."""
    idx = 1 if target == "ALL" else 2 + next(i for i, row in enumerate(rows) if row[0] == target)
    before = systems(nav, cash, rows, mode, F(0), False)[idx]
    after = systems(nav, cash, rows, mode, F(1), False)[idx]
    cap = PORT if target == "ALL" else NAME
    nonstock = nav - sum(h*p for _,h,p,_,_ in rows)
    deltas = []
    for t, z, z1 in zip(rows, before[4], after[4], strict=True):
        equity = int(target == "ALL" or t[0] == target)
        s = signed_units(t)
        a = deal_price(t, mode)
        d0 = s * (cap - equity) * t[2] - cap * (s+FEE*abs(s))*a
        gradient = s * (cap-equity) * t[2] * (z1-z)
        deltas.append((d0,gradient))
    cuts = {F(0),F(1)} | {-a/b for (a,b), q in zip(deltas,qty,strict=True) if q and b and 0 < -a/b < 1}
    last, slack = F(0), vals([before],qty)[0]
    assert slack >= 0
    edge = F(1)
    for r in sorted(cuts - {F(0)}):
        current = vals([systems(nav,cash,rows,mode,r,False)[idx]],qty)[0]
        assert current <= slack
        if current < 0:
            edge = (last * (-current) + r * slack) / (slack - current)
            break
        last, slack = r, current
    mask = [(a+edge*b<0 or (a+edge*b==0 and b<0)) and bool(q)
            for (a,b),q in zip(deltas,qty,strict=True)]
    chosen = tuple(t[0] for t,on in zip(rows,mask,strict=True) if on)
    signed = [signed_units(t)*n if on else 0 for t,n,on in zip(rows,qty,mask,strict=True)]
    edges = [i*edge for i in after[4]]
    nval, _, _, total, names = value_at(nav,cash,rows,mode,edges,signed)
    got = total if idx==1 else names[idx-2]
    assert nval > 0 and (got==0 if edge<1 else got>=0)
    return edge, chosen


def controls():
    equality = (("A",0,F(5),3,F(5)),)
    nav = F("100.003")
    for h in (False,True):
        answer = boundary_summary(nav,nav,equality,"mark",F(0),h)
        assert answer["last_left"] == F(2,3) and answer["first_bad"] == 1
        assert answer["min_slacks"][2] == 0 and answer["last_qty"] == (2,)

    toy = (("A",1,F(10),-1,F(10)),("B",1,F(5),0,F(5)))
    one = value_at(F(100),F(85),toy,"mark",(F(1,1000),F(0)),(0,0))
    assert one[4][0] == F("-.009")
    low = systems(F(100),F(85),toy,"mark",F(1,10000),False)[3][3]
    high = systems(F(100),F(85),toy,"mark",F(1,1000),False)[3][3]
    assert low == (True,False) and high == (False,False)
    assert systems(F(100),F(85),toy,"mark",F(1,1000),True)[3][3] == (True,False)

    purchase = (("B",0,F(5),1,F("5.25")),("S",1,F(2),-1,F(2)))
    result = boundary_summary(F(100),F("5.1"),purchase,"mark",F(0),True)
    assert result["status"] == "ZERO_ONLY" and result["first_bad"] == 1
    assert {w["limit"] for w in result["failures"]} == {"CASH"}

    toy = (("A",2,F(8),-2,F("7.6")),("B",1,F(6),0,F(6)),("C",0,F(5),3,F("5.25")))
    nav,cash=F(100),F(78)
    for mode,h,rho in product(MODES,(False,True),[F(b,10000) for b in BASIS]):
        specs = systems(nav,cash,toy,mode,rho,h)
        for alpha in alpha_points(toy):
            qty=widths(toy,alpha)
            vectors=[]
            for x in product(*( (n,) if t[3]<0 and h else range(n+1) for t,n in zip(toy,qty,strict=True))):
                signed=[signed_units(t)*n for t,n in zip(toy,x,strict=True)]
                for drift in product((-rho,rho),repeat=len(toy)):
                    n, _, cash_after, total, names = value_at(nav,cash,toy,mode,drift,signed)
                    vectors.append((n,total,*names,cash_after))
            assert vals(specs,qty)==tuple(map(min,zip(*vectors,strict=True)))
    return "N5 controls: exact equality on jump, open upper edge, no sales, one-name valuation, fill switch, limit reserve, exhaustive small boxes"


def run(root):
    groups = defaultdict(list)
    for row in read(root,R17+"packets.csv"):
        groups[key(row)].append(row)
    starts = {key(r):r for r in read(root,R17+"limits.csv") if r["scenario"]=="start"}
    n4 = {key(r,(*KEY,"prices")):r for r in read(root,N4+"frontiers.csv") if r["criterion"]=="strict"}
    joint = {key(r,(*KEY,"prices")):r for r in read(root,R18+"joint.csv")}
    assert len(groups) == len(starts) == 48 and len(joint) == len(n4) == 96
    regimes = Counter()
    b_key=("B","2020-02-28","archive")
    bnav,bcash,brows=state(groups,starts,b_key)
    buy_masks=[]
    wit_idx=2+next(i for i,t in enumerate(brows) if t[0]=="CUSIP.931142103")
    sale_idx=next(i for i,t in enumerate(brows) if t[0]=="CUSIP.233331107")
    for bp in (1,10):
        current=systems(bnav,bcash,brows,"mark",F(bp,10000),False)
        buy_masks.append(current[wit_idx][3][sale_idx])
        actual_witness(bnav,bcash,brows,"mark",current,F(226,333),wit_idx)
    assert buy_masks==[True,False]
    print("B 2020-02-28 real fixed WMT worst mask switches at 3 bp for sale CUSIP.233331107")
    safe = Counter()
    outcomes = {}
    example={}
    for ident in sorted(groups):
        nav,cash,rows = state(groups,starts,ident)
        for mode in MODES:
            bind = (*ident,mode)
            ref, j = n4[bind], joint[bind]
            zero = boundary_summary(nav,cash,rows,mode,F(0),False,False)
            assert zero["status"] == (("STOP" if ref["status"].startswith("STOP") else ref["status"])), bind
            if zero["status"] != "STOP":
                assert (zero["last_left"],zero["first_bad"]) == (F(ref["last_package_left"]),
                        F(ref["first_bad_alpha"]) if ref["first_bad_alpha"] else None), bind
                mintotal=zero["min_slacks"][1]
                minname=min(zero["min_slacks"][2:-1])
                assert (zero["min_slacks"][0],zero["min_slacks"][-1],mintotal,minname)==tuple(F(ref[k]) for k in (
                        "nav_min_usd","cash_min_usd","risky_slack_usd","name_slack_usd")), bind
                edge,which,fills=min((r,k,hit) for k in ("ALL",*(t[0] for t in rows))
                                     for r,hit in [joint_radius(nav,cash,rows,mode,zero["last_qty"],k)])
                assert j["n4_status"]==ref["status"] and F(j["alpha"])==zero["last_left"], bind
                assert (F(j["radius"]),j["tightest"],j["filled_ids"])==(edge,which,"|".join(fills)), bind
                for bp in (1,10,100):
                    assert int(j[f"safe_{bp}bp"]) == (edge >= F(bp,10000)), bind
                    safe[bp] += int(j[f"safe_{bp}bp"])
            else:
                assert j["status"]=="N4_STOP" and not j["radius"],bind
            for bp in BASIS:
                previous=None
                for h in (False,True):
                    answer=boundary_summary(nav,cash,rows,mode,F(bp,10000),h)
                    if bp==0 and not h:
                        assert (answer["status"],answer["last_left"],answer["first_bad"]) == tuple(
                            zero[k] for k in ("status","last_left","first_bad")),bind
                    name="II" if h else "I"
                    regimes[(mode,bp,name,answer["status"])]+=1
                    outcomes[(*bind,bp,name)]=answer
                    if previous is not None:
                        a,b=previous["last_left"],answer["last_left"]
                        assert a is None or (b is not None and b>=a),bind
                    previous=answer
                    if ident==("B","2020-02-28","archive"):
                        example[(mode,bp,name)]=(answer["status"],answer["last_left"],answer["first_bad"],
                                                   answer.get("removed_shares"), [w["limit"] for w in answer["failures"]])
    assert len(outcomes)==768
    improvements=Counter()
    for ident in sorted(groups):
        for mode,bp in product(MODES,BASIS):
            i,ii=(outcomes[(*ident,mode,bp,h)] for h in ("I","II"))
            a,b=i["last_left"],ii["last_left"]
            improvements[bp,mode,"rescued" if a is None and b is not None else "expanded" if a is not None and b>a else "same"]+=1
    print("Initial N4 zero-rho and R18 radii, masks and flags matched for 96 cases", sorted(safe.items()))
    print("N5 independent exact bisection and direct witnesses for",len(outcomes),"cases")
    print("N5 status counts", sorted(regimes.items()))
    print("N5 after confirmed sales", sorted(improvements.items()))
    print("N5 B 2020-02-28",sorted(example.items()))
    return outcomes



N5 = "research/mop_dynamic_policy/robust_repricing_n5/results/"
INDEX = (*KEY, "prices", "rho_bp", "hypothesis")


def parse_number(s):
    return F(s) if s not in (None, "") else None


def canonical_limit(k):
    for prefix in ("name/", "name:", "NAME/"):
        if k.startswith(prefix):
            return k[len(prefix):]
    return {"risky":"ALL", "total":"ALL", "nav":"NAV", "cash":"CASH",
            "reserve":"CASH", "cash_reserve":"CASH", "cash_limit":"CASH"}.get(k, k)


def compare_frontiers(root, outcomes):
    original_groups = defaultdict(list)
    for row in read(root,R17+"packets.csv"):
        original_groups[key(row)].append(row)
    data = (root/N5/"frontiers.csv").read_bytes()
    rows = list(csv.DictReader(data.decode().splitlines()))
    assert len(rows)==len(outcomes)
    found=set()
    for r in rows:
        ident=(*key(r,(*KEY,"prices")),int(r["rho_bp"]),r["hypothesis"])
        assert ident in outcomes and ident not in found,ident
        found.add(ident)
        expected=outcomes[ident]
        assert r["status"]==expected["status"], (ident,"status",r["status"],expected["status"])
        left,bad=expected["last_left"],expected["first_bad"]
        assert parse_number(r["first_bad_alpha"])==bad,(ident,"bad alpha")
        source=sorted(original_groups[ident[:3]],key=lambda t:t["security_id"])
        if left is None:
            for field in ("last_package_left","alpha_feasible","last_package_alpha","alpha_supremum"):
                assert not r[field],(ident,field)
        else:
            q=expected["last_qty"]
            plateau=max((F(n,int(t["sent"])) for t,n in zip(source,q,strict=True) if int(t["sent"])>0),default=F(0))
            assert parse_number(r["last_package_left"])==plateau,(ident,"plateau")
            upper=F(1) if bad is None else bad
            assert parse_number(r["alpha_supremum"])==upper,(ident,"supremum")
            assert int(r["alpha_supremum_attained"])==int(bad is None),(ident,"attainment")
            for column,begin in (("alpha_feasible",F(0)),("last_package_alpha",plateau)):
                spec=r[column].replace(" ","")
                assert spec[0]=="[" and spec[-1]==("]" if bad is None else ")"),(ident,column,spec)
                assert [*map(F,spec[1:-1].split(","))]==[begin,upper],(ident,column,spec)
            nval,risky=expected["min_slacks"][:2]
            reserve_slack=expected["min_slacks"][-1]
            name=min(expected["min_slacks"][2:-1])
            delta=[max(0,int(t["sent"])-n) if int(t["sent"])>0 else 0 for t,n in zip(source,q,strict=True)]
            metrics={
                "buy_lines_reduced":sum(n>0 for n in delta),
                "buy_lines_removed":sum(n>0 and m==0 for n,m in zip(delta,q,strict=True)),
                "buy_shares_removed":expected["removed_shares"],
                "nominal_removed_usd":expected["removed_mark"],
                "limit_reserve_preserved_usd":expected["limit_reserve"],
                "limit_reserve_released_usd":sum(n*F(t["limit"])*(1+FEE) for n,t in zip(delta,source,strict=True) if n),
                "nav_min_usd":nval, "cash_reserve_min_usd":reserve_slack,
                "risky_slack_usd":risky, "name_slack_usd":name,
                "min_inventory_shares":min(int(t["held"])-abs(min(0,int(t["sent"]))) for t in source),
            }
            for field,value in metrics.items():
                assert F(r[field])==value,(ident,field,r[field],value)
        failed={canonical_limit(x) for x in r["first_bad_constraints"].split("|") if x}
        assert failed=={w["limit"] for w in expected["failures"]},(ident,failed,expected["failures"])
    return len(found)



def validate_witness(root, outcomes):
    cases=defaultdict(list)
    for row in read(root,R17+"packets.csv"):
        cases[key(row)].append(row)
    starts={key(r):r for r in read(root,R17+"limits.csv") if r["scenario"]=="start"}
    data=json.loads((root/N5/"witnesses.json").read_bytes())
    cover=set()

    def check(v, alpha, nav, cash, rows, mode, bp, h):
        assert alpha is not None,("witness without alpha",v)
        price,w=v["valuation_prices"],v["signed_execution"]
        ids={t[0] for t in rows}
        assert set(price)==ids and set(w)<=ids
        rho=F(bp,10000)
        moves=[F(price[t[0]])/t[2]-1 for t in rows]
        assert all(abs(z)<=rho for z in moves)
        q=widths(rows,alpha)
        signed=[w.get(t[0],0) for t in rows]
        for t,x,lim in zip(rows,signed,q,strict=True):
            orig=t[3]
            assert ((-lim<=x<=0) if orig<0 else (0<=x<=lim)),(t,x,lim)
            assert not x or F(x).denominator==1
            if orig<0 and h:
                assert x==orig
            assert t[1]+x>=0
        nval,available,reserve,risky,names=value_at(nav,cash,rows,mode,moves,signed)
        idx={t[0]:i for i,t in enumerate(rows)}
        name=canonical_limit(v["constraint"])
        if name.startswith(("position/","short/")):
            j=idx[name.split("/",1)[1]]
            margin=rows[j][1]+signed[j]
            want=rows[j][1]-abs(min(0,rows[j][3]))
        else:
            if name=="cash_trade":
                margin=available
                want=cash-sum(n*deal_price(t,mode)*(1+FEE) for t,n in zip(rows,q,strict=True) if t[3]>0)
            else:
                specs=systems(nav,cash,rows,mode,rho,h)
                metrics={"NAV":nval,"ALL":risky,"CASH":reserve,**{t[0]:y for t,y in zip(rows,names,strict=True)}}
                margin=metrics[name]
                i=next(i for i,spec in enumerate(specs) if spec[0]==name)
                want=vals((specs[i],),q)[0]
        assert F(v["slack"])==margin==want,(v["constraint"],alpha)
        fee=FEE*sum(abs(x)*deal_price(t,mode) for t,x in zip(rows,signed,strict=True))
        trade_loss=sum(x*(deal_price(t,mode)-t[2]) for t,x in zip(rows,signed,strict=True))
        prices=[t[2]*(1+z) for t,z in zip(rows,moves,strict=True)]
        stock=sum((t[1]+x)*p for t,x,p in zip(rows,signed,prices,strict=True))
        valuation=sum((t[1]+x)*(p-t[2]) for t,x,p in zip(rows,signed,prices,strict=True))
        for field,y in (
            ("settled_cash_after_buys",available),("nav_after_revaluation",nval),
            ("reserve_remaining_at_full_submission",cash-sum(n*t[4]*(1+FEE) for t,n in zip(rows,q,strict=True) if t[3]>0)),
            ("commission",fee),("trade_price_loss_at_signal_marks",trade_loss),
            ("valuation_change",valuation),("stock_value_after_revaluation",stock),
        ):
            assert F(v[field])==y,(v["constraint"],field)

    def visit(val, alpha, args):
        if isinstance(val,list):
            return sum(visit(x,alpha,args) for x in val)
        if isinstance(val,dict):
            if "alpha" in val:
                alpha=parse_number(val["alpha"])
            if {"constraint","slack","valuation_prices","signed_execution"}<=val.keys():
                check(val,alpha,*args)
                return 1
            return sum(visit(x,alpha,args) for x in val.values())
        return 0

    count=0
    for case,cert in data.items():
        model,date,rule,mode,bp,h=case.split("/")
        ident=(model,date,rule,mode,int(bp),h)
        assert ident not in cover,ident
        nav,cash,rows=state(cases,starts,ident[:3])
        n=visit({k:v for k,v in cert.items() if k!="refusal"},None,(nav,cash,rows,mode,int(bp),h=="II"))
        assert n,(ident,"missing witness")
        if "refusal" in cert:
            assert h=="I" or not any(t[3]<0 for t in rows)
            assert outcomes[ident]["first_bad"]==0 and outcomes[ident]["last_left"] is None
            for w in cert["refusal"]:
                assert not w["signed_execution"]
                p=[F(w["valuation_prices"][t[0]])/t[2]-1 for t in rows]
                assert all(abs(z)<=F(int(bp),10000) for z in p)
                nval,available,reserve,risky,names=value_at(nav,cash,rows,mode,p,[0]*len(rows))
                metrics={"NAV":nval,"ALL":risky,"CASH":reserve,"cash_trade":available,
                         **{t[0]:y for t,y in zip(rows,names,strict=True)}}
                constraint=canonical_limit(w["constraint"])
                assert F(w["slack"])==metrics[constraint]
                assert metrics[constraint]<0 or (constraint=="NAV" and metrics[constraint]==0)
            n+=len(cert["refusal"])
        count+=n
        cover.add(ident)
    assert cover==outcomes.keys(),(len(cover),len(outcomes))
    return count



def validate_search_and_comparison(root, outcomes):
    cases=defaultdict(list)
    for row in read(root,R17+"packets.csv"):
        cases[key(row)].append(row)
    starts={key(r):r for r in read(root,R17+"limits.csv") if r["scenario"]=="start"}
    cache = lru_cache(maxsize=768)(lambda ident: setup(ident))

    def setup(ident):
        mode,bp,h=ident[-3:]
        nav,cash,rows=state(cases,starts,ident[:3])
        entries=systems(nav,cash,rows,mode,F(bp,10000),h=="II")
        return cash,rows,entries

    nav_position=0
    search=Counter()
    for r in csv.DictReader((root/N5/"search.csv").read_bytes().decode().splitlines()):
        ident=(*key(r,(*KEY,"prices")),int(r["rho_bp"]),r["hypothesis"])
        cash,rows,entries=cache(ident)
        alpha=F(r["alpha"])
        qty=widths(rows,alpha)
        v=vals(entries,qty)
        f={s[0] for i,(s,x) in enumerate(zip(entries,v,strict=True)) if x<0 or (i==nav_position and x==0)}
        assert f=={canonical_limit(x) for x in r["failed_constraints"].split("|") if x},(ident,alpha,f)
        assert int(r["allowed"])==int(not f)
        opens = cash-sum(n*deal_price(t,ident[3])*(1+FEE) for n,t in zip(qty,rows,strict=True) if t[3]>0)
        expected={"cash_reserve_min_usd":v[-1],"nav_min_usd":v[0],"risky_slack_usd":v[1],
                  "name_slack_usd":min(v[2:-1]),"cash_trade_min_usd":opens,
                  "min_inventory_shares":min(t[1]-abs(min(0,t[3])) for t in rows)}
        for label,x in expected.items():
            assert F(r[label])==x,(ident,alpha,label)
        assert r["tightest_name"]==rows[v[2:-1].index(min(v[2:-1]))][0]
        search[ident]+=1
        assert int(r["test_no"])==search[ident]
    assert search.keys()==outcomes.keys()
    comps=0
    for r in csv.DictReader((root/N5/"comparison.csv").read_bytes().decode().splitlines()):
        ident=(*key(r,(*KEY,"prices")),int(r["rho_bp"]))
        i,ii=(outcomes[(*ident,h)] for h in ("I","II"))
        a,b=i["last_left"],ii["last_left"]
        label="rescued" if a is None and b is not None else "extended" if a is not None and b>a else "same"
        assert r["comparison"]==label,ident
        assert (r["status_i"],r["status_ii"])==(i["status"],ii["status"])
        x=F(r["comparison_alpha"])
        assert x==(a if a is not None else F(0))
        c,rows,enter=cache((*ident,"I"))
        out1=vals(enter,widths(rows,x))
        out2=vals(cache((*ident,"II"))[2],widths(rows,x))
        for label,gain in (
            ("risky_margin_gain_same_alpha_usd",out2[1]-out1[1]),
            ("minimum_name_gain_same_alpha_usd",min(out2[2:-1])-min(out1[2:-1])),
            ("nav_min_gain_same_alpha_usd",out2[0]-out1[0]),
        ):
            assert F(r[label])==gain and gain>=0,(ident,label)
        comps+=1
    assert comps==384
    return sum(search.values()),comps


def main():
    if not __debug__:
        raise RuntimeError("Assertions must be enabled")
    root=Path(sys.argv[1]).resolve()
    print(controls())
    src=root/(R17+"packets.csv")
    read_bytes=Path.read_bytes
    def taint_source(path):
        data=read_bytes(path)
        return data+b"\n" if path==src else data
    with patch.object(Path,"read_bytes",taint_source):
        try:
            read(root,R17+"packets.csv")
        except ValueError as exc:
            assert str(exc).startswith("source hash: ")
        else:
            raise AssertionError("altered inputs admitted")
    print("Altered source bytes rejected before parsing")
    outcomes=run(root)
    if (root/N5/"frontiers.csv").is_file():
        receipt=json.loads((root/N5/"receipt.json").read_bytes())
        for artifact,sha in receipt["output_sha256"].items():
            assert hashlib.sha256((root/N5/artifact).read_bytes()).hexdigest()==sha,artifact
        assert receipt["engine_calls"]==receipt["optimizer_calls"]==0
        print("Each recorded constraint witness reproduced by direct valuation",validate_witness(root,outcomes))
        print("Each reported search point and paired comparison independently matched",validate_search_and_comparison(root,outcomes))
        print("All N5 published frontier rows, endpoints, limiting constraints and selected residuals matched",compare_frontiers(root,outcomes))
        frontier=root/N5/"frontiers.csv"
        data=read_bytes(frontier)
        header=data.decode().splitlines()[0].split(",")
        j=header.index("status")
        def taint_output(path):
            rows=list(csv.reader(read_bytes(path).decode().splitlines())) if path==frontier else None
            if rows is None:
                return read_bytes(path)
            rows[1][j]="FULL" if rows[1][j]!="FULL" else "REDUCED"
            from io import StringIO
            buf=StringIO(newline="")
            csv.writer(buf).writerows(rows)
            return buf.getvalue().encode()
        with patch.object(Path,"read_bytes",taint_output):
            try:
                compare_frontiers(root,outcomes)
            except AssertionError as exc:
                assert "status" in str(exc)
            else:
                raise AssertionError("altered output status admitted")
        print("Altered published status rejected by the independent recomputation")
    print("Optimizer calls 0; trading engine calls 0")


if __name__=="__main__":
    main()
