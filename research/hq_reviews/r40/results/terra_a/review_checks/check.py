"""Independent exact check using binary decomposition and a 0/1 cost grid"""
import csv
import hashlib
import json
import math
import struct
import subprocess
import sys
from collections import Counter, defaultdict
from fractions import Fraction as F
from pathlib import Path


BASE = '8e028011d551926e65d170890d4504dc8846674e'
SOURCE = 'research/hq_reviews/r38/results/sol_1/output/issues.csv'
DECISION = 'research/hq_reviews/r39/inputs/decision.csv'
OLD = 'research/hq_reviews/r40/inputs/depth.csv'
R39 = 'research/hq_reviews/r39/results/terra_a'
ROLE = Path('research/hq_reviews/r40/results/terra_a')
OUT = ROLE / 'output'


def table(path, selected=None):
    with open(path, newline='', encoding='utf-8-sig') as file:
        return [r for r in csv.DictReader(file) if selected is None or r['case'] == selected]


def cents(x):
    a = F(x)*100
    assert a.denominator == 1
    return a.numerator


def keyed(rows, columns):
    result = {}
    for r in rows:
        k = tuple(r[c] for c in columns)
        assert k not in result, k
        result[k] = r
    return result


def verify_pins():
    for qual, expected in (
        ('input_hashes.csv', {SOURCE, DECISION, OLD, R39+'/source.py', R39+'/depth.py'}),
        ('code_hashes.csv', {str(ROLE/name) for name in ('source.py','solver.py','run.py','test_source.py','test_solver.py','test_run.py')}),
    ):
        observed = keyed(table(OUT / qual), ('path',))
        assert {k[0] for k in observed} == expected
        for (path,), row in observed.items():
            target = Path(path)
            assert target.resolve() == Path.cwd() / target
            h = hashlib.sha256(target.read_bytes()).hexdigest()
            assert h == row['sha256']
            if qual == 'input_hashes.csv':
                assert hashlib.sha256(subprocess.check_output(['git', 'show', BASE+':'+path])).hexdigest() == h


def get_terms():
    fields = ('model', 'signal', 'security_id')
    before = keyed(table(SOURCE, 'BEFORE'), fields)
    changes = keyed(table(DECISION), fields)
    assert len(before) == 59 and before.keys() == changes.keys()
    assert Counter(m for m,_,_ in before) == {'H':20, 'B':19, 'M':20}
    groups = defaultdict(dict)
    for (m,signal,sid), saved in changes.items():
        r = before[m,signal,sid]
        active, held, S = r['active'], int(r['shares']), F(r['mark_usd'])
        signed = int(saved['cash_limited_signed'])
        assert active in ('True','False') and held>=0 and S>0
        assert (r['scope'],r['submission'],r['authorization'],signal) == ('CONDITIONAL','STOP','NOT_GRANTED','2020-02-28')
        assert held+signed >= 0 and (active=='True' or held+signed==0)
        if not signed:
            continue
        side = 'BUY' if signed>0 else 'SELL'
        limit = math.floor(105*S) if side=='BUY' else math.ceil(95*S)
        mark = cents(S)
        factor = F(10003,10000) if side=='BUY' else -F(9997,10000)
        weight = (limit-mark)*factor*10000
        assert weight.denominator==1 and weight>=0
        val = (abs(signed), mark, limit, int(weight), side)
        groups[m,side][sid] = groups[m,'ALL'][sid] = val
    assert {m:len(groups[m,'ALL']) for m in 'HBM'} == {'H':13, 'B':14, 'M':14}
    return groups


def turnover(terms):
    return sum(q*s for q,s,_,_,_ in terms)


def plan(terms):
    T = turnover(terms)
    rates = [F(w,s) for _,s,_,w,_ in terms]
    depth = lambda rate: max(0, math.ceil(T-F(10*T,rate))) if rate else 0
    return T, depth(min(rates)), depth(max(rates))


def audit_new(model, terms, row, proof, binary):
    positions = list(terms.values())
    T = turnover(positions)
    cap = 10*T
    step = math.gcd(*(s for _,s,_,_,_ in positions))
    pass_upper = min(T, sum(q*s for q,s,_,w,_ in positions if not w) + math.floor(F(cap, min(F(w,s) for _,s,_,w,_ in positions if w))))
    greedy_loss = greedy_u = 0
    for q,s,_,w,_ in sorted(positions, key=lambda a: F(a[3],a[1]), reverse=True):
        if w:
            use = min(q,1+(cap-greedy_loss)//w)
            greedy_u += use*s
            greedy_loss += use*w
            if greedy_loss>cap: break
    assert greedy_loss>cap
    upper = min(T,max(pass_upper,greedy_u))
    assert (proof['capped_loss_units'],proof['unreachable_min'],proof['unreachable_max']) == (cap+1,cap+2,-1)
    assert (proof['pass_upper_u_cents'],proof['failure_bound_u_cents'],proof['failure_bound_loss_units'],proof['upper_u_cents'],proof['gcd_cents'],proof['grid_size']) == (pass_upper,greedy_u,greedy_loss,upper,step,upper//step+1)
    records = [f'{upper//step} {cap} {len(positions)}'] + [f'{s//step} {w} {q}' for q,s,_,w,_ in positions]
    calc = subprocess.run([binary],input='\n'.join(records)+'\n',text=True,capture_output=True,check=True)
    limits = tuple(map(int,calc.stderr.split()))
    assert limits[0] <= 25_000_000 and 16*(upper//step+1) <= 64_000_000
    hmin,hmax = hashlib.sha256(),hashlib.sha256()
    passes,fails = [],[]
    reachable,ambiguous = 0, None
    max_pass = min_fail = pred = prior = None
    for u,line in enumerate(calc.stdout.splitlines()):
        low,high = map(int,line.split())
        hmin.update(struct.pack('>q',low))
        hmax.update(struct.pack('>q',high))
        if high>=0:
            reachable+=1
            if low<=cap:
                passes.append(u)
                max_pass=u
            if high>cap:
                fails.append(u)
                if min_fail is None:
                    min_fail,pred=u,prior
                if low<=cap and ambiguous is None:
                    ambiguous=u
            prior=u
    assert (hmin.hexdigest(),hmax.hexdigest()) == (proof['min_loss_sha256'],proof['max_loss_sha256'])
    assert (reachable,len(passes),len(fails),max_pass*step,min_fail*step,pred*step,ambiguous*step) == tuple(proof[k] for k in ('reachable_u_count','passing_u_count','failing_u_count','max_pass_u_cents','min_fail_u_cents','prior_reachable_u_cents','ambiguity_u_cents'))
    assert (T-max_pass*step,T-min_fail*step,T-pred*step)==tuple(cents(row[k]) for k in ('minimum_usd','max_failure_usd','guarantee_usd'))
    assert proof['steps'] <= proof['estimated_steps'] <= 25_000_000
    assert proof['estimated_memory_bytes'] <= proof['memory_budget_bytes'] == 64_000_000
    assert not any(proof[k] for k in ('pass_after_max_count','fail_before_min_count','reachable_between_failure_and_prior_count'))
    print(model, 'exact with two hashes', 'independent counted steps', limits[0], 'array memory bytes', 16*(upper//step+1))


def witness(groups, proofs, out):
    grouped = defaultdict(list)
    T = {m: turnover(groups[m,'ALL'].values()) for m in 'HBM'}
    for r in table(OUT/'witnesses.csv'):
        m, sid = r['model'], r['security_id']
        assert r['side']=='ALL' and r['signal']=='2020-02-28'
        q,s,l,w,side = groups[m,'ALL'][sid]
        k, x = int(r['first_level_shares']), int(r['second_level_shares'])
        assert side==r['trade_side'] and q==int(r['quantity'])
        assert s==cents(r['mark_usd']) and l==cents(r['limit_usd'])
        assert min(k,x)>=0 and k+x==q
        assert cents(r['first_notional_usd'])==s*k and F(r['loss_usd_exact'])==F(x*w,10**6)
        assert (r['actual_depth'],r['execution'],r['authorization'])==('UNKNOWN','UNKNOWN','NOT_GRANTED')
        grouped[m,r['witness']].append((sid,s*k,x*w,r))
    counts = 0
    for m in 'HBM':
        thresholds = out[m,'ALL']
        kinds = {'minimum':(True,cents(thresholds['minimum_usd'])), 'max_failure':(False,cents(thresholds['max_failure_usd'])), 'guarantee':(True,cents(thresholds['guarantee_usd'])),
                 'ambiguity_pass':(True,T[m]-proofs[m]['ambiguity_u_cents']), 'ambiguity_fail':(False,T[m]-proofs[m]['ambiguity_u_cents'])}
        for name,(expected_pass,expected_d) in kinds.items():
            items=grouped[m,name]
            assert len(items)==len(groups[m,'ALL']) and {sid for sid,_,_,_ in items}==groups[m,'ALL'].keys()
            loss=sum(x[2] for x in items)
            d=sum(x[1] for x in items)
            passed=loss<=10*T[m]
            assert (passed,d)==(expected_pass,expected_d)
            for _,_,_,r in items:
                assert cents(r['group_notional_usd'])==d and F(r['group_loss_usd_exact'])==F(loss,10**6)
                assert F(r['group_limit_usd_exact'])==F(T[m],10**5) and r['passes']==str(passed).upper()
            counts+=len(items)
    assert counts==205 and len(grouped)==15
    print('15 witnesses / 205 rows exact')


def main(binary):
    verify_pins()
    groups=get_terms()
    old=keyed(table(OLD),('model','side'))
    out=keyed(table(OUT/'thresholds.csv'),('model','side'))
    assert old.keys()==groups.keys()==out.keys()
    proofs=json.loads((OUT/'proofs.json').read_text())
    assert proofs.keys()==set('HBM')
    for (m,side), row in out.items():
        terms=groups[m,side]
        T,necessary,sufficient=plan(terms.values())
        assert tuple(cents(row[k]) for k in ('turnover_usd','necessary_bound_usd','sufficient_bound_usd'))==(T,necessary,sufficient)
        assert all(cents(old[m,side][k])==cents(row[k]) for k in ('turnover_usd','necessary_bound_usd','sufficient_bound_usd'))
        a,b,c=(cents(row[k]) for k in ('minimum_usd','max_failure_usd','guarantee_usd'))
        assert necessary<=a<=c<=T and b<sufficient and b<c
        assert (row['actual_depth'],row['execution'],row['authorization'],row['status'],row['signal'])==('UNKNOWN','UNKNOWN','NOT_GRANTED','OK','2020-02-28')
        assert row['prior_r39_status']==old[m,side]['status']
        if side=='ALL':
            assert old[m,side]['status']=='UNKNOWN' and row['origin']=='R40_BOUNDED_DP'
            audit_new(m,terms,row,proofs[m],binary)
        else:
            assert old[m,side]['status']=='OK' and row['origin']=='TRANSFER_R39'
            assert all(cents(old[m,side][k])==cents(row[k]) for k in ('minimum_usd','max_failure_usd','guarantee_usd'))
    assert cents(out['M','SELL']['guarantee_usd'])>cents(out['M','SELL']['sufficient_bound_usd'])
    witness(groups,proofs,out)
    status=json.loads((OUT/'status.json').read_text())
    assert (status['FE'],status['authorization'],status['unknown_threshold_groups'],status['transferred_r39_groups']) == ('STOP','72_NOT_GRANTED',0,6)
    assert {status[k] for k in ('actual_depth','actual_execution','actual_first_price','slippage','cash_credit','spendable_cash')} == {'UNKNOWN'}
    assert {status[k] for k in ('submission','trading','transition_2020_03_02')} == {'STOP'}
    assert {status[k] for k in ('new_optimization','new_trades','march_account','annual_path')} == {'NOT_RUN'}
    print('9 rows, 5 input pins, 6 code pins, 59 BEFORE keys / 41 changes, STOP/UNKNOWN verified')


if __name__=='__main__':
    main(sys.argv[1])
