"""R15. One admission, a serial budget and an irreversible stop."""
import argparse
from fractions import Fraction as F
import gzip
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import time
import traceback

sys.path.insert(0,str(Path(__file__).resolve().parent))
import common as c
from common import need, RUN, BASE, WORK, HERE
from worker import journal, stamp


def metadata(lock,label):
    pin=lock['cases'][label]
    weight=c.WEIGHTS[int(label[-1])] if label.startswith('full') else '0'
    need(pin['weight']==weight,'mass')
    end=c.CUT if label.startswith('prefix') else c.END
    calendar=[d for d in lock['calendar'] if d<=end]
    return dict(label=label,weight=weight,calendar=calendar,sha256=pin['sha256'],
                environment=lock['environment'],modules=lock['modules'])


def launch(meta,mode,limit):
    need(limit>0,'time limit')
    return subprocess.run([sys.executable,'-B','-s','-P',str(HERE/'worker.py'),mode],
        env={**os.environ,'M2_AUTH':meta.get('token','')},input=c.enc(meta),
        capture_output=True,timeout=limit)


def admission(lock,test):
    need(not RUN.exists(),'attempt already consumed')
    need(len(os.sched_getaffinity(0))==1,'one CPU')
    c.verify(lock,modules=False)
    need(lock['implementation']==c.ID and set(lock['cases'])==set(c.LABELS),'implementation')
    need(lock['mutations']==['remove-last-'+k for k in c.FIELDS]+['empty','future-event'],'negatives')
    for label in c.LABELS:
        meta=metadata(lock,label)
        raw=gzip.decompress((WORK/(label+'.json.gz')).read_bytes())
        need(c.sha(raw)==meta['sha256'],'input '+label)
        c.check_data(json.loads(raw),meta['calendar'],label)
        if test:
            result=launch(meta,'--data-check',300)
            need(result.returncode==0,result.stderr.decode())
            print(result.stdout.decode().strip())
    if test:
        c.dump(WORK/'gate.json',dict(lock=c.file_sha(c.LOCK),utc=stamp(),tested=c.LABELS))
    else:
        pre=c.read(WORK/'gate.json')
        need(pre['lock']==c.file_sha(c.LOCK) and pre['tested']==c.LABELS,'data gate')


def authorize(revision):
    need(re.fullmatch('[0-9a-f]{40}',revision or ''),'review revision')
    approval=c.read(WORK/'approval.json')
    need(approval==dict(revision=revision,lock=c.file_sha(c.LOCK),admitted=True,
                        reviewer='linuxreview'),'independent admission')


def execute(lock,revision):
    start=time.monotonic()
    RUN.mkdir(exist_ok=False)
    status=dict(approved_sha=revision,inputs_sha256=c.file_sha(c.LOCK),started=stamp(),
                attempts=[],accepted=[],unknown_mass='1',identity_mismatches=None,
                status='UNKNOWN',reason=None)
    spent=0
    label='start'
    try:
        for label in c.LABELS:
            meta=metadata(lock,label)
            status['attempts'].append(label)
            journal(label,'before',offset=spent,input_sha256=meta['sha256'],weight=meta['weight'])
            c.dump(RUN/'status.json',status)
            (RUN/'active').write_text(label)
            result=launch(dict(meta,offset=spent,token=secrets.token_hex(24)),
                          '--worker',3600-(time.monotonic()-start))
            (RUN/(label+'.stderr')).write_bytes(result.stderr)
            if result.returncode:
                raise RuntimeError(result.stderr.decode(errors='replace').strip().split('\n')[-1])
            book=c.read(RUN/(label+'.json'))
            need(book['input_sha256']==meta['sha256'] and book['label']==label
                 and book['weight']==meta['weight'],'worker binding')
            spent+=book['optimization_calls']
            need(spent<=54,'budget')
            if label=='identity':
                ref=lock['controls'][c.BRANCH]
                status['identity_mismatches']=[k for k in c.FIELDS if c.receipt(book)[k]!=ref[k]]
                need(not status['identity_mismatches'],'identity '+','.join(status['identity_mismatches']))
            need(not book['execution_refusals'].get('unknown_price_or_event'),'unknown price/event')
            if label.startswith('full'):
                prefix=c.read(RUN/('prefix'+label[-1]+'.json'))
                c.compare_fields(prefix,c.cut(book,c.CUT))
            need(time.monotonic()-start<3600,'time limit')
            if label.startswith('full'):
                status['accepted'].append(label)
                status['unknown_mass']=str(1-sum(F(lock['cases'][k]['weight']) for k in status['accepted']))
            journal(label,'after',calls=spent,ledger_sha256=c.receipt(book),status='pass')
            print('PASS',label,spent,flush=True)
        need(spent==54 and status['unknown_mass']=='0','incomplete budget')
        status['status']='complete'
    except BaseException as exc:
        status['reason']=str(exc) or type(exc).__name__
        (RUN/'trace.txt').write_text(traceback.format_exc())
        journal(label,'after',status='stop',reason=status['reason'])
    finally:
        (RUN/'active').write_text('sealed')
        events=[json.loads(row) for row in (RUN/'steps.jsonl').read_bytes().splitlines()]
        status.update(finished=stamp(),seconds=round(time.monotonic()-start,6),
                      solves=sum(e['step']=='solve_before' for e in events),
                      returned=sum(e['step']=='solve_after' for e in events))
        c.dump(RUN/'status.json',status)
        print(c.enc(status).decode())
    return 0 if status['status']=='complete' else 2


def main():
    parser=argparse.ArgumentParser()
    option=parser.add_mutually_exclusive_group(required=True)
    option.add_argument('--preflight',action='store_true')
    option.add_argument('--execute',action='store_true')
    parser.add_argument('--approved-sha')
    args=parser.parse_args()
    lock=c.read(c.LOCK)
    admission(lock,args.preflight)
    if args.execute:
        authorize(args.approved_sha)
        return execute(lock,args.approved_sha)
    print('PASS data-only, no trading calls, no optimization')


if __name__=='__main__':
    sys.exit(main())
