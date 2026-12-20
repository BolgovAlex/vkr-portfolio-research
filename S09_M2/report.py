"""Read-only reconstruction of R15 metrics. No solver or trading imports."""
import argparse
from decimal import Decimal as D, getcontext
from fractions import Fraction as Q
import json
import os
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import common as c
from common import need, file_sha, read, BASE, RUN, HERE, BRANCH, H, B

getcontext().prec=60
WEIGHTS=list(map(Q,c.WEIGHTS))
FILE=HERE/'result.json'
LOG=HERE/'steps.jsonl'


def dec(q):
    return D(q.numerator)/D(q.denominator)


def measure(terminal):
    need(len(terminal)==3 and min(terminal)>0,'complete distribution')
    loss=[100000-x for x in terminal]
    cum=Q()
    for v,p in sorted(zip(loss,WEIGHTS)):
        cum+=p
        if cum>=Q(19,20):
            break
    tail=sum(w*max(x-v,0) for w,x in zip(WEIGHTS,loss))
    exceed=sum((w for w,x in zip(WEIGHTS,loss) if x>25000),Q())
    mean_log=sum(dec(w)*dec(x).ln() for w,x in zip(WEIGHTS,terminal))
    return dict(VaR95_USD=v,ES95_USD=v+20*tail,P_gt_25000=exceed,
                expected_log_NAV=mean_log,log_growth_bp=(mean_log-D(100000).ln())*10000)


def present(x):
    if x is None:
        return None
    return {k:str(t) if k.startswith('P_') else format(dec(t) if isinstance(t,Q) else t,'f')
            for k,t in x.items()}


def risk(books,complete):
    metrics={}
    for name in ('H','B','M'):
        if name=='M' and not complete:
            metrics[name]=None
            continue
        paths=books[name]
        need([r['weight'] for r in paths]==c.WEIGHTS,'law')
        metrics[name]=measure([Q(r['accounting']['terminal_nav_usd']) for r in paths])
    gaps={}
    for a,b in [('H','M'),('B','H'),('B','M')]:
        u,v=metrics[a],metrics[b]
        gaps[a+'-'+b]={k:u[k]-v[k] for k in u} if u and v else None
    if complete:
        for k,t in gaps['B-M'].items():
            need(abs(t-gaps['H-M'][k]-gaps['B-H'][k])<D('1e-49'),'addition '+k)
    return dict(standalone={k:present(v) for k,v in metrics.items()},
                pairs={k:present(v) for k,v in gaps.items()},
                primary_H_minus_M_USD=present(gaps['H-M'])['VaR95_USD'] if complete else None)


def compact(b,w):
    need(b['status']=='complete' and b['missing_input'] is None,'completed book')
    a=b['accounting']
    need(Q(a['maximum_nav_error_usd'])==0,'money')
    need(Q(a['fees_usd'])==Q(a['traded_notional_usd'])*Q(3,10000),'fees')
    return dict(weight=w,accounting=a,summary=b['summary'],refusals=b['execution_refusals'],
                ledger_sha256=b['ledger_sha256'])


def archived(lock):
    p=c.MOP+'annual_replay/result.json'
    need(file_sha(BASE/p)==lock['base'][p],'M04 archive')
    saved=read(BASE/p)
    need(saved['market_weights']==dict(zip('012',c.WEIGHTS)),'archive law')
    return {code:[compact(saved['books'][k][name],w) for k,w in zip('012',c.WEIGHTS)]
            for code,name in [('B',B),('H',H)]}


def first(left,right,keys=()):
    if c.enc(left)==c.enc(right):
        return None
    if isinstance(left,dict) and isinstance(right,dict) and left.keys()==right.keys():
        for k in sorted(left):
            out=first(left[k],right[k],keys+(k,))
            if out:
                return out
    elif isinstance(left,list) and isinstance(right,list) and len(left)==len(right):
        for i,(l,r) in enumerate(zip(left,right)):
            out=first(l,r,keys+(i,))
            if out:
                return out
    if isinstance(left,(dict,list)) or isinstance(right,(dict,list)):
        return dict(path=keys,expected_sha256=c.sha(c.enc(left)),observed_sha256=c.sha(c.enc(right)))
    return dict(path=keys,expected=left,observed=right)


def from_rows(lock):
    c.verify(lock,modules=False)
    status=read(RUN/'status.json')
    need(status['inputs_sha256']==file_sha(c.LOCK),'frozen manifest')
    books=archived(lock)
    books['M']=[]
    control={}
    prefixes={}
    accepted=[]
    for label in status['attempts']:
        path=RUN/(label+'.json')
        if not path.exists():
            need(status['status']=='UNKNOWN' and label==status['attempts'][-1],'missing rows')
            break
        b=read(path)
        case=lock['cases'][label]
        need(b['label']==label and b['weight']==case['weight'] and b['input_sha256']==case['sha256'],'case binding')
        if b['status']!='complete':
            need(status['status']=='UNKNOWN','incomplete')
            break
        need(c.receipt(b)==b['ledger_sha256'],'ledger receipt')
        if label=='identity':
            nominal=read(BASE/(c.MOP+'nominal_backtest/result.json'))['branches'][BRANCH]
            reference=c.cut(nominal,c.END)
            need(c.receipt(reference)==lock['controls'][BRANCH],'control source')
            control=compact(b,'0')
            control['first_differences']={k:first(reference[k],b[k]) for k in c.FIELDS
                                          if c.enc(reference[k])!=c.enc(b[k])}
            if status['identity_mismatches'] is not None:
                need(list(control['first_differences'])==status['identity_mismatches'],'control result')
        elif label.startswith('prefix'):
            prefixes[label]=compact(b,'0')
        elif label in status['accepted']:
            early=read(RUN/('prefix'+label[-1]+'.json'))
            c.compare_fields(early,c.cut(b,c.CUT))
            books['M'].append(compact(b,case['weight']))
            accepted.append(label)
    need(accepted==status['accepted'],'accepted order')
    return dict(status=status,books=books,identity=control,prefixes=prefixes,
                files={p.name:file_sha(p) for p in RUN.iterdir() if p.is_file()})


def verify_result(lock,report,log):
    s=report['status']
    need(s['inputs_sha256']==file_sha(c.LOCK),'manifest')
    need(c.sha(log)==report['files']['steps.jsonl'],'log bytes')
    steps=[json.loads(line) for line in log.splitlines()]
    labels=[e['label'] for e in steps if e['step']=='before']
    need(labels==s['attempts']==c.LABELS[:len(labels)],'order')
    need([e['number'] for e in steps if e['step']=='solve_before']==list(range(1,s['solves']+1)),'decisions')
    need(s['solves']<=54 and s['returned']<=s['solves'],'budget')
    complete=s['status']=='complete'
    m=report['books']['M']
    need(s['accepted']==c.LABELS[4:4+len(m)],'acceptance')
    need(Q(s['unknown_mass'])==1-sum(WEIGHTS[:len(m)]),'unknown mass')
    if report['identity']:
        bad=[k for k in c.FIELDS if report['identity']['ledger_sha256'][k]!=lock['controls'][BRANCH][k]]
        if s['identity_mismatches'] is not None:
            need(bad==s['identity_mismatches'] and (not bad or labels==['identity']),'identity gate')
        else:
            need(not complete and labels==['identity'],'no identity admission')
    for label in labels:
        detail=[e for e in steps if e['label']==label]
        before,after=detail[0],detail[-1]
        case=lock['cases'][label]
        need(before['step']=='before' and before['weight']==case['weight'] and
             before['input_sha256']==case['sha256'] and after['step']=='after','case journal')
        if after['status']!='pass':
            need(label==labels[-1] and after['status']=='stop' and not complete,'stop')
            continue
        if label=='identity':
            book=report['identity']
        elif label.startswith('prefix'):
            book=report['prefixes'][label]
        else:
            book=m[int(label[-1])]
        need(book['weight']==case['weight'] and book['ledger_sha256']==after['ledger_sha256'],'mode binding')
        calls=case['signals']
        need(len(detail)==2*calls+2 and all(detail[2*i+1]['step']=='solve_before' and
             detail[2*i+2]['step']=='solve_after' and detail[2*i+2]['success'] for i in range(calls)),
             'optimization journal')
    if complete:
        need(len(m)==3 and s['returned']==s['solves']==54 and s['seconds']<3600,'budget completion')
    else:
        need(s['reason'] and len(m)<3,'stop reason')
    for code,records in archived(lock).items():
        need(report['books'][code]==records,'archival '+code)
    return risk(report['books'],complete)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('action',choices=['save','check','public'])
    args=parser.parse_args()
    lock=read(c.LOCK)
    if args.action=='public':
        payload=read(FILE)
        need(verify_result(lock,payload,LOG.read_bytes())==payload['risk'],'metrics')
    else:
        payload=from_rows(lock)
        log=(RUN/'steps.jsonl').read_bytes()
        payload['risk']=verify_result(lock,payload,log)
        if args.action=='save':
            with FILE.open('xb') as f:
                f.write((json.dumps(payload,ensure_ascii=False,indent=2,sort_keys=True)+'\n').encode())
            with LOG.open('xb') as f:
                f.write(log)
        else:
            need(c.enc(payload)==c.enc(read(FILE)) and LOG.read_bytes()==log,'changed evidence')
    print(payload['status']['status'],payload['status']['solves'],payload['status']['unknown_mass'])
    print(json.dumps(payload['risk'],indent=2))
    print('SHA256',file_sha(FILE))


if __name__=='__main__':
    main()
