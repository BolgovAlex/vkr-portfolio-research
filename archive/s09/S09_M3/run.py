"""Build the R16 evidence or check the exact files in a clean checkout."""
import argparse
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from source import CASES, HERE, Q, matrix, need, sha, source, verify
from certificate import certificate
from controls import synthetic, dated_tests


def encode(obj):
    return (json.dumps(obj,ensure_ascii=False,indent=2,sort_keys=True)+'\n').encode()


def calculate():
    pins=verify()
    cases,states,files=[],[],{}
    journal=[dict(stage='input pins',count=len(pins['files']),ok=True)]
    for spec in CASES:
        record,ranks,params,(money,weights)=source(spec)
        model=record['model']
        states.append(record)
        journal.append(dict(stage='saved state',model=model,day=record['day'],ok=True))
        for mode in ('separate','once'):
            R,digest,csvdata=matrix(record['ids'],ranks,params,mode)
            name='matrices/'+model+'_'+mode+'.csv'
            files[name]=csvdata
            journal.append(dict(stage='matrix',path=name,sha256=sha(csvdata),packed=digest))
            for current in ('exact','binary64'):
                c=money if current=='exact' else [Q(float(v)) for v in money]
                case=dict(model=model,day=record['day'],focus=record['focus'],ids=record['ids'],
                          rounding=mode,current=current,sha256=digest,path=name,status='UNKNOWN')
                try:
                    certificate(case,R,c,weights)
                except (ValueError,ArithmeticError) as err:
                    case['first_unproved']=str(err)
                cases.append(case)
                journal.append(dict(stage='certificate',model=model,rounding=mode,current=current,
                                    status=case['status'],reason=case.get('first_unproved')))
    need(len(cases)==8,'budget')
    files['results.json']=encode(dict(states=states,cases=cases))
    files['controls.json']=encode(dict(synthetic=synthetic(),causality=dated_tests()))
    journal.append(dict(stage='stop',states=2,cases=8,trading_calls=0,optimizer_calls=0,
                        holds=sum(r['status']=='HOLD' for r in cases)))
    files['journal.jsonl']=b''.join(encode(entry).replace(b'\n',b'')+b'\n' for entry in journal)
    files['outputs.json']=encode({k:sha(b) for k,b in files.items()})
    return files,journal[-1]


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--write',action='store_true',help='create missing output files exclusively')
    args=parser.parse_args()
    outputs,summary=calculate()
    for path,b in outputs.items():
        dest=HERE/path
        if args.write:
            dest.parent.mkdir(exist_ok=True)
            with dest.open('xb') as f:
                f.write(b)
        need(dest.read_bytes()==b,path)
    print('PASS',summary,'SHA256',sha(outputs['results.json']))


if __name__=='__main__':
    main()
