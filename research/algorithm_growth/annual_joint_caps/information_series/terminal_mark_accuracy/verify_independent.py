"""Независимая сверка конечных оценок и допуска М05 из номинальных книг"""
from collections import Counter
from fractions import Fraction as F
from functools import lru_cache
import gzip
from hashlib import sha256
from itertools import combinations, pairwise, product
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
BOOKS = HERE.parent.parent
CALENDARS = ('2017-03-31','2018-04-30','2020-12-31')
CAPS = (0,20,40,60,80)
MASSES = (F(1,9),F(4,9),F(4,9))
ALPHA = F(1,100)
LIMIT = F(10000)
RADIUS = F(1,100)
GRID = tuple(F(bps,10000) for bps in (0,1,10,50,100))
SIGNS = {'baseline':0, 'adverse_lower_terminal_mark':1, 'favorable_higher_terminal_mark':-1}
FAMILIES = {'series':('base','pair_12','pair_34'), 'separated':('base','pair_13','pair_24')}
CONTROLS = (('series',F(1,20),F(0)), ('series',F(1,20),F(9,200)),
            ('series',F(97,100),F(9,200)), ('separated',F(1,50),F(0)))


@lru_cache(maxsize=None)
def rates(q, delta):
    # При заданном r0 переменную r2 определяет масса q; остается отрезок допустимых r1
    # Концы отрезка линейны по r0 до пересечения любых двух границ
    low = ((F(0),F(0)),(-delta,F(1)),((9*q-4)/4,F(-1,4)))
    high = ((F(1),F(0)),(delta,F(1)),(9*q/4,F(-1,4)))
    cut = {F(0),F(1)}
    for (a,b),(c,d) in combinations(low+high,2):
        if b != d:
            x = (c-a)/(b-d)
            if 0 <= x <= 1:
                cut.add(x)
    candidates = set()
    for x in cut:
        bottom = max(a+b*x for a,b in low)
        top = min(a+b*x for a,b in high)
        if bottom <= top:
            for y in (bottom,top):
                z = (9*q-x-4*y)/4
                assert 0 <= z <= 1 and abs(x-y) <= delta
                candidates.add((x,y,z))
    assert candidates
    return tuple(candidates)


@lru_cache(maxsize=None)
def worst(flags, q, delta):
    # Всего девять конечных исходов: исходное исполнение и две равновероятные маски в каждом режиме
    return max(sum(m*((1-r)*b + r*F(u+v,2)) for m,r,(b,u,v) in zip(MASSES,law,flags,strict=True))
               for law in rates(q,delta))


def extract(dates,method,family,h):
    accounts = {}
    crossings = {}
    for date, cap in product(CALENDARS,CAPS):
        modes = sorted(dates[date],key=lambda row:row['mode'])
        assert [x['mode'] for x in modes] == [0,1,2]
        records = []
        for mode, data in enumerate(modes):
            assert F(data['market']['weight']) == MASSES[mode]
            branches = []
            for name in FAMILIES[family]:
                leaf = data['results'][f'conservative/{method}/{cap}'][name]
                assert leaf['complete'] and leaf['marks'] == 253
                nav = F(leaf['nav_usd'])
                equity = F(leaf['retained_equity_usd'])
                assert 100000-nav == F(leaf['loss_usd']) and equity >= 0
                # После уценки остается (1-h)E; денежные средства и остальные права сохраняются
                other = nav-equity
                residual = (1-h)*equity
                branches.append((other,residual))
                if residual:
                    signed_error = (other+residual-90000)/residual
                    if -RADIUS <= signed_error <= RADIUS:
                        assert other + (1-signed_error)*residual == 90000
                        crossings.setdefault(signed_error,[]).append((date,cap,mode,name))
            records.append(branches)
        accounts[date,cap] = records
    return accounts,crossings


def calendar_risk(accounts,q,d,signed_error):
    risks = {}
    for key, records in accounts.items():
        flags = tuple(tuple(other+(1-signed_error)*residual < 90000 for other,residual in branches)
                      for branches in records)
        risks[key] = worst(flags,q,d)
    return risks


def decision(risks):
    maximum = {cap:max(risks[date,cap] for date in CALENDARS) for cap in CAPS}
    return maximum,[cap for cap in CAPS if maximum[cap] <= ALPHA]


def main():
    raw = (HERE/'result.json').read_bytes()
    doc = json.loads(raw)
    proto = json.loads((HERE/'protocol.json').read_bytes())
    for name,digest in proto['sha256_relative_to_annual_joint_caps'].items():
        assert sha256((BOOKS/name).read_bytes()).hexdigest() == digest
    for name,digest in doc['frozen_file_sha256'].items():
        assert sha256((HERE/name).read_bytes()).hexdigest() == digest
    dates = json.loads(gzip.decompress((BOOKS/'transfer/paths.json.gz').read_bytes()))
    dates['2020-12-31'] = json.loads(gzip.decompress((BOOKS/'paths.json.gz').read_bytes()))
    assert set(dates) == set(CALENDARS)
    surfaces = json.loads((HERE.parent/'within_sign/result.json').read_bytes())['risk_surfaces']
    old = json.loads((HERE.parent/'branch_mass_imbalance/result.json').read_bytes())['cases']
    prior = {(t['method'],t['family'],F(t['q']),F(t['delta']),F(t['haircut'])):t for t in old}
    index = {}
    for r in doc['scenarios']:
        key = (r['method'],r['family'],F(r['q']),F(r['delta']),F(r['haircut']),F(r['epsilon']),r['scenario'])
        assert key not in index and r['eta_equal_masks']=='0'
        index[key] = r
    counters = Counter()
    adverse_events = set()
    favored_events = set()
    checked = set()
    example = {}
    for method, (family,q,d), h in product(('kelly','markowitz'),CONTROLS,(F(0),F(1,5))):
        accounts,events = extract(dates,method,family,h)
        for t, leaves in events.items():
            dest=adverse_events if t>=0 else favored_events
            dest.update((method,family,h,t,*leaf) for leaf in leaves)
        knots = sorted({-RADIUS,F(0),RADIUS,*events})
        points = set(knots) | {v for x in GRID for v in (x,-x)}
        points.update((a+b)/2 for a,b in pairwise(knots))
        base = calendar_risk(accounts,q,d,F(0))
        _,original = decision(base)
        branch = prior[method,family,q,d,h]
        for cap in CAPS:
            entry = next(row for row in branch['caps'] if row['cap_pct'] == cap)
            assert max(base[date,cap] for date in CALENDARS) == F(entry['worst_risk_eta_0'])
            counters['branch_base_caps'] += 1
            r28rows = surfaces[f'{method}/haircut={h}/{family}'][str(cap)]
            assert set(CALENDARS) == {row['origin'] for row in r28rows} and len(r28rows) == len(CALENDARS)
            for row in r28rows:
                projected=min(F(p['constant'])+q*F(p['q'])+d*F(p['delta']) for p in row['planes'])
                assert base[row['origin'],cap] == projected
                counters['r28_base_risks'] += 1
        tables = {}
        previous = None
        for t in sorted(points):
            values=calendar_risk(accounts,q,d,t)
            _,admitted=decision(values)
            assert admitted==original
            if previous is not None:
                assert all(previous[k]<=v for k,v in values.items())
            previous = values
            tables[t]=values
            counters['signed_continuum_probes'] += 1
        # Строгое неравенство: в точке пересечения риск равен риску слева для данного среза
        for left,right in pairwise(knots):
            assert tables[(left+right)/2] == tables[right]
        for eps, (label,sign) in product(GRID,SIGNS.items()):
            key = (method,family,q,d,h,eps,label)
            checked.add(key)
            saved=index[key]
            t = sign*eps
            values = tables[t]
            published={(r['origin'],r['cap_pct']):F(r['risk']) for r in saved['calendar_cap_upper_risk']}
            assert len(saved['calendar_cap_upper_risk']) == len(CALENDARS)*len(CAPS) and values == published
            assert F(saved['error_bps']) == eps*10000 and F(saved['effective_haircut']) == h+(1-h)*t
            assert F(saved['loss_error_direction']) == sign
            maxima,passed = decision(values)
            assert maxima == {int(cap):F(v) for cap,v in saved['worst_upper_risk_by_cap'].items()}
            assert saved['passing_caps_pct'] == passed and saved['selected_pct'] == max(passed)
            if method=='markowitz' and family=='separated' and h==F(1,5) and t in (0,RADIUS):
                example[t]=maxima[60]
            counters['stored_calendar_risks'] += len(values)
    assert checked == set(index)
    assert not doc['first_adverse_selected_cap_boundary_up_to_100_bps']
    assert counters['stored_calendar_risks'] == doc['verification']['calendar_cap_risk_values_checked']
    assert example == {F(0):F(134,1125),RADIUS:F(143,1125)}
    print('result_sha256',sha256(raw).hexdigest())
    print('controls',len(CONTROLS),'policy_control_haircut_slices',16,'saved_rows',len(checked))
    for k in sorted(counters):
        print(k,counters[k])
    print('distinct_signed_grid_calendar_risks',16*9*len(CAPS)*len(CALENDARS))
    print('positive_or_zero_event_crossings_by_policy_family_haircut_book',len(adverse_events))
    print('negative_event_crossings_by_policy_family_haircut_book',len(favored_events))
    print('first_adverse_cap_boundary_in_0_to_100bp','none','changes_in_full_passing_sets_across_signed_interval',0)
    print('markowitz_separated_haircut_20pct_cap_60_risk_base_adverse100bp',example[F(0)],example[RADIUS])


if __name__ == '__main__':
    main()
