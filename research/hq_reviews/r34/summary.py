"""Декомпозиция результата удержания и отдельная проверка потребности в глубине"""
from decimal import Decimal as D, localcontext
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[3]))

from research.hq_reviews.r34.ledger import (
    X, A, V, FIRST, LAST, Q, emit, february, index, require, rows, text,
)


def dec(v):
    return D(v.numerator)/v.denominator


def bp(v):
    return format(dec(v)*10000,".12f")


def attribute(out):
    by_key = index(rows(A/"attribution.csv"),("model","security_id"))
    by_book = index(rows(A/"books.csv"),("model",))
    daily = index(rows(out/"daily.csv"),("model","date"))
    prices,events = {},{}
    for date,terms,panel in february.documents():
        prices[date] = {sid:Q(p) for sid,p in json.loads(panel)["marks"].items()}
        for entry in json.loads(terms)["events"]:
            events.setdefault(entry["security_id"],[]).append(Q(entry["cash_per_share_usd"]))
    names = prices[FIRST].keys()
    require(len(names)==22 and len(by_key)==66 and len(by_book)==3 and len(events)==7 and
            all(p.keys()==names for p in prices.values()) and events.keys()<=names,"coverage")
    results,contributions,returns,weights = [],{},{},{}
    for m in "HBM":
        positions = dict(json.loads(february.load(m)[0].account)["positions"])
        first,last = daily[m,FIRST],daily[m,LAST]
        nav,end = Q(first["nav_usd"]),Q(last["nav_usd"])
        stock = Q(first["equity_usd"])
        moves,rights = Q(0),Q(0)
        for sid in names:
            r = by_key[m,sid]
            qty = positions.get(sid,0)
            p0,p1 = prices[FIRST][sid],prices[LAST][sid]
            rates = events.get(sid,[])
            price = qty*(p1-p0)
            right = qty*sum(rates,Q(0))
            expected = dict(shares=qty,start_price_usd=p0,end_price_usd=p1,new_events=len(rates),
                            price_usd=price,new_rights_usd=right,total_usd=price+right,
                            price_return=price/nav,rights_return=right/nav,total_return=(price+right)/nav)
            require(all(Q(r[k])==v for k,v in expected.items()),m,sid)
            contributions[m,sid] = price/nav,right/nav
            moves += price
            rights += right
        returns[m] = (end-nav)/nav
        weights[m] = stock/nav
        require(moves+rights==end-nav and moves==Q(last["equity_usd"])-stock and
                rights==sum(Q(daily[m,d]["new_rights_usd"]) for d in prices),m,"reconciliation")
        totals = dict(start_usd=nav,end_usd=end,price_usd=moves,new_rights_usd=rights,
                      change_usd=end-nav,simple_return=returns[m],equity_usd=Q(last["equity_usd"]),
                      open_rights_usd=Q(last["rights_usd"]),cash_usd=Q(last["cash_usd"]),pending_usd=Q(last["pending_usd"]))
        require(all(Q(by_book[m,][k])==v for k,v in totals.items()),m,"totals")
        series = [daily[m,d] for d in prices]
        breached = [r for r in series if Q(r["issue_margin_usd"])<0]
        worst = min(series,key=lambda r:Q(r["issue_margin_usd"]))
        results.append(dict(model=m,start_usd=text(nav),end_usd=text(end),price_usd=text(moves),
                new_rights_usd=text(rights),change_usd=text(end-nav),simple_bp=bp(returns[m]),
                initial_stock_bp=bp(weights[m]),observations=len(series),
                over_80=sum(Q(r["stock_margin_usd"])<0 for r in series),over_10=len(breached),
                first_over_10=breached[0]["date"] if breached else "",last_over_10=breached[-1]["date"] if breached else "",
                worst_day=worst["date"],largest=worst["binding"],min_margin_usd=worst["issue_margin_usd"],
                last_margin_usd=last["issue_margin_usd"]))
    emit(out/"summary.csv",results)
    pairs = index(rows(A/"pairs.csv"),("pair","kind","security_id"))
    require(len(pairs)==69,"pair count")
    result = []
    for pair in ("B-H","H-M","B-M"):
        i,j = pair.split("-")
        effect = {}
        price,rights = Q(0),Q(0)
        for sid in names:
            row = pairs[pair,"ISSUE",sid]
            a,b = contributions[i,sid]
            c,d = contributions[j,sid]
            require((a-c,b-d,a-c+b-d)==tuple(Q(row[k]) for k in ("price_gap","rights_gap","issue_gap"))
                    and row["symbol"]==by_key[i,sid]["symbol"]==by_key[j,sid]["symbol"],pair,sid)
            effect[row["symbol"]] = a-c+b-d
            price += a-c
            rights += b-d
        high,low = max(effect,key=effect.get),min(effect,key=effect.get)
        simple = returns[i]-returns[j]
        log = format((dec(1+returns[i]).ln()-dec(1+returns[j]).ln())*10000,".12f")
        ref = pairs[pair,"TOTAL",""]
        require(price+rights==simple==Q(ref["simple_gap"]) and log==ref["log_gap_bp"] and
                (price,rights)==(Q(ref["total_price_gap"]),Q(ref["total_rights_gap"])) and
                (high,low,effect[high],effect[low])==(ref["top_positive"],ref["top_negative"],
                    Q(ref["positive_gap"]),Q(ref["negative_gap"])),pair)
        # Второй способ разложения той же разности, по начальной доле и результату акций
        w,u = weights[i],weights[j]
        r,t = returns[i]/w,returns[j]/u
        allocation,composition = (w-u)*(r+t)/2,(w+u)*(r-t)/2
        require(allocation+composition==simple,pair,"two factors")
        result.append(dict(pair=pair,simple_bp=bp(simple),log_bp=log,price_bp=bp(price),rights_bp=bp(rights),
                        top=high,top_bp=bp(effect[high]),bottom=low,bottom_bp=bp(effect[low]),
                        stock_weight_bp=bp(allocation),stock_performance_bp=bp(composition)))
    emit(out/"pairs.csv",result)


def depth(out):
    key = ("model","signal","execution","security_id")
    source = X/"r25/pilot/nominal/full"
    orders = index(rows(source/"orders.csv"),key)
    fills = index(rows(source/"fills.csv"),key)
    sample = index(rows(V/"depth.csv"),key)
    require(orders.keys()==fills.keys()==sample.keys() and len(sample)==64,"depth keys")
    result = []
    for m in "HBM":
        costs = []
        for k,r in sample.items():
            if k[0]!=m:
                continue
            order = int(orders[k]["signed_order"])
            qty = abs(order)
            limit = Q(orders[k]["order_limit_usd"])
            first = Q(fills[k]["fill_price_usd"])
            gap = abs(limit-first)
            require(int(fills[k]["archived_fill"])==order and first>0 and (limit-first)*order>0 and
                    (r["side"],int(r["quantity"]),Q(r["first_price_usd"]),Q(r["limit_price_usd"]),Q(r["gap_usd"]))==
                    ("BUY" if order>0 else "SELL",qty,first,limit,gap),k)
            def worst(j):
                return 10000*(qty-j)*gap/(qty*first)
            need = max(0,qty-int(qty*first/(1000*gap)))
            require(need==int(r["required_first_shares"]) and Q(need,qty)==Q(r["required_first_fraction"]) and
                    worst(need)==Q(r["worst_bps"])<=10 and
                    (need==0 or (int(r["previous_first_shares"])==need-1 and
                                 worst(need-1)==Q(r["previous_worst_bps"])>10)),k)
            require(r["total_depth_assumption"]=="AT_LEAST_Q_TO_LIMIT" and
                    all(r[t]=="UNKNOWN" for t in ("observed_first_depth","observed_total_depth",
                                                 "actual_execution","actual_slippage")),k)
            costs.append((need==qty,need*first,qty*first))
        result.append(dict(model=m,orders=len(costs),all_on_first=sum(x for x,_,_ in costs),
                        required_share_by_value_bp=bp(sum(p for _,p,_ in costs)/sum(v for _,_,v in costs)),
                        observed_depth="UNKNOWN",actual_slippage="UNKNOWN"))
    emit(out/"depth.csv",result)


if __name__=="__main__":
    with localcontext() as ctx:
        ctx.prec = 70
        folder = Path(sys.argv[1])
        attribute(folder)
        depth(folder)
    print("MATCH 66 contributions, 3 books, 69 pair rows, 64 depth bounds")
