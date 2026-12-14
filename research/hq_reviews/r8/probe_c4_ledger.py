"""Reconcile attribution on invented calendar only. No market imports."""
from datetime import date
from decimal import Decimal as D
from fractions import Fraction as Q
from itertools import product
from pathlib import Path
from hashlib import sha256
from types import ModuleType
import sys


if not __debug__ or len(sys.argv) != 2:
    raise SystemExit("python -B probe_c4_ledger.py <core/attribution.py>")
src = Path(sys.argv[1]).read_bytes()
assert sha256(src).hexdigest()=='34185b99a76c5460b95ffd1a2b454d8d2d4ab4779b22d7c96f7b82902647dfcf'
pkg=ModuleType("scratch")
pkg.__path__=[]
sys.modules["scratch"]=pkg
sel=ModuleType("scratch.selection")
sel.FEE=D("0.0003")
sys.modules["scratch.selection"]=sel
candidate=ModuleType("scratch.attribution")
candidate.__package__="scratch"
exec(compile(src,"attribution.py","exec"),vars(candidate))


EXEC=date(2000,1,3)
PAID=date(2000,1,8)
FUTURE=date(2000,2,1)
END=date(2000,1,21)
PRICES={'A':D('6.42'),'B':D('14.70')}

def ledger(a,b):
    gross=1123*a+1640*b
    fees=3*gross
    flows=17*a+35*2*a
    claims=23*b
    # Existing A and B have dividend rights before and after new purchases.
    # 3 A and 4 B before purchases. 2-for-1 on A just before second income.
    fills=[(EXEC,k,q,p,p*q*D('0.0003')) for k,q,p in [('A',a,D('11.23')),('B',b,D('16.40'))] if q]
    def event(k,day,open_lots,ratio,cents,paid):
        return dict(date=date(2000,1,day),security_id=k,opening_lots=open_lots,split_ratio=ratio,cash_per_share_usd=D(cents)/100,payable_on=paid)
    rights=[event("A",3,3,1,21,PAID),event("A",4,3+a,1,17,PAID),event("A",5,3+a,2,0,None),
            event("A",6,2*(3+a),1,35,PAID),event("B",7,4+b,1,23,FUTURE)]
    marked=(a+3)*2*642+(b+4)*1470
    settled=D(10_000_000_000-10_000*gross-fees+10_000*(3*21+3*17+6*35+flows))/1_000_000
    claim=D((4+b)*23)/100
    point=dict(date=END,positions={'A':2*(a+3),'B':4+b},marked_positions_usd=D(marked)/100,unsettled_sales_usd=D(0),settled_cash_usd=settled,dividend_receivables_usd=claim,nav_usd=settled+claim+D(marked)/100)
    expected=Q(10_000*(a*2*642+b*1470+flows+claims-gross)-fees,1_000_000)
    data=dict(fills=fills,daily=[point],dated_rights=rights)
    cohort=candidate.cohort(data,PRICES,EXEC)
    assert cohort["purchase_payoff_usd"]==expected
    return point,cohort,expected,Q(gross,100)


sample=[ledger(a,b) for a,b in product(range(7),repeat=2)]
tested=zero=0
for left,right in product(sample,repeat=2):
    result=candidate.compare(left[0],right[0],left[1],right[1],D(10000))
    expected=left[2]-right[2]
    assert result["nav_delta_usd"]==expected
    if not left[3] or not right[3]:
        assert result["composition_usd"] is result["volume_usd"] is None
        zero+=1
    else:
        # Verify the residual volume by its independent expression.
        vol=(left[3]-right[3])*(left[2]/left[3] if left[3]>right[3] else right[2]/right[3])
        assert result["volume_usd"]==vol
        assert result["composition_usd"]==expected-vol
    assert (result["log_growth_delta"]>0)==(expected>0)
    assert (result["log_growth_delta"]<0)==(expected<0)
    assert result["different_execution"] == (left[1]["executed_lots"] != right[1]["executed_lots"])
    tested+=1
print("synthetic matched pairs",tested,"undefined composition",zero)
point,cohort,*_=sample[-1]
for field in ("sales","common_rights","common_positions"):
    try:
        candidate.compare(point,point,cohort,{**cohort,field:None},D(10000))
    except ValueError:
        continue
    raise AssertionError(field)
print("mismatches rejected 3")
