"""Offline R11 review of published U2 and T1. No market data or trade simulator."""
from pathlib import Path
from fractions import Fraction as F
import csv, io, json, gzip, hashlib, sys, itertools
from collections import Counter, defaultdict
HERE=Path(__file__).parent
if len(sys.argv) != 4:
    raise SystemExit("Usage: post.py BASE U2_REPO T1_REPO")
BASE=Path(sys.argv[1])
U2=Path(sys.argv[2])/'M05_U2'
T1=Path(sys.argv[3])/'research/algorithm_growth/m05_t1_r10/evidence'
def check(ok,why):
    if not ok: raise ValueError(why)
def pinned(file,digest):
    raw=file.read_bytes()
    check(hashlib.sha256(raw).hexdigest()==digest,file)
    return raw
def publish(folder,prefix,name,digest):
    return pinned(folder/name,digest)
u=json.loads(publish(U2,'u','inputs.json','e895f502c2bbcd84e95dd99c0a43b3eca785fc134e145ac435b542e107f40abc'))
raw=publish(U2,'u','classification.csv','85a73751e13347c02203293de428fb5f9c613c9e567ae02689f92756a4e52599')
proof=json.loads(publish(U2,'u','proofs.json','64747e7db0c798da15b998bead4a60eaba80b5c039521be8653e359597ab9238'))
t=json.loads(publish(T1,'t','results.json','9f5a0951c23c00cc56c655fea00a7db703aa1c21c010cf13e3a7e6fdbc96ef58'))
trev=json.loads(publish(T1,'t','independent-review.json',t['independent_review_sha256']))
ti=json.loads(publish(T1,'t','inputs.json','ee686767d3db21fec8de292228fa55c1311a44ff2db3bac8290a638a71c34a32'))
check(trev['status']==t['status']=='VERIFIED' and trev['canonical_trace_pins_verified'],'T1 status')
check(len(u)==25 and ti['base_revision']=='f434111fe22c259a61ba0f2f3e01042a452af96c','T1 revision')
def source(file):
    path='research/algorithm_growth/annual_joint_caps/'+file
    pin=next(r for r in u if r['path']==path)
    data=pinned(BASE/path,ti['locked_inputs_sha256'][file])
    check(hashlib.sha1(f'blob {len(data)}\0'.encode()+data).hexdigest()==pin['blob'],'blob')
    check(hashlib.sha256(data).hexdigest()==pin['sha256'],'pin')
    return json.loads(gzip.decompress(data) if file.endswith('gz') else data)
p=source('protocol.json')
fam=p['families']
windows=source('transfer/paths.json.gz')
windows[p['origin']]=source('paths.json.gz')
R={}; H={}; E={}; L={}; potential={}; rows={z['key']:z for z in csv.DictReader(io.StringIO(raw.decode()))}
for origin,books in windows.items():
    for m,report in enumerate(books):
        check(report['mode']==m and F(report['market']['weight'])==F([1,4,4][m],9),'weight')
        for method in ('kelly','markowitz'):
            for mask,acc in report['results']['conservative/'+method+'/20'].items():
                key=f'{origin}/{m}/{method}/{mask}'
                z=rows[key]; H[key]=acc['trace_sha256']
                check(z['trace_sha256']==H[key] and z['actual']=='UNKNOWN','identity')
                E[key]=F(acc['retained_equity_usd']); L[key]=100000-F(acc['nav_usd'])
                fee=F(acc['fees_usd']); V=fee*F(10000,3); S0=(V-E[key]-L[key]+fee)/2
                t0=10000-L[key]-F('0.208')*E[key]
                check(t0==F(z['t']) and F(z['V'])==V and F(z['S0'])==S0,'slack')
                cap=min(F(acc['nav_usd'])-E[key],2*S0)
                check(cap==F(z['cap']) and cap>t0+F(1,100),'ambiguity')
                potential[key]=cap
                for n in (3,4,5):
                    upper=F(n,100)*(S0+E[key])/(1+F(n,200))
                    check(F(z[f'U{n}'])==upper and (z[f'if{n}']=='UNKNOWN')==(upper>t0),'conditional')
check(len(H)==len(rows)==90 and len(set(H.values()))==85,'size')
known=set()
for r in t['results']:
    method,mask=r['book'].split('-')
    k='2018-04-30/0/'+method+'/'+mask
    cert=trev['books'][r['book']]
    check(cert['trace_sha256']==r['trace_sha256']==H[k] and r['witness_sha256']==cert['witness_sha256'],'trace')
    check(F(cert['rights'])==F(r['dividend_receivables_usd'])==F(cert['unsettled_sales'])==0,'R')
    check(F(cert['cash'])+E[k]==F(r['nav_usd'])==100000-L[k],'NAV')
    check(F(cert['rights_accrued'])==F(cert['rights_paid'])==F(r['paid_dividends_usd']),'claims')
    check(F(cert['margin_after_writeoff'])==F(r['slack_usd'])==F(rows[k]['t']),'margin')
    check(cert['nav_neutral_mutation_rejected'],'mutation')
    known.add(H[k])
unseen={k for k in H if H[k] not in known}
check(len(known)==3 and len(unseen)==87 and len(set(H[k] for k in unseen))==82,'remaining')
print('verified T1 3 keys and hashes. UNKNOWN 87 keys, 82 distinct hashes')
def probability_interval(m0,m1):
    m0,m1=F(m0),F(m1); limit=F(1,100)
    if min(m0,m1)>limit:return []
    if max(m0,m1)<=limit:return [F(0),F(1)]
    cut=(limit-m0)/(m1-m0)
    return [F(0),cut] if m0<m1 else [cut,F(1)]
laws={}
for d,m,f in itertools.product(windows,('kelly','markowitz'),fam):
    law=d+'/'+m+'/'+f
    pairs=fam[f]
    bykey={}
    for mode,c in enumerate([1,4,4]):
        for a in ('base',*pairs):
            k=f'{d}/{mode}/{m}/{a}'
            bykey[k]=(F(c,9),F(0)) if a=='base' else (F(0),F(c,18))
    laws[law]=bykey
for n in (0,3,4,5):
    for stage,banned in [('prior',set()),('T1',known)]:
        gaps={k for k in H if H[k] not in banned and (not n or rows[k][f'if{n}']=='UNKNOWN')}
        extreme=[]
        for law,weights in laws.items():
            a,b=[sum((w[i] for k,w in weights.items() if k in gaps),F(0)) for i in [0,1]]
            if n and stage=='prior':
                c=next(x for x in proof['gaps_by_q'] if x['law']==law and x['percent']==n)
                check(F(c['p0'])==a and F(c['p1'])==b and list(map(F,c['certified_q']))==probability_interval(a,b),'q')
            lohi=probability_interval(a,b)
            extreme.append(lohi)
        lo=max((t[0] for t in extreme if t),default=F(0))
        hi=min((t[1] for t in extreme if t),default=F(1))
        joint=[] if not all(extreme) or lo>hi else list(map(str,(lo,hi)))
        if n and stage=='prior': check(joint==proof['common_certified_q'][str(n)],'joint')
        print('rho',n or 'unconfirmed',stage,'unknown',len(gaps),len({H[k] for k in gaps}),'q',joint)
        if stage=='T1' and n==5: print('remaining at hypothetical 5%',sorted(gaps))
def loss(k,x):return L[k]+(1+4*x)*E[k]/5
end=F(657602219,6694224000)
first=['2018-04-30/0/'+k for k in ('kelly/pair_24','kelly/pair_34','markowitz/pair_24','kelly/base')]
check({H[k] for k in first[:3]}==known and len({H[k] for k in first})==4,'first')
for x in (0,F(1,100),end):
    ranking=sorted(H,key=lambda k:loss(k,x),reverse=True)
    check(ranking[:4]==first and loss(ranking[3],x)>loss(ranking[4],x),'same four')
    check(loss(first[0],x)==F('9342.397781')+F('6694.224')*x,'known envelope')
    check(loss(first[3],x)==F('7627.846684')+F('6819.584')*x,'remaining envelope')
    print('eps',x,'minimal conditional slacks before/after 1,2,3 zeros',*[f'{float(10000-loss(k,x)):.6f}' for k in first])
check(min(potential.values())>2400,'caps do not bind')
x=F(1,100); D=10000-loss(first[3],x)
check(D==F('2303.957476') and D-F(rows[first[0]]['t'])==F('1713.297497'),'delta')
# Extremes of the difference at the same q, same error, separate unknown residuals.
# q > 9/50 gives each method's pair_24 mass > 1%; q=1/2 makes each base mass >1%.
for x in (-F(1,100),F(1,100)):
    bounds=[]
    for m in ['kelly','markowitz']:
        W=laws['2018-04-30/'+m+'/separated']
        endpoints=[]
        for d in (0,D):
            lo=[(loss(k,x)+(d if k in unseen else 0),k) for k in W]
            v,key=max(lo)
            check(key=='2018-04-30/0/'+m+('/base' if d else '/pair_24'),'active')
            check(sum(W[key])/2>F(1,100),'weight')
            endpoints.append(v)
        bounds.append(endpoints)
    lower=bounds[0][0]-bounds[1][1]
    upper=bounds[0][1]-bounds[1][0]
    print('common error',x,'matched B separated q=1/2',float(lower),float(upper))
    check((lower,upper)==(tuple(map(F,['989.632953','1901.394577'])) if x<0 else tuple(map(F,['1040.529113','1956.552977']))),'paired')
print('PASS fixed scenarios only')
