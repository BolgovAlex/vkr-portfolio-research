"""Проверка по ценам сигнала. Входы последующей сессии не используются"""
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[3]))

from research.hq_reviews.r36.cash import Z, V, Q, emit, index, require, rows, text

KEY = ("model","signal","security_id")
NET = Q(9997,10000)
CENT = Q(1,100)
SCENARIOS = {"BELOW_SIGNAL_1_CENT":-CENT,"AT_SIGNAL":Q(0),"ABOVE_SIGNAL_1_CENT":CENT}


def run(out):
    positions = index(rows(Z/"inputs/limits.csv"),KEY)
    prices = index(rows(V/"frontier.csv"),(*KEY,"first_shares"))
    tests = index(rows(V/"summary.csv"),(*KEY,"scenario"))
    require(len(positions)==11 and len(prices)==1028 and len(tests)==33,"coverage")
    result = []
    for key,item in positions.items():
        q,s,l = int(item["shares"]),Q(item["mark_usd"]),int(item["sell_limit_cents"])*CENT
        require(q>0 and l>0 and l==-((-95*s)//1)*CENT and l<s-CENT,key)
        def loss(k,p):
            return 10000*(1-NET*(k*p+(q-k)*l)/(q*s))
        def verify(r):
            require(all(r[k]==v for k,v in item.items()) and r["scope"]=="TEST_ONLY" and
                    r["actual_depth"]==r["actual_first_price"]==r["actual_execution"]==r["actual_slippage"]=="UNKNOWN",key)
        for k in range(q+1):
            row = prices[*key,str(k)]
            verify(row)
            if not k:
                require(row["status"]==row["min_first_price_usd"]=="IMPOSSIBLE" and
                        Q(row["loss_at_limit_for_k_zero_bps"])==loss(0,l)>10,key)
                continue
            # Нужная чистая сумма делится на долю после комиссии
            p = (q*s*Q(999,1000)/NET-(q-k)*l)/k
            cents = int(row["min_first_price_cents"])
            require(row["status"]=="PASS" and p==Q(row["min_first_price_usd"]) and
                    Q(row["loss_at_min_price_bps"])==loss(k,p)==10 and
                    Q(row["loss_at_min_cent_bps"])==loss(k,cents*CENT)<=10 and
                    int(row["previous_cent"])==cents-1 and (cents-1)*CENT>=l and
                    Q(row["loss_at_previous_cent_bps"])==loss(k,(cents-1)*CENT)>10,key,k)
        minima = []
        for name,offset in SCENARIOS.items():
            r = tests[*key,name]
            verify(r)
            p = s+offset
            k = next(i for i in range(q+1) if loss(i,p)<=10)
            require(r["status"]=="PASS" and p==Q(r["assumed_first_price_usd"]) and
                    k==int(r["minimum_first_shares"]) and k-1==int(r["previous_k"]) and
                    Q(r["loss_at_min_k_bps"])==loss(k,p)<=10<loss(k-1,p)==Q(r["loss_at_previous_k_bps"]) and
                    int(r["best_k"])==q and Q(r["loss_at_best_k_bps"])==loss(q,p),key,name)
            minima.append(k)
        low,at,high = minima
        require(low>=at>=high>0 and loss(q,s)==3,key)
        result.append(dict(model=key[0],security_id=key[2],symbol=item["symbol"],shares=q,mark_usd=text(s),
                        limit_usd=text(l),need_cent_below=low,need_at_mark=at,need_cent_above=high,
                        outside_first_at_mark=q-at,loss_bp_at_min=str(loss(at,s)),
                        loss_bp_one_less=str(loss(at-1,s)),min_cents_for_all=prices[*key,str(q)]["min_first_price_cents"],
                        actual_slippage="UNKNOWN"))
    emit(out/"depth.csv",result)
    print("MATCH 1028 frontiers, 33 price scenarios, all shares at signal price needed",
          sum(r["shares"]==r["need_at_mark"] for r in result),"of 11")


if __name__=="__main__":
    run(Path(sys.argv[1]))
