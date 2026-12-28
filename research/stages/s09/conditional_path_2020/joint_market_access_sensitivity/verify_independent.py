"""Independent book-level check. Usage: python3.12 -B this_file.py /path/to/repo"""
import gzip
import json
import sys
from fractions import Fraction as Q
from functools import cache
from hashlib import sha256
from pathlib import Path

root = Path(sys.argv[1]) / 'research/stages/s09/conditional_path_2020'
result = json.loads((root / 'joint_market_access_sensitivity/result.json').read_bytes())
frozen = json.loads((root / 'access_law_sensitivity/protocol.json').read_bytes())['book_sha256_relative_to_s09_root']
books = {}
for path, digest in frozen.items():
    raw = (root / path).read_bytes()
    assert sha256(raw).hexdigest() == digest
    book = json.loads(gzip.decompress(raw))
    ledger = book['ledger']
    marks = ledger['daily_common']
    assert len(marks) == ledger['reconciled_marks'] == ledger['common_marks'] == 253
    assert marks[-1]['date'] == ledger['last_mark'] == '2020-12-30' and ledger['stop'] is None
    nav = Q(marks[-1]['nav_usd'])
    assert nav == Q(ledger['nav_on_common_last_mark_usd']) == 100000 - Q(book['terminal_loss_usd'])
    key = str(book['regime']), book['forecast'], book.get('access', book.get('variant'))
    assert key not in books
    books[key] = nav
assert len(books) == 36

# Rigorous rational log enclosure from the convergent expansion 2*atanh((x-1)/(x+1))
@cache
def log_bounds(x):
    z = (x - 1) / (x + 1)
    n = 29
    partial = 2 * sum(z**(2*k+1) / (2*k+1) for k in range(n))
    radius = 2 * abs(z)**(2*n+1) / ((2*n+1) * (1-z*z))
    den = 10**65
    bounds = Q((den*(partial-radius))//1, den), Q(-((-den*(partial+radius))//1), den)
    assert bounds[1] - bounds[0] < Q(1,10**58)
    return bounds

def mix(x, y, t):
    return (1-t)*x + t*y

def panel_laws(panel, r, forecast):
    variants = ('series_0', 'series_1') if panel == 'series_R26' else ('separated_0', panel.removeprefix('separated_'))
    return {i: books[r, forecast, v] for i,v in zip(('published','family_0','family_1'), ('published',*variants))}

for panel, published in result['panels'].items():
    print('\n' + panel)
    A = {r:panel_laws(panel,r,'relative_ml_joint') for r in '012'}
    B = {r:panel_laws(panel,r,'relative_fixed_blend') for r in '012'}
    for policy in [A,B]:
        assert max(policy['1'].values()) < min(x for r in '02' for x in policy[r].values())
    gap = min(B['1'].values()) - max(A['1'].values())
    assert gap > 0 and gap == Q(result['tail_metrics'][panel]['strict_cross_policy_gap_usd'])
    print('strict VaR/ES gap lower bound in USD for w>5%', gap, float(gap))
    # Lower-type VaR and the worst alpha mass with fractional atoms, independently
    def tails(law, alpha):
        atoms = sorted(law)
        cdf = Q(0)
        for loss, mass in atoms:
            cdf += mass
            if cdf >= 1-alpha:
                var = loss
                break
        remaining, es = alpha, Q(0)
        for loss, mass in reversed(atoms):
            amount = min(remaining, mass)
            es += amount*loss
            remaining -= amount
        assert remaining == 0
        return var, es/alpha
    for alpha in (Q(1,20),Q(1,100)):
        for w in [alpha-Q(1,10**6),alpha,alpha+Q(1,10**6)]:
            laws = [[(100000-x['0']['family_0'],1-w),(100000-x['1']['published'],w)]
                    for x in (A,B)]
            ml, fixed = [tails(law,alpha) for law in laws]
            var, es = (a-b for a,b in zip(ml,fixed))
            if w<=alpha:
                assert var == -Q(38724771,200000)
            if w>=alpha:
                assert es == Q(381689299,200000)
            if w>alpha:
                assert var == es
            if w==alpha:
                print('boundary w=alpha',alpha,'VaR difference',float(var),'ES difference',float(es))
    # Common subdistribution of mass 1-eps; its optimizer is one diagonal.
    # Residual eps is independent for each policy, so optimize two separate marginals
    endpoints = {}
    counts = 0
    for metric in ('nav', 'expected_log'):
        log = metric == 'expected_log'
        raw = lambda a,b: a/b if log else a-b
        intervals = lambda v: log_bounds(v) if log else (v,v)
        regime = {}
        for r in '012':
            same = max(raw(A[r][i],B[r][i]) for i in A[r])
            independent = raw(max(A[r].values()), min(B[r].values()))
            regime[r] = intervals(same), intervals(independent)
        def values(e, side=0):
            return {r:mix(regime[r][0][side], regime[r][1][side], e) for r in '012'}
        def envelope(e, w, side):
            v=values(e,side)
            return mix(max(v['0'],v['2']),v['1'],w)
        endpoints[metric] = [values(Q(e),s) for e in (0,1) for s in (0,1)]
        for row in published[metric]['epsilon_probes'].values():
            e=Q(row['epsilon'])
            lower,upper=values(e,0),values(e,1)
            for r,witness in row['witness'].items():
                t=Q(witness['mismatch_mass'])
                (i,j),(k,m)=witness['diagonal_pair'],witness['off_diagonal_pair']
                assert i==j and k!=m and 0<=t<=e
                P={a: (1-t)*(a==i)+t*(a==k) for a in A[r]}
                R={a: (1-t)*(a==j)+t*(a==m) for a in B[r]}
                assert sum(P.values())==sum(R.values())==1
                assert sum(abs(P[a]-R[a]) for a in P)/2 == t
                x,y=intervals(raw(A[r][i],B[r][j])),intervals(raw(A[r][k],B[r][m]))
                got=[mix(x[s],y[s],t) for s in (0,1)]
                key='regime_upper_unscaled_log' if log else 'regime_upper_usd'
                reported=Q(row[key][r])
                assert lower[r] <= reported <= upper[r] and got[0]<=reported<=got[1]
                counts+=1
            r=row['outside_attaining_regime']
            assert r in ('0','2') and lower[r] >= upper['2' if r=='0' else '0']
            if log:
                lo,hi=map(Q,row['w_boundary_rational_sign_bracket'])
                assert hi-lo==Q(1,10**40) and envelope(e,lo,0)>0 and envelope(e,hi,1)<0
            else:
                w=Q(row['w_boundary_exact'])
                assert 0<w<1 and envelope(e,w,0)==0 and envelope(e,0,0)>0>envelope(e,1,1)
        w=Q(4,9)
        for r in '02':
            root_at=lambda side: -(5*values(Q(0),side)[r]+4*values(Q(0),side)['1']) / (5*(values(Q(1),side)[r]-values(Q(0),side)[r])+4*(values(Q(1),side)['1']-values(Q(0),side)['1']))
            a,b=root_at(0),root_at(1)
            if 0<a<1 or 0<b<1:
                assert r=='2'
                lo,hi=min(a,b),max(a,b)
                assert hi-lo < Q(1,10**55)
                print('break at w=4/9',metric, float((lo+hi)/2),'approx' if log else f'exact {lo}')
        if panel=='series_R26':
            assert envelope(1,w,1)<0
        # The unique crossing of two affine outside-regime functions, when present
        for side in [0]:
            start,end=values(0,side),values(1,side)
            if start['0']>start['2'] and end['2']>end['0']:
                c=(start['0']-start['2'])/(end['2']-end['0']+start['0']-start['2'])
                print('outside winner changes 0->2',metric, float(c))
        print('envelope at w=4/9, eps=0/1',metric,[float(envelope(e,w,0)) for e in [0,1]])
    n,endlog=endpoints['nav'],endpoints['expected_log']
    regions='01' if panel=='series_R26' else '012'
    if panel=='series_R26':
        for t in (0,2):
            assert n[t]['0']>n[t+1]['2'] and endlog[t]['0']>endlog[t+1]['2']
    margins=[n[t][r]-90000*endlog[t+1][r] for t in (0,2) for r in regions]
    assert min(margins)>7
    print('all-eps dominance N > 90000 L; endpoint minimum gap USD',float(min(margins)), 'witness checks',counts)
print('\n36 hashes and ledgers, all witnesses, exact NAV roots, 15 rational log sign brackets and continuous dominance: PASS')
