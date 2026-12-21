"""Искусственные примеры для независимого аудитора, без чтения исторических входов"""
from fractions import Fraction as F
import sys
sys.path.insert(0,sys.argv[1])
from audit import reference,aggregate,compare
book=dict(status="OK",asks=[[1000100,100],[1000300,150]],bids=[[999900,100],[999700,150]])
empty=dict(status="UNKNOWN")
for side,d in [('BUY',1),('SELL',-1)]:
 def snapshot(cent):
    return dict(status="OK",asks=[[(10000+cent)*100,1]],bids=[[(10000-cent)*100,1]])
 group=[]
 for size, limit, q, status in [(200,3,200,'FULL'),(300,3,250,'PARTIAL'),(300,4,250,'UNKNOWN'),(300,0,0,'REJECT'),(100,1,100,'FULL'),(101,1,100,'PARTIAL')]:
    order=snapshot(limit)
    l,r,q1,c=reference(order,book,side,size,0)
    assert l==1000000+limit*d*100
    assert (r['status'],r["visible_shares"],r["unfilled_visible"],q1)==(status,q,size-q,min(q,100))
    assert r['reason']==('DEPTH' if status=='UNKNOWN' else '')
    if q:
        gross=100*q+d*F(min(100,q)+max(0,q-100)*3,100)
        assert gross==r['gross_usd'] and r['fee_usd']==F(3,10000)*gross
        assert r['vwap_usd']==gross/q
    else: assert r['vwap_usd']=='' and r['fee_usd']==r['gross_usd']==0
    if size==200:
        assert c==dict(usd=4,bp=2,best_usd=2,best_bp=1,ten_usd=20,extra_usd=2)
    if size==300:group.append((r,size,q1,c))
 for x,y,z in [(book,empty,"ARRIVAL"),(empty,book,"SIGNAL")]:
    _,r,q1,c=reference(x,y,side,300,0)
    assert r['status']=='UNKNOWN' and r['reason']==z and not c
    group.append((r,300,q1,c))
 s=aggregate(group)
 assert s["fill_lo"]==F(500,1500) and s["fill_hi"]==F(1150,1500)
 assert s["reject_lo"]==F(1,5) and s["reject_hi"]==F(3,5)
 assert s["l1_fill_lo"]==F(200,1500) and s["l1_fill_hi"]==F(800,1500)
 assert s["more_visible"]==2 and s["n_exact_positive"]==1 and s['usd_p50']==F(11,2) and s['bp_p95']==F(11,5)
 assert aggregate(group[1:])['bp_p95']==''
 print(side,'PASS')
for n in (1,2,3,19,20,21,36):
 sample=[(dict(status="FULL",reason="",visible_shares=1),1,1,dict.fromkeys(("usd", "bp", "best_usd", "best_bp", "ten_usd", "extra_usd"),i)) for i in range(1,n+1)]
 s=aggregate(sample)
 from math import ceil
 assert s['usd_p50']==ceil(F(n,2)) and s['bp_p95']==ceil(F(19*n,20))
print('PASS quantiles')
