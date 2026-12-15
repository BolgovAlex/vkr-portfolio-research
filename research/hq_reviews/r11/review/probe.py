"""Inject after parsing. Disk SHA guards must remain enabled in release mode."""
import contextlib, copy, hashlib, importlib.util, io
from decimal import Decimal as D, localcontext
from pathlib import Path
import monthly
import sys

def load_hq(root):
    path=root/'research/hq_reviews/r10/three_effects.py'
    monthly.need(hashlib.sha256(path.read_bytes()).hexdigest()=='8ece24884bb0095c9b8109c03182ec7b3c2d6116629d2ec41dddaaf35ebb94a2','R10 SHA')
    spec=importlib.util.spec_from_file_location('r10',path)
    mod=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

def main(base, hq):
    old=load_hq(hq)
    original=monthly.load(base)
    ctrl=original[1]['arms']['equity_5pct']['market_paths']['0']['signals']['2020-01-31']
    old_nav=monthly.dec(monthly.recover(ctrl,monthly.Q(1,20)))
    shift=((old_nav+D('0.01'))/old_nav).ln()
    print('M04 0 2020-01-31', old_nav,'to', old_nav+D('0.01'),'shift',f'{shift:.14g}')
    with contextlib.redirect_stdout(io.StringIO()):
        old.verify(*original[1:])
        monthly.verify(*original)
    for targets in ('forecast','allocation','joint','history','equal'):
        m,r,f,a=copy.deepcopy(original)
        frows=f['experiments']['equity_5pct']['paired']['0']['months']
        arows=a['pairs']['0']['months']
        cases=[]
        if targets in ('forecast','joint','history'):
            cases.append((frows,'history' if targets=='history' else 'boosted_market',
                          'boosting_minus_history',-1 if targets=='history' else 1))
        if targets in ('allocation','joint','equal'):
            cases.append((arows,'equal' if targets=='equal' else 'kelly',
                          'kelly_minus_equal',-1 if targets=='equal' else 1))
        for rows,col,diff,direction in cases:
            for j,sign in enumerate([1,-1]):
                delta = shift
                if targets in ('history','equal'):
                    source = (a["equal"] if targets == "equal" else
                              f["experiments"]["equity_5pct"]["forecasts"]["history"])
                    state = source["market_paths"]["0"]["signals"]["2020-01-31"]
                    x = monthly.dec(monthly.recover(state, monthly.Q(1,20)))
                    delta = ((x+D("0.01"))/x).ln()
                rows[j][col]+=sign*delta
                rows[j][diff]+=sign*delta*direction
        with contextlib.redirect_stdout(io.StringIO()):
            old.verify(r,f,a)
        common=all(abs(x['boosted_market']-y['kelly'])<D('1e-12') for x,y in zip(frows,arows))
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                monthly.verify(m,r,f,a)
        except ValueError as ex:
            monthly.need('monthly NAV mismatch' in str(ex),'wrong reason')
            print(targets,'R10 content=PASS; common B=',common,'new=REJECT',str(ex))
        else:
            raise RuntimeError(targets)
    try:
        monthly.recover({'pretrade_budget_usd':'0','pretrade_equity_share':'1/20','pretrade_over_cap': False},monthly.Q(1,20))
    except ValueError: print('zero budget, no unique NAV')
    else: raise RuntimeError('zero budget incorrectly recovered')
if __name__=='__main__':
    with localcontext() as ctx:
        ctx.prec=70
        main(Path(sys.argv[1]),Path(sys.argv[2]))
