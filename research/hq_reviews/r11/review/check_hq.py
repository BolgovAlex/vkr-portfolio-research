from decimal import Decimal as D, getcontext
from fractions import Fraction as Q
import hashlib, csv, io, re, sys, subprocess
from pathlib import Path
from math import prod
if not __debug__:
    raise SystemExit("Run without -O")
import monthly
getcontext().prec=85
repo = Path(sys.argv[1] if len(sys.argv)>1 else '.')
folder = Path(__file__).resolve().parents[1]
out=subprocess.check_output([sys.executable,'-B',str(folder / 'd2_check.py'),str(repo)],text=True)
file = folder / 'monthly_effects.csv'
assert hashlib.sha256(file.read_bytes()).hexdigest()=='4e99c551e8397243c0fcadbb19a062e101a1dd15d38c4a9f2e6ed4c7beb83aac'
hq=list(csv.DictReader(io.StringIO(file.read_text())))
assert len(hq)==48
def val(q):return D(q.numerator)/q.denominator
mine=monthly.verify(*monthly.load(repo))
bykey={(r['path'], r['start'], r['end'], r['peer']):r for r in mine}
keys=['history','equal','no_cap','cap_2_5']
series={}
nMoney=nDiff=0
for row in hq:
    key=row['path'],row['start'],row['end']
    for i,peer in enumerate(keys):
        rec=bykey.pop((*key,'cap25' if i==3 else peer))
        for t in ('start','end'):
            for role,col in (('X',peer),('B','B')):
                if role=='B' and i:continue
                q=rec[role+'_'+t]
                assert row[col+'_'+t+'_usd']==format(val(q),'.6f') and q==Q(row[col+'_'+t+'_usd'])
                nMoney+=1
        assert D(row['B_minus_'+peer+'_log_bp'])==D(format(rec['delta_bp'],'.12f'))
        nDiff+=1
        series[key,peer]=rec['B_end']*rec['X_start']/(rec['B_start']*rec['X_end'])
assert not bykey
print(nMoney,'money',nDiff,'log deltas')
for label in ['M04','2021']:
    days=sorted({k[0][1] for k in series if (k[0][0]=='2021')==(label=='2021')})
    for peer in keys:
        d=9 if label=='M04' else 1
        pathsets={'0':1,'1':4,'2':4} if d==9 else {'2021':1}
        gross={}
        for day in days:
            hits=[(k,v) for (k,c),v in series.items() if k[1]==day and k[0] in pathsets and c==peer]
            assert len(hits)==len(pathsets)
            gross[day]=prod(x**pathsets[k[0]] for k,x in hits)
        total=prod(gross.values())
        without={day:prod(x for s,x in gross.items() if s!=day) for day in days}
        ratios=total,without[days[-1]],gross[days[-1]],min(without.values()),max(without.values())
        vals=[format(val(q).ln() * 10000 / d,'+.6f') for q in ratios]
        ref=[r for r in out.splitlines() if r.startswith(label+' '+peer+' total')][0].split()[-5:]
        assert vals==ref,(vals,ref)
        flips=[k for k,q in without.items() if (q-1)*(total-1)<0]
        print(label,peer,*vals,'flip',flips)
print('PASS')
