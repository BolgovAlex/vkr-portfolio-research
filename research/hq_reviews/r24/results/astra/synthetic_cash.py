"""Искусственные тесты независимого денежного контроля"""
import sys
from pathlib import Path
from fractions import Fraction as F

sys.path.insert(0,str(Path(sys.argv[1]).resolve()))
from audit_cash import ledger, prices, RATE

for side, sign in (("BUY",1),("SELL",-1)):
    key = ("d","H")
    order = {"qty":"3", "close_usd":"100", "limit_usd":str(100+sign)}
    p = {"H":order,"B":dict(order,qty="1"),"M":order}
    signed = 100+sign*F(1,10)
    witness = dict(capacity="2",at_close="1",close_usd="100",tail_price_usd=str(signed))
    ladder = prices(("d","X",side),p,"10","FREE_CAP",witness)
    assert ladder == [100,signed] and sum(ladder[:1])==100
    gross=sum(ladder)
    impact=F(1,10)
    commission=gross*RATE
    assert commission == F(6,100)+sign*F(3,10**5)
    account=dict(signal_cash_usd="500",payment_after_trades_usd="10",closing_rights_usd="4",reserved_usd="304" if sign==1 else "0",
                 signal_nav_usd="814")
    pos={("d","H","X"):dict(held="3",close_usd="100")}
    trades=dict(X=(side,2,gross,commission,impact))
    result=ledger(key,account,pos,trades,False)
    assert result["nav_usd"]==814-impact-commission
    assert result["cash_usd"]==(510 if sign==-1 else 510-gross-commission)
    assert result["pending_usd"]==(0 if sign==1 else gross-commission)
    assert result["equity_usd"]==300+sign*200
    assert prices(("d","X",side),p,"10","FREE_CAP",dict(witness,capacity="0",at_close="0")) == []
    for bad in (dict(witness,tail_price_usd="100"),dict(witness,capacity="4"),dict(witness,at_close="-1")):
        try:
            prices(("d","X",side),p,"10","FREE_CAP",bad)
        except ValueError:
            continue
        raise RuntimeError("invalid witness accepted")
    print("PASS",side)
