"""Independent read-only verification of the S09 frozen NAV intervals."""
import argparse
import gzip
import hashlib
import json
from collections import defaultdict
from decimal import Decimal as D, localcontext
from fractions import Fraction as Q
from itertools import product
from pathlib import Path


parser = argparse.ArgumentParser()
parser.add_argument('s09_path', type=Path)
root = parser.parse_args().s09_path
home = root / 'nav_mark_tolerance'

def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

def read(p):
    return json.loads(p.read_bytes())

def frac_dec(x):
    return D(x.numerator) / D(x.denominator)

labels = ['published', 'family_0', 'family_1']
weights = {1: Q(4, 9), 0: Q(5, 9), 2: Q(5, 9)}
protocol_hash = '2d1a9071f8e18dd410269b201cbeccd0a37e5f8db80e965b3b4ba3fd5b08757d'
assert digest(home / 'protocol.json') == protocol_hash
prot = read(home / 'protocol.json')
for p, h in prot['baseline_inputs_sha256'].items():
    assert digest(root / p) == h
baseline = read(root / 'joint_market_access_sensitivity/result.json')
result = read(home / 'result.json')
assert result['protocol_sha256'] == protocol_hash
hw = read(root / 'access_law_sensitivity/protocol.json')
books = hw['book_sha256_relative_to_s09_root']
base_by_digest = {}
marks = 0
for p, h in books.items():
    assert digest(root / p) == h
    with gzip.open(root / p) as f:
        book = json.load(f)
    ledger = book['ledger']
    assert (book['status'], ledger['last_mark'], ledger['stop']) == ('complete', '2020-12-30', None)
    assert ledger['reconciled_marks'] == ledger['common_marks'] == len(ledger['daily_common']) == 253
    for day in ledger['daily_common']:
        nav = sum(Q(day[key]) for key in ['settled_cash_usd', 'unsettled_sales_usd', 'dividend_receivables_usd', 'marked_positions_usd'])
        assert Q(day['nav_usd']) == nav
        marks += 1
    assert Q(book['terminal_loss_usd']) == 100000-nav
    assert nav == Q(ledger['nav_on_common_last_mark_usd']) == Q(ledger['accounting_full_own_trace']['terminal_nav_usd'])
    assert nav > 0
    assert h not in base_by_digest
    base_by_digest[h] = (book, nav)
assert len(base_by_digest) == 36

series = read(root / 'annual_forecast_pair/sensitivity_summary.json')['sensitivity']['series']
hp = read(root / 'hp_carry_sensitivity/checkpoints/summary.json')['post_hoc']
panels = {'series_R26': series, 'separated_price_only': hp['price_only'], 'separated_price_and_dividend': hp['price_and_dividend']}
navs = {}
used_hashes = set()
for panel, body in panels.items():
    data = defaultdict(dict)
    for side, arm in (('M', 'relative_ml_joint'), ('F', 'relative_fixed_blend')):
        for c in body['arms'][arm]['cases']:
            h = c['checkpoint_sha256']; used_hashes.add(h)
            b, nav = base_by_digest[h]
            assert (b['forecast'], b['regime'], Q(c['loss_usd'])) == (arm, c['regime'], 100000-nav)
            access = c['access']; r = int(b['regime'])
            if 'access' in b:
                assert b['access'] == access
            else:
                assert access == 'separated_1' and b['variant'] == panel[len('separated_'):]
            leaf = 0 if access=='published' else 1 + int(access[-1]); key=(r, leaf)
            assert key not in data[side]; data[side][key] = nav
    assert all(len(s) == 9 for s in data.values()); navs[panel] = data
assert used_hashes == set(books.values())


def regime_nav_pair(data, r, e, eta):
    # P = (1-e)S + eA, Q = (1-e)S + eB, S, A, B arbitrary probability vectors
    m = [data['M'][r, i] for i in range(3)]; f = [data['F'][r, i] for i in range(3)]
    same = max(range(3), key=lambda i:(1+eta)*m[i] - (1-eta)*f[i]);
    return ((1-e)*m[same]+e*max(m), (1-e)*f[same]+e*min(f))


def nav_upper(data, e, eta):
    by_r = {r:regime_nav_pair(data, r, e, eta) for r in range(3)}
    outside = max((0,2), key=lambda r:(1+eta)*by_r[r][0]-(1-eta)*by_r[r][1]);
    m,f = (sum(weights[r]*by_r[r][side] for r in (1,outside)) for side in [0,1]);
    return (1+eta)*m-(1-eta)*f, m, f


def signed_root(data, e):
    eta = Q(0); visited = []
    while True:
        delta, m, f = nav_upper(data,e,eta)
        if delta == 0: return eta, len(visited)
        assert eta not in visited and len(visited) < 20
        visited.append(eta); eta=(f-m)/(f+m)


def log_powers(data, e):
    a,b=e.numerator,e.denominator
    powers = {}
    for r in range(3):
        m=[data['M'][r,i] for i in range(3)]; f=[data['F'][r,i] for i in range(3)]
        powers[r]=max(x/y for x,y in zip(m,f))**(b-a)*(max(m)/min(f))**a
    return powers, powers[1]**4*max(powers[0],powers[2])**5


def validate_witness(witness, data, e, exponent):
    mass = defaultdict(Q); m = f = Q(0); ratios = Q(1)
    p = defaultdict(Q); q = defaultdict(Q); off = defaultdict(Q)
    for atom in witness:
        r = int(atom['regime']); i = labels.index(atom['ml_leaf']); j = labels.index(atom['fixed_leaf']); z=Q(atom['unconditional_mass_exact'])
        assert z>0; mass[r]+=z; p[r,i]+=z; q[r,j]+=z
        if i!=j: off[r]+=z
        x = data['M'][r,i]; y=data['F'][r,j]; m+=z*x; f+=z*y
        power=exponent*z; assert power.denominator==1
        ratios *= (x/y)**power.numerator
    assert sum(mass.values()) == 1 and mass[1]==Q(4,9)
    for r in mass:
        assert sum(abs(p[r,i]-q[r,i]) for i in range(3))/2 <= e*mass[r]
        assert off[r] <= e*mass[r]
    return m, f, ratios


def tails(losses, probs, tail):
    # Full-law ordinary left quantile, and ES via exact partial mass in descending loss order
    values=sorted([(l, p) for l,p in zip(losses,probs) if p], reverse=True)
    rem=tail; total=Q(0)
    for l,p in values:
        total+=min(rem,p)*l; rem-=min(rem,p)
        if not rem: break
    assert rem==0
    cum=0
    for l,p in reversed(values):
        cum+=p
        if cum>=1-tail: return l, total/tail
    raise AssertionError('missing quantile')


def verify_tail_grid(data, e, eta, floor, scope):
    probs={(Q(i,8),Q(j,8),Q(8-i-j,8)) for i in range(9) for j in range(9-i)}
    for tail in (Q(1,20),Q(1,100)):
        for k in (tail*9/4, tail*9/4+Q(1,10000000), tail*9/4-Q(1,10000000)):
            for i,j in product(range(3),repeat=2):
                if i!=j:
                    p=[Q(0)]*3; p[i]=k; p[j]=1-k; probs.add(tuple(p))
    values={}
    for s,k in [('M',1+eta),('F',1-eta)]:
        stress=[100000-k*data[s][1,i] for i in range(3)]
        outside=[100000-k*data[s][r,i] for r in [0,2] for i in range(3)]
        assert min(stress)>max(outside)
        loss=stress+outside
        for p in probs:
            full=tuple(v*Q(4,9) for v in p)+(Q(5,54),)*6
            values[s,p]=sum((tails(loss,full,t) for t in (Q(1,20),Q(1,100))),())
    # The outer split is arbitrary analytically; test using positive weights in both regimes
    count=0
    for p,q in product(probs,repeat=2):
        if sum(abs(x-y) for x,y in zip(p,q))<=2*e:
            assert all(x-y>=floor for x,y in zip(values['M',p],values['F',q])),scope
            count+=1
    return count


rows=[]
for panel, data in navs.items():
    for e in (Q(0),Q(1,2),Q(1)):
        scope = panel, e; probe=f'{e.numerator}/{e.denominator}'; row=result['panels'][panel][probe]
        expected = row['nav']; tol,steps=signed_root(data,e); gate=max(tol,Q(0))
        assert Q(expected['minimum_signed_root_exact'])==tol and expected['has_strict_baseline']==(tol>0)
        assert (tol if tol>0 else None)==(Q(row['eta_all_six_boundary_exact']) if row['eta_all_six_boundary_exact'] else None)
        base,*_=nav_upper(data,e,Q(0)); assert base==Q(expected['baseline_upper_usd_exact']); assert Q(row['secondary_gate_eta_exact'])==gate
        ref=baseline['panels'][panel]['nav']['epsilon_probes'][probe]
        for r in range(3):
            m,f=regime_nav_pair(data,r,e,0); assert m-f==Q(ref['regime_upper_usd'][str(r)])
        assert base==Q(4,9)*Q(ref['worst_regime_upper_usd'])+Q(5,9)*Q(ref['outside_upper_usd'])
        n=9*e.denominator; m,f,_=validate_witness(expected['minimum_root_witness']['law'],data,e,n)
        assert (f-m)/(f+m)==tol
        assert m==Q(expected['minimum_root_witness']['baseline_expected_ml_nav_usd_exact']) and f==Q(expected['minimum_root_witness']['baseline_expected_fixed_nav_usd_exact'])
        bm,bf,_=validate_witness(expected['baseline_maximizing_law'],data,e,n); assert bm-bf==base
        if tol>0:
            for x in [Q(0),tol/2,tol-Q(1,10**18)]: assert nav_upper(data,e,x)[0]<0
            assert nav_upper(data,e,tol)[0]==0
            assert nav_upper(data,e,tol+Q(1,10**18))[0]>0
        else:
            assert base>0
        powers,product0=log_powers(data,e); product1=product0*((1+gate)/(1-gate))**n
        logrow=row['expected_log']; _,_,witness_power=validate_witness(logrow['maximizing_law'],data,e,n)
        assert witness_power==product0==Q(logrow['baseline_max_product_exact']), (scope,"assert witness_power==product0==Q(logrow['baseline_max_product_exact'])")
        assert product1==Q(logrow['gate_max_product_exact']), (scope,"assert product1==Q(logrow['gate_max_product_exact'])")
        assert n==logrow['common_exponent'], (scope,"assert n==logrow['common_exponent']")
        assert (product1>1)-(product1<1)==logrow['gate_sign'], (scope,"assert (product1>1)-(product1<1)==logrow['gate_sign']")
        assert (product1<1) if tol>0 else (product1>1)
        with localcontext() as ctx:
            ctx.prec=105
            old=baseline['panels'][panel]['expected_log']['epsilon_probes'][probe]
            for r in range(3):
                assert abs(frac_dec(powers[r]).ln()/e.denominator-D(old['regime_upper_unscaled_log'][str(r)])) < D('1e-100')
            logmargin = str((frac_dec(product1).ln()/n).quantize(D('1e-10')))
        t=row['var_and_es']; bound=(1-gate)*min(data['F'][1,i] for i in range(3))-(1+gate)*max(data['M'][1,i] for i in range(3))
        assert bound==Q(t['risk_delta_lower_usd_exact']) and bound>0
        assert t['all_four_risk_deltas_strictly_positive'] and t['stress_contains_both_tails']
        cases=verify_tail_grid(data,e,gate,bound,scope)
        rows.append(dict(panel=panel, tv=str(e), signed_root=str(tol), nav_upper_origin=str(base), log_upper_at_gate=logmargin, four_tail_gap_lower=str(bound), conditional_pairs_with_direct_quantile_es=cases, root_solver_steps=steps))
for e in (Q(0),Q(1,2),Q(1)):
    by_panel={r['panel']:Q(r['signed_root']) for r in rows if Q(r['tv'])==e}; m=min(by_panel.values()); a=result['across_all_three_panels'][f'{e.numerator}/{e.denominator}']
    assert Q(a['minimum_signed_root_exact'])==m and set(a['limiting_panels'])=={k for k,v in by_panel.items() if v==m}
    assert (m if m>0 else None)==(Q(a['eta_all_six_boundary_exact']) if a['eta_all_six_boundary_exact'] else None)
report={'status':'pass','protocol_sha256':protocol_hash,'result_sha256':digest(home/'result.json'),'runner_sha256':digest(home/'run.py'),'readme_sha256':digest(home/'README.md'),'independent_checker_sha256':digest(Path(__file__)),'unique_books':len(books),'reconciled_daily_marks':marks,'laboratory_rows':rows}
print(json.dumps(report,indent=2))
