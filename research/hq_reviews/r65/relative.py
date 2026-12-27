"""Стресс на каждый доллар исполнения и нехватка резерва на сохраненных заявках"""
from collections import Counter
import csv
from decimal import Decimal, localcontext
from fractions import Fraction as F
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent/"r64"))
import funding as f


def decimal(x, digits):
    with localcontext() as ctx:
        ctx.prec = 48
        return format(Decimal(x.numerator)/Decimal(x.denominator),f".{digits}f")


def save(out, name, rows):
    with (out/(name+".csv")).open("x", encoding="utf-8", newline="") as stream:
        writer=csv.DictWriter(stream,fieldnames=list(rows[0]),lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def terms():
    lines,_,n=f.constraints()
    orders=f.read(f.X/"r63/fixed/orders.csv")
    checks=f.read(f.X/"r63/results/sol_3/output/packages.csv")
    assert len(checks)==12 and len(orders)==142 and len(lines)==24
    caps, slack, reserve, total, turnover = [], {}, Counter(), Counter(), Counter()
    for r in checks:
        slack[r["model"],r["signal"],"submit"]=int(r["reserve_slack_micro"])
        slack[r["model"],r["execution"],"debit"]=int(r["execution_slack_micro"])
    for row in orders:
        m=row["model"]
        q,a,l,p=[int(row[x]) for x in ("order","fill","limit_cents","close_cents")]
        if q>0:
            reserve[m,row["signal"]]+=q*l*f.BUY
        if not a:
            assert (q>0 and p>l) or (q<0 and p<l)
            continue
        caps.append((F(abs(l-p),p),m,row["date"],row["security_id"],p,l))
        total[m]+=abs(a)*p*(f.BUY if a>0 else f.SELL)
        turnover[m]+=abs(a)*p*10000
    assert len(caps)==122 and len(slack)==24
    # В наклоне только оплаченные покупки и уже доступные продажи
    conditions=[]
    for m,d,phase,b,_,div,pay in lines:
        paid=f.START-b-(reserve[m,d] if phase=="submit" else 0)
        assert paid>=0 and b+div[0]+pay[0][0]==slack[m,d,phase]
        conditions.append((m,d,phase,b,paid,div,[v for v,_ in pay]))
    return conditions,caps,total,turnover,orders,n


def cut(lines, k, j):
    limits=[]
    for m,d,phase,b,paid,div,sales in lines:
        slack=b+div[j]+sales[k]
        amount=paid+sales[k]
        if slack<0:
            return None,(m,d,phase,slack,amount)
        if amount:
            limits.append((F(slack,amount),(m,d,phase,slack,amount)))
    return min(limits)


def check(lines,orders,k,j,bp):
    # Прямые цены и остатки в масштабе 1/10000 микро-USD
    for m,d,phase,b,paid,div,sales in lines:
        available=(b+paid+div[j])*10000+sales[k]*(10000-bp)
        if available < paid*(10000+bp):
            return False
    for r in orders:
        order,fill,l,p=[int(r[x]) for x in ("order","fill","limit_cents","close_cents")]
        inside=p*(10000+bp)<=l*10000 if order>0 else p*(10000-bp)>=l*10000
        if inside != bool(fill):
            return False
    return True


def build(out):
    lines,caps,total,turnover,orders,n=terms()
    out.mkdir()
    borders,grid,cost=[],[],[]
    for name in ("H","B","M","ALL"):
        members="HBM" if name=="ALL" else name
        use=[r for r in lines if r[0] in members]
        price,_,day,key,p,l=min(r for r in caps if r[1] in members)
        cash,(m,d,phase,s,a)=cut(use,0,0)
        x=min(price,cash)
        bp=int(x*10000)
        book=[r for r in orders if r["model"] in members]
        assert check(use,book,0,0,bp) and not check(use,book,0,0,bp+1)
        borders.append(dict(book=name,price_limit=price,price_pct=decimal(price*100,9),
                            price_date=day,security=key,close_cents=p,limit_cents=l,
                            cash_limit=cash,binding_book=m,date=d,phase=phase,slack_micro=s,
                            exposed_micro=a,combined_pct=decimal(x*100,9),whole_bp=bp,
                            slack_usd=decimal((s-F(bp,10000)*a)/10**6,10),
                            next_slack_usd=decimal((s-F(bp+1,10000)*a)/10**6,10)))
    # Во всех трех книгах оцениваем стоимость одного и того же относительного сдвига
    price=min(caps)[0]
    x=min(price,cut(lines,0,0)[0])
    bp=int(x*10000)
    for m in "HBM":
        for tag,shift in (("one_bp",F(1,10000)),("whole_bp",F(bp,10000)),("boundary",x)):
            cost.append(dict(book=m,case=tag,relative=shift,turnover_micro=turnover[m],
                             gross_usd=decimal(shift*turnover[m]/10**6,8),
                             fee_change_usd=decimal(shift*(total[m]-turnover[m])/10**6,8),
                             total_usd=decimal(shift*total[m]/10**6,8)))
    for k in range(n):
        for j in range(n):
            cash,(m,day,phase,s,a)=cut(lines,k,j)
            upper=None if cash is None else min(price,cash)
            bp=None if upper is None else int(upper*10000)
            if bp is None:
                assert not check(lines,orders,k,j,0)
            else:
                assert check(lines,orders,k,j,bp) and not check(lines,orders,k,j,bp+1)
            grid.append(dict(sale_lag=k,dividend_lag=j,status="STOP" if upper is None else "OK",
                             fraction=upper,whole_bp=bp,book=m,date=day,phase=phase,
                             cash_slack_micro=s,exposed_micro=a))
    save(out,"limits",borders)
    save(out,"delays",grid)
    save(out,"costs",cost)
    print("MATCH 24 cash checks, 142 orders",len(grid),"lag pairs",Counter(r["whole_bp"] for r in grid))


if __name__=="__main__":
    build(Path(sys.argv[1]))
