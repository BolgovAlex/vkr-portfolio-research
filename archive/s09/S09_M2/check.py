"""Verify published facts or the saved M2 ledger. Never imports the trading adapter."""
import argparse
from decimal import Decimal as D
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from zipfile import ZipFile

HERE=Path(__file__).resolve().parent
LOCK='60d1fee6e02a8c4cc2ae22fca0f41eaf40337d1b52271b4d456b25a6cecea99c'
RESULT='a0acb7e2bdf710bf808b55d1281eb8b0cb6fa2490db2880d958ad0715969e551'
BOUNDARY='dfcfa2e9d093cb80eaf5942ff87ae0d9a94ce36123c115019c58f7a8d087fcac'
REV='dc136544d44b88897f11751bcc845ebc3eb58c0f'


def require(value,field):
    if not value:
        raise ValueError(field)


def checked(path,h):
    data=path.read_bytes()
    require(sha256(data).hexdigest()==h,str(path))
    return data


def load(name):
    return json.loads((HERE/name).read_bytes())


def invoke(base,work,name,*args):
    env={**os.environ,'M2_BASE':str(base.resolve()),'M2_WORK':str(work.resolve())}
    return subprocess.check_output([sys.executable,'-I','-S','-B',str(HERE/name),*map(str,args)],env=env)


def public(base):
    lock=json.loads(checked(HERE/'inputs.json',LOCK))
    result=json.loads(checked(HERE/'result.json',RESULT))
    drift=json.loads(checked(HERE/'boundary.json',BOUNDARY))
    approved=load('approval.json')
    require(approved['lock']==LOCK and approved['revision']==result['status']['approved_sha']==REV
            and approved['admitted'] and load('gate.json')['lock']==LOCK,'admission')
    for f,h in lock['code'].items():
        checked(HERE/f,h)
    nominal='research/mop_dynamic_policy/nominal_backtest/result.json'
    archive=json.loads(checked(base/nominal,lock['base'][nominal]))['branches']['markowitz_standard']
    a=drift['archived']
    last,=[r for r in archive['daily'] if r['date']==drift['through']]
    require(D(last['nav_usd'])==D(a['nav_USD']),'archive cut')
    proof=load('post.json')
    inspected=proof['actual']
    need=['signals','submitted','fills','daily']
    control=inspected['books']['identity']
    require(proof['verified']['result_sha256']==RESULT,'review binding')
    require(control['sha256']==result['identity']['ledger_sha256'],'observed hashes')
    require(inspected['identity_differences']==need==result['status']['identity_mismatches'],'failed fields')
    require(all(control['sha256'][k]!=lock['controls']['markowitz_standard'][k] for k in need),'mismatch')
    require(inspected['weighted_books']==0 and inspected['unknown_mass']=='1' and
            inspected['primary_H_minus_M_USD'] is None and control['residual']==0,'stop')
    require(D(control['terminal'])==D(drift['observed']['nav_USD']) and
            D(control['terminal'])-D(a['nav_USD'])==D(drift['terminal_delta']['nav_usd']),'terminal')
    require(-D(drift['fee_delta_first_day_USD'])==D(drift['first_money_delta']['nav_usd']),'fees')
    for row in drift['integer_boundaries']:
        require(D(row['archived']['distance_USD'])*D(row['observed']['distance_USD'])<0,'boundary')
        for side in ('archived','observed'):
            require(row[side]['order_shares']==-int(D(row[side]['distance_USD'])<0),'whole share')
    print(invoke(base,HERE,'report.py','public').decode().strip())
    print('PASS public evidence. Terminal difference in USD',drift['terminal_delta']['nav_usd'])
    return lock


def private(args,lock,tmp):
    # Use a clean staging area. Do not write to the user's data directory.
    checked(args.raw,lock['raw'])
    root=tmp/'inputs'
    count=0
    with ZipFile(args.raw) as raw:
        for path,h in lock['base'].items():
            f=root/path
            f.parent.mkdir(exist_ok=True,parents=True)
            if path.startswith('data/release_v1/dividends/raw/'):
                require(raw.namelist().count(path)==1,path)
                data=raw.read(path)
                require(sha256(data).hexdigest()==h,path)
                count+=1
            else:
                data=checked(args.base/path,h)
            f.write_bytes(data)
    require(count==11,'raw files')
    invoke(root,args.work,'report.py','check')
    invoke(root,args.work,'diagnose.py','check')
    out=tmp/'post.json'
    invoke(root,args.work,'review.py','--base',root,'--raw',args.raw,'--work',args.work,
           '--hq',args.hq,'--witness',args.witness,'--lock',HERE/'inputs.json',
           '--run',args.work/'run','--result',HERE/'result.json','--out',out)
    require(out.read_bytes()==(HERE/'post.json').read_bytes(),'independent output')
    invoke(root,args.work,'boundary_review.py','--base',root,'--work',args.work,'--source',HERE,'--out',out)
    require(json.loads(out.read_bytes())==load('boundary_review.json'),'independent boundaries')
    invoke(root,args.work,'challenges.py','--base',root,'--work',args.work,'--source',HERE,'--out',out)
    require(json.loads(out.read_bytes())==load('challenges.json'),'independent changes')
    print('PASS saved rows, independent review and whole-share thresholds. No trading calls.')


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--base',type=Path,default=HERE.parent)
    for k in ['work','raw','hq','witness']:
        parser.add_argument('--'+k,type=Path)
    args=parser.parse_args()
    lock=public(args.base)
    flags=[args.work,args.raw,args.hq,args.witness]
    if any(flags):
        require(all(flags),'provide --work --raw --hq --witness together')
        with tempfile.TemporaryDirectory() as temp:
            private(args,lock,Path(temp))


if __name__=='__main__':
    main()
