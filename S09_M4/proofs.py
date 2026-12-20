"""M4. One interval certificate per state and representation. No optimizer."""
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import data
from data import HERE, Q, need, sha


def encode(obj):
    return (json.dumps(obj,sort_keys=True,ensure_ascii=False,separators=(',',':'),allow_nan=False)+'\n').encode()


def inspect(archive,key):
    from source import matrix
    from certify import propose,certify
    model,day=key
    state,ranks,params,money,w,package=archive.get(*key)
    prepared=dict(state=state,matrices={},cases=[])
    try:
        proposal=propose(money,w)
    except ValueError as exc:
        proposal=None
        problem=str(exc)
    for mode in ('separate','once'):
        R,digest,_=matrix(state['ids'],ranks,params,mode)
        prepared['matrices'][mode]=[list(map(float,row)) for row in R]
        for style in ('exact','binary64'):
            c=money if style=='exact' else [Q(float(v)) for v in money]
            case=dict(model=model,day=day,ids=state['ids'],rounding=mode,current=style,sha256=digest,
                      stage='proposal',status='UNKNOWN')
            prepared['cases'].append(case)
            if proposal is None:
                case['first_unproved']=problem
                continue
            try:
                certify(case,R,c,w,proposal)
            except (ValueError,ArithmeticError) as exc:
                case['first_unproved']=str(exc)
            if key in data.FIRST:
                old,=[o for o in archive.prior['cases'] if
                      (o['model'],o['day'],o['rounding'],o['current'])==(model,day,mode,style)]
                mismatch=[k for k in old if k not in ('path','focus','status') and old[k]!=case.get(k)]
                case['m3_matches']=not mismatch and old['status']=='HOLD' and old['focus']==data.FOCUS[key]
                if not case['m3_matches']:
                    case.update(status='UNKNOWN',stage='M3',first_unproved='M3 mismatch: '+str(mismatch))
    return prepared,package


def filename(model,day):
    return 'certificates/'+model+'_'+day+'.json'


def proofs(archive,write):
    from collections import Counter
    counts=Counter()
    for seq,key in enumerate(archive.order,1):
        try:
            item,package=inspect(archive,key)
        except (ValueError,ArithmeticError,KeyError) as exc:
            item=dict(state=dict(model=key[0],day=key[1]),cases=[],matrices={},input_error=str(exc))
            package=None
        path=HERE/filename(*key)
        content=encode(item)
        if write:
            path.parent.mkdir(exist_ok=True)
            with path.open('xb') as f:
                f.write(content)
        need(path.read_bytes()==content,'certificate bytes '+path.name)
        cases=item['cases']
        counts.update(r['status'] for r in cases)
        issues=[r.get('first_unproved') for r in cases if r['status']!='PASS']
        print(seq,*key,len(cases)-len(issues),'of 4',item.get('input_error',issues),flush=True)
        yield item,package,sha(content)
    need(sum(counts.values())<=96,'budget')


if __name__=='__main__':
    need(sys.argv[1:] in ([],['--write']),'mode')
    data.verify()
    for _ in proofs(data.Archive(),bool(sys.argv[1:])):
        pass
