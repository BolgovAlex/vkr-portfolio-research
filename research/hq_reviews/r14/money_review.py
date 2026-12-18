"""Independent reconstruction from the inputs in the portable R14 subset."""
import csv, io, json, hashlib
from pathlib import Path
from fractions import Fraction as Q
from decimal import Decimal as D, getcontext
from collections import defaultdict
getcontext().prec=70
if not __debug__:
    raise RuntimeError('No -O')
pins={"money_table.csv":"a104c806fc0e607a1d9abfef6a89d10b9e2692a6","monthly_effects.csv":"bb6a72ae9da7fdc7e7608dc18d70a15f59953d2b","c4-result.json":"ddd2b0725529d6ae95953be5936a3fa160c776dc","independent-ledger.json":"c93fb86d65ae9362a16940c9794bebd282d5062d","t2_status.csv":"9efc0f820ebe6bd9c12017ec2da98664eefdea48"}
def check(name,b):
    blob=hashlib.sha1(b'blob %d\0'%len(b)+b).hexdigest()
    assert blob==pins[name],(name,blob,pins[name])
    return b
def d(a):
    s=Q(a)
    return D(s.numerator)/s.denominator
def tab(s):return list(csv.DictReader(io.StringIO(s.decode('utf-8'))))
root=Path(__file__).resolve().parent
files=[root/s for s in ("research/hq_reviews/r11/monthly_effects.csv", "c4/c4-result.json", "c4/independent-ledger.json", "t2_status.csv")]
m,g,u,r=[check(t.name,t.read_bytes()) for t in files]
ref=tab(check("money_table.csv",Path(__file__).with_name("money_table.csv").read_bytes()))
rebuild={}
def put(key,unit,value):
    assert key not in rebuild
    rebuild[key]=(unit,format(d(value),'.12f'))
series=defaultdict(list)
for row in tab(m):series[row['path']].append(row)
assert len(series)==4 and all(len(z)==12 for z in series.values())
masses=[D(1)/9,D(4)/9,D(4)/9]
def tail(v):
    x=sorted(zip(v,masses),reverse=True)
    total=D('.01')
    out=0
    for z,weight in x:
        share=min(total,weight)
        out+=z*share
        total-=share
    return out*100
for ctrl in ('equal','history','no_cap','cap_2_5'):
    gtot=[]
    losses=[[],[]]
    for k in ('0','1','2','2021'):
        vals=[]
        for i,col in enumerate(('B',ctrl)):
            curr=D(100000)
            val=0
            for row in series[k]:
                assert curr==d(row[col+'_start_usd'])
                nxt=d(row[col+'_end_usd'])
                val+=(nxt/curr).ln()
                curr=nxt
            vals.append(val)
            if k!='2021':
                losses[i].append(D(100000)-curr)
        gtot.append((vals[0]-vals[1])*10000)
    label='B_minus_'+ctrl
    put(('S09-D3','M04',label),'bp',sum(p*z for p,z in zip(masses,gtot[:3])))
    put(('S09-D3','2021',label),'bp',gtot[3])
    put(('S09-D3','M04',label+'_ES99_loss'),'USD',tail(losses[0])-tail(losses[1]))
c=json.loads(g)
other=json.loads(u)
n={} 
b={}
v={}
for k,x in other['outcome']['branches'].items():
    n[k]=sum(Q(z) for z in x['components'].values())
    assert n[k]==Q(c['roles'][k]['nav_components_usd']['nav_usd'])
    b[k]=Q(x['gross_buys'])
    v[k]=sum(Q(x[z]) for z in ('bought_payments','bought_closing_value','bought_claims'))-b[k]*Q(10003,10000)
    assert v[k]==Q(c['roles'][k]['purchase_payoff_usd'])
for k in ('S','F','M'):
    assert n['J']-n[k]==v['J']-v[k]
    volume=(b['J']-b[k])*v[max(('J',k),key=b.get)]/max(b['J'],b[k])
    comp=n['J']-n[k]-volume
    ln=d(n['J']).ln()-d(n[k]).ln()
    for z,unit,value in [('NAV','USD',n['J']-n[k]),('volume','USD',volume),('composition','USD',comp),('log','log',ln)]:
        put(('P37-C4','2021-08-31','J-'+k+'_'+z),unit,value)
worst={}
for row in tab(r):
    cash,sale,shares=(Q(row[u+'_usd']) for u in ('settled_cash','unsettled_sales','equity'))
    z=100000-(cash+sale+shares*Q(4,5)*Q(99,100))
    assert z==Q(row['loss_after_writeoff_usd'])
    worst[row['key']]=z
assert len(worst)==90
put(('M05-T2','A_B_C','worst_loss'),'USD',max(worst.values()))
put(('M05-T2','A_B_C','slack'),'USD',10000-max(worst.values()))
assert len(rebuild)==len(ref)==26
for x in ref:
    key=x['experiment'],x['window'],x['metric']
    assert rebuild.pop(key)==(x['unit'],x['value']),x
assert not rebuild
print('Independent check: 26/26 values and units, max loss',max(worst,key=worst.get),flush=True)
