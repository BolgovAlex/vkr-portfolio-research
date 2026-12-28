"""S09-M4. Verify all recorded rows, or publish tables from saved certificates."""
import argparse
from collections import Counter
import csv
from fractions import Fraction as Q
import io
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import data
from data import HERE, need, sha
import lots
import proofs


def dump(obj):
    return (json.dumps(obj,ensure_ascii=False,indent=2,sort_keys=True,allow_nan=False)+'\n').encode()


def table(rows,fields=None):
    f=io.StringIO(newline='')
    writer=csv.DictWriter(f,fieldnames=fields or list(rows[0]),lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    return f.getvalue().encode()


def receipt(c):
    margin=c.get('margin',{})
    low=min(margin,key=lambda k:Q(margin[k]),default='')
    return dict(model=c['model'],signal=c['day'],rounding=c['rounding'],current=c['current'],
        status=c['status'],stage=c['stage'],reason=c.get('first_unproved',''),
        matrix_sha256=c['sha256'],m3_match=c.get('m3_matches',''),
        rank_minor_size=len(c.get('rank_minor',[])),active_total=c.get('active_total',''),
        dependent_total=c.get('dependent_total',''),active_caps=sum(g.startswith('upper') for g in c.get('face',[])),
        free_dimension=c.get('inclusion',{}).get('dimension',''),
        lipschitz_upper=c.get('inclusion',{}).get('lipschitz_upper',''),
        radius=c.get('inclusion',{}).get('radius',''),min_gross_lower=c.get('min_gross_lower',''),
        lambda_lower=c.get('lambda_bounds',[''])[0],h_lower=c.get('h_bounds',[''])[0],
        holds=len(margin) if c['status']=='PASS' else '',weakest=low,margin_lower=margin.get(low,''),
        certificate=proofs.filename(c['model'],c['day']))


def summary(rows,packets,cases):
    answer={}
    for model in data.BOOKS:
        r=[v for v in rows if v['model']==model]
        s=[p for p in packets if p['model']==model]
        known=[p for p in s if p['status']=='PASS']
        decisions=[v for v in r if v['control_sent']!='']
        holds=[v for v in r if v['rule']=='HOLD']
        changes=[v for v in decisions if v['control_sent']!=v['archive_sent']]
        outside=[v for v in holds if not v['near_r15']]
        selected=[c for c in cases if c['model']==model]
        minhold=min(holds,key=lambda v:Q(v['margin_min']),default=None)
        names=[v for v in r if v['classification'] in ('BUY','SELL') and v['rule']=='CELL']
        def edge(v):
            m=v['quantity']
            return min(Q(v['shares_lower'])-m,m+1-Q(v['shares_upper']))
        tight=min(names,key=edge,default=None)
        def witness(v,value):
            return dict(signal=v['signal'],security_id=v['security_id'],ticker=v['ticker'],lower=str(value))
        answer[model]=dict(
            states=len(s),systems=len(selected),passed=sum(c['status']=='PASS' for c in selected),
            dependent=sum(c['dependent_total'] is True for c in selected),
            inactive=sum(c['active_total'] is False for c in selected),
            coordinates=len(r),positive_before=sum(v['held']>0 for v in r),
            classes=dict(Counter(v['classification'] for v in r)),
            rules=dict(Counter(v['rule'] for v in r)),near=sum(v['near_r15'] for v in r),
            near_proven=sum(v['near_r15'] for v in holds),
            holds_outside_queue=[[v['signal'],v['security_id'],v['ticker']] for v in outside],
            hold_minus_one={k:sum(v[k]==-1 for v in holds) for k in
                ('exact_delta','binary_ratio_delta','binary_text_delta','archive_raw','archive_sent')},
            hold_across_cells=sum(int(Q(v['shares_lower']))!=int(Q(v['shares_upper'])) for v in holds),
            smallest_hold=witness(minhold,minhold['margin_min']) if minhold else None,
            minimum_distance_in_trading_cell=witness(tight,edge(tight)) if tight else None,
            complete_packets=len(known),unknown_packets=len(s)-len(known),
            archive_lines=sum(p['archive_lines'] for p in s),comparable_archive_lines=sum(p['archive_lines'] for p in known),
            control_lines=sum(p['control_lines'] for p in known),
            archive_binding=sum(Q(p['archive_scale'])<1 for p in s),
            control_binding=sum(Q(p['control_scale'])<1 for p in known),
            changed_raw=sum(p['changed_raw'] for p in known),changed_sent=len(changes),
            changed_sent_by_class=dict(Counter(v['classification'] for v in changes)),
            changed_packets=sum(p['changed_sent']>0 for p in known),
            reserve_floor_usd=str(min(Q(p['control_remaining']) for p in known)) if known else None)
    return answer


def saved(archive):
    for key in archive.order:
        path=HERE/proofs.filename(*key)
        content=path.read_bytes()
        record=json.loads(content)
        state=record['state']
        need((state['model'],state['day'])==key,'state filename')
        if 'input_error' in record:
            yield record,None,sha(content)
        else:
            d,_,_,_,_,package=archive.get(*key)
            need(d==state,'state data')
            yield record,package,sha(content)


def generate(archive,records):
    rows,packets,cases,log=[],[],[],[]
    outputs={}
    files={}
    for i,(record,actual,digest) in enumerate(records,1):
        m,d=record['state']['model'],record['state']['day']
        need((m,d)==archive.order[i-1],'schedule')
        path=proofs.filename(m,d)
        files[path]=digest
        log.append(dict(step='state',index=i,model=m,signal=d,path=path,sha256=digest))
        for c in record['cases']:
            line=receipt(c)
            cases.append(line)
            log.append(dict(step='proof',model=m,signal=d,rounding=c['rounding'],current=c['current'],
                            stage=c['stage'],status=c['status'],reason=line['reason']))
        if 'input_error' in record:
            log.append(dict(step='packet',status='UNKNOWN',model=m,signal=d,reason=record['input_error']))
            continue
        r,p=lots.packet(archive,record,actual)
        rows+=r
        packets.append(p)
        log.append(dict(step='packet',model=m,signal=d,status=p['status'],unresolved=p['unresolved'],
                        positions=len(r),holds=sum(v['rule']=='HOLD' for v in r),changes=p['changed_sent']))
    need(len(files)==24 and len(cases)<=96,'budget')
    need(len(rows)==sum(int(archive.decisions[p['model'],p['signal']]['targets']) for p in packets),'support')
    if len(packets)==24:
        need(Counter(r['model'] for r in rows)=={'H':229,'B':211},'population')
        need({(r['model'],r['signal'],r['security_id']) for r in rows if r['near_r15']}==archive.near.keys(),'queue')
    counts=summary(rows,packets,cases)
    log.append(dict(step='stop',states=24,systems=len(cases),keys=len(rows),engine_calls=0,
                    optimizer_calls=0,training_calls=0,unverified_inputs=24-len(packets)))
    columns=list(rows[0]) if rows else ['model','signal','security_id']
    outputs['lots.csv']=table(rows,columns)
    outputs['packets.csv']=table(packets,None if packets else ['model','signal','status'])
    outputs['proofs.csv']=table(cases,None if cases else ['model','signal','status'])
    outputs['holds.csv']=table([v for v in rows if v['rule']=='HOLD'],columns)
    outputs['changes.csv']=table([v for v in rows if v['control_sent']!='' and
                                   (v['control_sent']!=v['archive_sent'] or v['archive_raw']!=v['control_raw'])],columns)
    outputs['summary.json']=dump(counts)
    outputs['journal.jsonl']=b''.join(proofs.encode(line) for line in log)
    outputs['outputs.json']=dump({**files,**{k:sha(v) for k,v in outputs.items()}})
    return outputs,counts


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--write-tables',action='store_true',help='First serialization only, from archived evidence')
    parser.add_argument('--tables-only',action='store_true',help='Skip proof reconstruction')
    args=parser.parse_args()
    data.verify()
    archive=data.Archive()
    stream=saved(archive) if args.write_tables or args.tables_only else proofs.proofs(archive,False)
    outputs,summary_rows=generate(archive,stream)
    for path,b in outputs.items():
        dest=HERE/path
        if args.write_tables:
            with dest.open('xb') as f:
                f.write(b)
        need(dest.read_bytes()==b,path)
    print('MATCH',sha(outputs['outputs.json']))
    for k,item in summary_rows.items():
        print(k,item['passed'],'systems',item['rules'],item['complete_packets'],'packets',
              item['changed_sent'],'changed submissions')


if __name__=='__main__':
    main()
