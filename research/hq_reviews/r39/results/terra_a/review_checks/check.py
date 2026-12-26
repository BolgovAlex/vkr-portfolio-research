"""Независимый перебор допустимого недостающего объема и контроль векторов R39"""

import csv
import hashlib
import itertools
import json
import subprocess
from collections import Counter, defaultdict
from fractions import Fraction as F
from pathlib import Path

BASE = '33f06841a1f58e664e2125ec1ac8683687558125'
ROLE = Path('research/hq_reviews/r39/results/terra_a')
POSITIONS = Path('research/hq_reviews/r38/results/sol_1/output/issues.csv')
TRIAL = Path('research/hq_reviews/r39/inputs/trial.csv')
PAST_CODE = Path('research/hq_reviews/r38/results/terra_a/pairwise.py')
TRIAL_PREP = Path('research/hq_reviews/r39/trial.py')

def rows(path, *, before_only=False):
    with path.open(newline='', encoding='utf-8') as f:
        return [r for r in csv.DictReader(f) if not before_only or r['case']=='BEFORE']

def sha(b):
    return hashlib.sha256(b).hexdigest()

def cents(s):
    v = F(s)*100
    assert v.denominator == 1
    return v.numerator

def key(r):
    return tuple(r[k] for k in ('model','signal','security_id'))

def orders():
    before, packages = {}, {}
    for r in rows(POSITIONS,before_only=True):
        assert key(r) not in before
        before[key(r)] = r
    for r in rows(TRIAL):
        assert key(r) not in packages
        packages[key(r)] = int(r['cash_limited_signed'])
    assert len(before) == len(packages) == 59 and before.keys() == packages.keys()
    out, blanks = {}, set()
    for k, r in before.items():
        assert k[0] in 'HBM' and k[1]=='2020-02-28'
        q0 = int(r['shares'])
        active = r['active']=='True'
        qty = packages[k]
        assert qty == (-q0 if not active else 1 if q0==0 else 0)
        if qty == 0:
            blanks.add(k)
        else:
            mark = cents(r['mark_usd'])
            side = 'BUY' if qty>0 else 'SELL'
            # Проверка лимитов через округление точных дробей
            lim = F(105 if qty>0 else 95)*F(r['mark_usd'])
            lim = lim.__floor__() if qty>0 else lim.__ceil__()
            fee = F('0.0003')
            # Знаковая стоимость после уплаты комиссии
            unit = ((lim-mark)*(1+fee) if qty>0 else (mark-lim)*(1-fee))*10000
            assert unit.denominator == 1
            out[k] = (side, abs(qty), mark, lim, int(unit))
    assert Counter({side:sum(o[0]==side for o in out.values()) for side in ('BUY','SELL')})=={'BUY':29,'SELL':11}
    assert len(blanks)==19
    return out, before, packages, blanks

def exact_by_missing_depth(items):
    # Перебираем только малые недостающие объемы U=T-D на полной сетке всех количеств
    # Для прохода U не выше cap/min(unit/mark), с учетом строк без потерь
    items = sorted(items, key=lambda a:a[2], reverse=True)
    turnover = sum(q*s for _,q,s,_,_ in items)
    threshold = 10*turnover
    passing_upper = sum(q*s for _,q,s,_,w in items if w==0)
    if any(w>0 for _,_,_,_,w in items):
        passing_upper += F(threshold, min(F(w,s) for _,_,s,_,w in items if w>0)).__floor__()
    maximum_loss = sum(q*w for _,q,_,_,w in items)
    if maximum_loss<=threshold:
        return turnover, 0, None, 0, set(), 0
    # Любой свидетель нарушения дает верхнюю границу для минимального U с провалом
    loss = u_fail_bound = 0
    for _,q,s,_,w in sorted(items,key=lambda a:F(a[4],a[2]),reverse=True):
        if w==0:
            continue
        take = min(q,(threshold-loss)//w+1)
        loss += take*w
        u_fail_bound += take*s
        if loss > threshold:
            break
    assert loss>threshold
    search_bound = max(u_fail_bound, min(turnover,passing_upper))
    seen = defaultdict(int)
    states = 0
    def visit(i,u,loss):
        nonlocal states
        if i==len(items):
            states+=1
            seen[u] |= 1 if loss<=threshold else 2
            return
        _, q, s, _, w = items[i]
        for x in range(min(q,(search_bound-u)//s)+1):
            visit(i+1,u+x*s,loss+x*w)
    visit(0,0,0)
    u_min_fail = min(u for u, flags in seen.items() if flags&2)
    u_max_pass = max(u for u, flags in seen.items() if flags&1)
    u_guarantee = max(u for u in seen if u<u_min_fail)
    ambiguous = {turnover-u for u, flags in seen.items() if flags==3}
    return turnover,turnover-u_max_pass,turnover-u_min_fail,turnover-u_guarantee,ambiguous,states

def verify_summary(orders):
    expected = {}
    counts = 0
    for model, side in itertools.product('HBM',('BUY','SELL','ALL')):
        group = [o for k,o in orders.items() if k[0]==model and (side=='ALL' or o[0]==side)]
        *data, count = exact_by_missing_depth(group)
        expected[(model,side)] = data
        counts += count
        print('BOUNDED ENUMERATION', model,side,*data[:4],'ambiguous D count',len(data[-1]),'states',count)
    seen=set()
    for r in rows(ROLE/'output/summary.csv'):
        k = r['model'],r['side']
        assert k not in seen
        seen.add(k)
        data = expected[k]
        assert tuple(cents(r[c]) for c in ('turnover_usd','minimum_usd','max_failure_usd','guarantee_usd'))==tuple(data[:4])
        assert r['ambiguity_status']==('FOUND' if data[-1] else 'NONE')
        assert r['signal']=='2020-02-28' and r['authorization']=='NOT_GRANTED' and r['package']=='INPUT_ROWS'
        assert {r[c] for c in ('actual_depth','actual_first_price','execution','slippage')}=={'UNKNOWN'}
    assert seen==expected.keys()
    print('PASS 9 groups, bounded vectors enumerated:',counts)
    return expected

def verify_rows(before, packages, blanks, orders):
    seen=set()
    for r in rows(ROLE/'output/rows.csv'):
        k=key(r)
        assert k not in seen
        seen.add(k)
        q0=int(before[k]['shares'])
        move=packages[k]
        assert (r['active'],int(r['held_shares']),int(r['cash_limited_signed']),int(r['after_shares']),cents(r['mark_usd']))==(before[k]['active'].upper(),q0,move,q0+move,cents(before[k]['mark_usd']))
        assert r['package']=='INPUT_ROWS' and r['authorization']=='NOT_GRANTED'
        if k in blanks:
            assert r['side']=='ZERO' and r['limit_usd']=='NOT_APPLICABLE'
        else:
            assert (r['side'],cents(r['limit_usd']))==(orders[k][0],orders[k][3])
    assert seen==before.keys()
    print('PASS 59 validated rows, including 19 zeros')

def verify_witnesses(orders, expected):
    by=defaultdict(list)
    for r in rows(ROLE/'output/witnesses.csv'):
        by[(r['model'],r['side'],r['witness'])].append(r)
    allowed=set()
    for (model,side),(turnover,minimum,maxfail,guarantee,ambiguous) in expected.items():
        for tag in ('minimum','max_failure','guarantee','ambiguity_pass','ambiguity_fail'):
            has = (tag!='max_failure' or maxfail is not None) and (not tag.startswith('ambiguity_') or ambiguous)
            if not has:
                continue
            k=(model,side,tag)
            allowed.add(k)
            vec = by[k]
            pos = {k:o for k,o in orders.items() if k[0]==model and (side=='ALL' or o[0]==side)}
            assert len(vec)==len(pos) and {key(r) for r in vec}==pos.keys()
            d=total_loss=0
            for r in vec:
                direction,q,s,l,w=pos[key(r)]
                assert r['trade_side']==direction and int(r['quantity'])==q
                assert cents(r['mark_usd'])==s and cents(r['limit_usd'])==l
                n,m=(int(r[c]) for c in ('first_level_shares','second_level_shares'))
                assert n>=0 and m>=0 and n+m==q and cents(r['first_notional_usd'])==n*s
                assert F(r['loss_usd_exact'])==F(m*w,1_000_000)
                d+=n*s
                total_loss+=m*w
            pass_flag=total_loss<=10*turnover
            assert pass_flag==(tag not in ('max_failure','ambiguity_fail'))
            if tag.startswith('ambiguity'):
                assert d in ambiguous
            else:
                assert d=={'minimum':minimum,'max_failure':maxfail,'guarantee':guarantee}[tag]
            for r in vec:
                assert cents(r['group_notional_usd'])==d and F(r['group_loss_usd_exact'])==F(total_loss,1_000_000)
                assert F(r['group_limit_usd_exact'])==F(turnover,100_000)
                assert r['passes']==str(pass_flag).upper()
                assert r['actual_depth']==r['execution']=='UNKNOWN' and r['authorization']=='NOT_GRANTED'
        if ambiguous:
            assert by[(model,side,'ambiguity_pass')][0]['group_notional_usd']==by[(model,side,'ambiguity_fail')][0]['group_notional_usd']
    assert set(by)==allowed and sum(map(len,by.values()))==292 and len(by)==31
    print('PASS 31 vectors and 292 full security contributions')

def verify_hashes():
    for path in ('output','attempts/initial'):
        tab=ROLE/path
        inp={Path(r['path']):r['sha256'] for r in rows(tab/'input_hashes.csv')}
        assert inp.keys()=={POSITIONS,TRIAL,PAST_CODE}
        for p,want in inp.items():
            assert p.resolve()==Path.cwd().resolve()/p
            assert want==sha(p.read_bytes())==sha(subprocess.check_output(['git','show',f'{BASE}:{p}']))
        cd=ROLE if path=='output' else tab/'code'
        src=rows(tab/'code_hashes.csv')
        assert {Path(r['path']).name for r in src}=={'source.py','depth.py','run.py','test_source.py','test_depth.py','test_run.py'}
        for r in src:
            assert sha((cd/Path(r['path']).name).read_bytes())==r['sha256']
    assert TRIAL_PREP.resolve()==Path.cwd().resolve()/TRIAL_PREP
    assert sha(TRIAL_PREP.read_bytes())=='1b1dae61351e588b05fc034beb105b5489772eef2200a659b780394a13963a75'
    assert subprocess.check_output(['git','show',f'{BASE}:{TRIAL_PREP}'])==TRIAL_PREP.read_bytes()
    print('PASS both manifests and locked trial preparer')
    old=rows(ROLE/'attempts/initial/summary.csv')
    new=rows(ROLE/'output/summary.csv')
    assert sum(r['ambiguity_status']=='UNKNOWN' for r in old)==5
    assert sum(r['ambiguity_status']=='UNKNOWN' for r in new)==0
    for before, after in zip(old,new,strict=True):
        assert all(before[k]==after[k] for k in ('model','side','turnover_usd','minimum_usd','max_failure_usd','guarantee_usd'))
    summary=json.loads((ROLE/'output/status.json').read_text())
    assert summary['FE']=='STOP' and summary['authorization']=='72_NOT_GRANTED'
    assert summary['package']=='CONTROL_TEST' and summary['package_is_optimization_result'] is False
    assert set(summary[k] for k in ('actual_depth','actual_first_price','actual_execution','slippage','cash_credit','spendable_cash'))=={'UNKNOWN'}
    assert set(summary[k] for k in ('new_optimization','new_trades','march_account','annual_path'))=={'NOT_RUN'}
    assert summary['ambiguity_unknown_groups']==0
    print('PASS initial UNKNOWN preserved, monetary bounds unchanged, final restrictions')

if __name__=='__main__':
    verify_hashes()
    order, before, pkg, blank=orders()
    verify_rows(before,pkg,blank,order)
    expected=verify_summary(order)
    verify_witnesses(order,expected)
