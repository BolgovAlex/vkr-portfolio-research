"""R14b S09-M1. Read-only comparisons of published development receipts."""
import argparse
import csv
from decimal import Decimal as D, getcontext
from fractions import Fraction as F
import gzip
from hashlib import sha1, sha256
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

getcontext().prec = 70
HERE = Path(__file__).resolve().parent
PIN = "2c8eecb77e13aaf4c1991b5479e57699566c3e3a9e3cc18e3b464cbc1afaecea"
P = 'research/mop_dynamic_policy/'
G = 'research/algorithm_growth/annual_joint_caps/'
R = 'research/hq_reviews/'
T3 = 'research/algorithm_growth/m05_t3_r13/'
T2 = 'research/algorithm_growth/m05_t2_r12/evidence/'
NOM, ANN = 'nominal_backtest/', 'annual_replay/'
GUARDS = ['reachable_guard_'+s+'/' for s in ('forecast_pair', 'allocation_control', 'replay')]
B, H, M = 'boosted_standard', 'historical_standard', 'markowitz_standard'
MODELS = [B, H, M]
PAIRS = [(0, 1), (1, 2), (0, 2)]
DATES = ('2019-12-31', '2020-12-30', '2020-12-31')
MASS = (F(1, 9), F(4, 9), F(4, 9))
START = 100000
FIELDS = ('signals', 'submitted', 'fills', 'daily')


def digest(b):
    return sha256(b).hexdigest()


def load():
    raw = (HERE / 'inputs.json').read_bytes()
    if digest(raw) != PIN:
        raise ValueError('inputs.json')
    data = {}
    for entry in json.loads(raw):
        rev, path = entry['revision'], entry['path']
        if 'M1_INPUTS' in os.environ:
            b = (Path(os.environ['M1_INPUTS']) / entry['dir'] / path).read_bytes()
        else:
            b = subprocess.check_output(['git', 'show', rev+':'+path], cwd=HERE.parent)
        if digest(b) != entry['sha256'] or sha1(f'blob {len(b)}\0'.encode()+b).hexdigest() != entry['blob']:
            raise ValueError(path)
        assert path not in data
        data[path] = b
    assert len(data) == 100
    return data


def js(path):
    return json.loads(DATA[path])


def rows(path):
    return list(csv.DictReader(io.StringIO(DATA[path].decode('utf-8-sig'))))


def encode(obj):
    return (json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=2, default=str)+'\n').encode()


def table(records):
    out = io.StringIO()
    writer = csv.DictWriter(out, list(records[0]), lineterminator='\n')
    writer.writeheader()
    writer.writerows(records)
    return out.getvalue().encode()


def dec(q):
    q = F(q)
    return D(q.numerator)/D(q.denominator)


def usd(x):
    y = dec(x)
    assert y == y.quantize(D('0.000001')), y
    return f'{y:.6f}'


def bp(ratio):
    return dec(ratio).ln()*10000


def fmt(x):
    return f'{x:.15f}'


def tails(nav, probs, confidence):
    assert len(nav) == len(probs) and sum(probs) == 1 and min(probs) >= 0
    loss = [START-v for v in nav]
    cum = F(0)
    for value, weight in sorted(zip(loss, probs)):
        cum += weight
        if cum >= confidence:
            break
    es = value+sum(p*max(0, l-value) for l, p in zip(loss, probs))/(1-confidence)
    return value, es


def trace(book, end):
    selected = {k: [z for z in book[k] if z[0] <= end] for k in ('submitted', 'fills')}
    selected['daily'] = [z for z in book['daily'] if z['date'] <= end]
    selected['signals'] = {k: v for k, v in book['signals'].items() if k <= end}
    return {k: digest(json.dumps(selected[k], sort_keys=True, ensure_ascii=False).encode()) for k in FIELDS}


def verify_links(nom, annual, costs, guard):
    # Compare archived input receipts, keeping absent transitive inputs distinct.
    links = []
    for path, obj in zip([NOM, ANN, NOM+'cost_sensitivity/', *GUARDS], [nom, annual, costs, *guard]):
        for ref in [*obj['inputs'], *(obj[k] for k in ('code', 'protocol') if k in obj)]:
            p = ref['path']
            if p in DATA:
                assert digest(DATA[p]) == ref['sha256'], (path, p)
                links.append([path, p])
    ix = [{r['path']: r['sha256'] for r in x['inputs']} for x in (nom, annual)]
    common = sorted(ix[0].keys() & ix[1].keys())
    assert len(common) == 25 and all(ix[0][p] == ix[1][p] for p in common)
    assert all(P+p+'result.json' in common for p in ('nominal_forecast_tape/', 'monthly_rank_tape/'))
    assert nom['runtime'] == annual['runtime']
    assert digest(DATA[P+ANN+'PRICE_OBJECTIVE_10BP.md']) == annual['price_objective_10bp']['protocol']['sha256']
    f = js(P+'nominal_forecast_tape/result.json')
    rank = js(P+'monthly_rank_tape/result.json')
    assert f['input_sha256']['result.json'] == digest(DATA[P+'monthly_rank_tape/result.json'])
    assert f['input_sha256']['PROTOCOL.md'] == digest(DATA[P+'nominal_forecast_tape/PROTOCOL.md'])
    signals = list(f['signals'])
    assert len(signals) == 12 and signals == sorted(rank['signals'])
    for day, signal in f['signals'].items():
        a = rank['signals'][day]
        assert a['ids'] == signal['ids'] and len(set(a['ids'])) == 16
        assert signal['last_train_exit'] < day and signal['training_rows'] > 0
        assert a['matched'] == len(a['ranks']) == len(a['complete_intervals']) == 60
        assert abs(F(str(a['probability_per_row']))*60-1) < F(1, 10**15)
        assert all(len(row) == 16 and min(row) >= 0 and max(row) <= 1 for row in a['ranks'])
        hist, ml = (signal['forecasts'][k] for k in ('history', 'boosted_market'))
        assert len(hist) == len(ml) == 16 and all(z == hist[0] for z in hist)
        assert all(len(z) == 3 and sorted(z) == z and z[0] >= -1 for z in hist+ml)
        for key in MODELS:
            state = nom['branches'][key]['signals'][day]
            assert set(state['targets']) == set(a['ids']) | set(state['positions'])
    settings = js('research/s04_joint_2020_r5/protocol.json')
    assert [settings[k] for k in ('commission_bps_per_side', 'limit_band', 'cash_interest_rate')] == ['3','0.05','0']
    assert settings['first_session'] == DATES[0] and settings['last_session'] == DATES[2]
    return dict(links_verified=links, common_input_receipts=common, common_runtime=nom['runtime'],
                training_versions=f['versions'], forecast_input_hashes=f['input_sha256'], signals=signals)


def nominal(nom, ann, costs, signals):
    store = nom['branches']
    books = [store[name] for name in MODELS]
    dates = [d['date'] for d in books[0]['daily']]
    assert dates == sorted(set(dates)) and len(dates) == 254 and tuple(dates[-2:]) == DATES[1:]
    raw = {}
    for name, book in store.items():
        assert list(book['signals']) == signals and [d['date'] for d in book['daily']] == dates
        daily = {x['date']: x for x in book['daily']}
        assert F(daily[DATES[0]]['nav_usd']) == START
        for day, d in daily.items():
            items = [F(d[k+'_usd']) for k in ('settled_cash','unsettled_sales','dividend_receivables','marked_positions')]
            assert sum(items) == F(d['nav_usd']) and min(items) >= 0, (name, day)
            if day in signals:
                s = book['signals'][day]
                for k in ('nav_usd','settled_cash_usd','unsettled_sales_usd','dividend_receivables_usd'):
                    assert F(s[k]) == F(d[k])
                w = list(map(F, s['targets'].values()))
                assert min(w) >= 0 and max(w) <= F(1,10) and sum(w) <= F(4,5)
        for _, _, qty, price, fee in book['fills']:
            assert abs(F(qty))*F(price)*3 == F(fee)*10000
        acc = book['accounting']
        assert sum(F(x[-1]) for x in book['fills']) == F(acc['fees_usd'])
        assert F(acc['maximum_nav_error_usd']) == 0
        assert F(acc['terminal_nav_usd']) == F(daily[dates[-1]]['nav_usd'])
        raw[name] = dict(fees=acc['fees_usd'], trades=acc['independent_fills'],
                         max_dd=acc['maximum_drawdown'], rights=acc['ending_receivables_usd'])
    assert [(z['forecast'],z['method'],z['order_policy']) for z in books] == [
        ('boosted_market','kelly','standard'), ('history','kelly','standard'), ('history','markowitz','standard')]
    assert len(store) == 5 and set(ann['nominal_prefix']) == set(ann['zero_price_replacement']) == {B,H,'boosted_risk'}
    binding = {}
    for name in (B,H,'boosted_risk',M):
        hashes = trace(store[name], DATES[1])
        binding[name] = hashes
        if name != M:
            z = ann['zero_price_replacement'][name]
            assert z['matches_direct_own_price_replay'] and not z['first_difference_from_nominal_control']
            assert hashes == z['ledger_sha256'] == ann['nominal_prefix'][name]['ledger_sha256']
        else:
            assert all(hashes != c['ledger_sha256'] for c in ann['nominal_prefix'].values())
    cost_nav = {}
    grid = costs['books_by_commission_bps_per_side']
    assert set(grid) == {'3','13','33'}
    for rate, group in grid.items():
        assert set(group) == {B,H,'boosted_risk_10bp'}
        for name, obj in group.items():
            assert F(obj['absolute_traded_notional_usd'])*int(rate) == 10000*F(obj['independent_accounting']['fees_usd'])
            if rate == '3' and name in (B,H):
                assert obj['ledger_sha256'] == trace(store[name], DATES[2])
        cost_nav[rate] = group[B]['summary']['terminal_nav_usd']
    return dict(nominal=raw, truncated_hashes=binding, cost_B=cost_nav)


def chain(nom, signals):
    books = [nom['branches'][k] for k in MODELS]
    nav = [{x['date']:F(x['nav_usd']) for x in v['daily']} for v in books]
    def ratios(values):
        return [values[i]/values[j] for i,j in PAIRS]
    def line(start, end):
        a,b = [[v[t] for v in nav] for t in (start, end)]
        scores = ratios([x/y for x,y in zip(b,a)])
        assert scores[0]*scores[1] == scores[2] and abs(bp(scores[0])+bp(scores[1])-bp(scores[2])) < D('1e-60')
        return dict(start=start, end=end, **{k+s:usd(z) for k,x,y in zip('BHM',a,b)
                                           for s,z in [('_start',x),('_end',y)]},
                    **{label+'_bp':fmt(bp(q)) for label,q in zip(('B_H','H_M','B_M'),scores)})
    series = []
    totals = {}
    for end in DATES[1:]:
        seq = [*signals,end]
        intervals = [line(x,y) for x,y in zip(seq,seq[1:])]
        total = line(seq[0],end)
        for k in ('B_H_bp','H_M_bp','B_M_bp'):
            assert abs(sum(D(x[k]) for x in intervals)-D(total[k])) < D('1e-13')
        series.extend(dict(terminal=end, **x) for x in intervals)
        totals[end] = dict(total, B_M_usd=usd(nav[0][end]-nav[2][end]), H_M_usd=usd(nav[1][end]-nav[2][end]))
    fills = sorted(set(r[0] for r in books[0]['fills']))
    assert len(fills) == 12 and all(fills == sorted(set(r[0] for r in z['fills'])) for z in books)
    assert fills == [next(d for d in nav[0] if d > t) for t in signals]
    full = [line(a,b) for a,b in zip(fills,fills[1:])]
    means = {}
    for (i,j),k in zip(PAIRS,('B_H_bp','H_M_bp','B_M_bp')):
        ratio = (nav[i][fills[-1]]/nav[i][fills[0]]) / (nav[j][fills[-1]]/nav[j][fills[0]])
        means[k] = fmt(bp(ratio)/11)
        assert abs(sum(D(x[k]) for x in full)/11-D(means[k]))<D('1e-14')
    split = dict(first=line(DATES[0],fills[0]), full_11=line(fills[0],fills[-1]), mean_bp=means,
                 last_30=line(fills[-1],DATES[1]), last_31=line(fills[-1],DATES[2]))
    change = {}
    for name,book in zip('BHM',books):
        a,b = book['daily'][-2:]
        change[name] = {k:usd(F(b[k])-F(a[k])) for k in a if k.endswith('_usd')}
    terminal = line(*DATES[1:])
    terminal['B_M_usd'] = usd(F(change['B']['nav_usd'])-F(change['M']['nav_usd']))
    # First different lot between the two historical controls.
    def quantities(batch):
        return {key:(qty,limit) for key,qty,limit in batch[2]}
    day = signals[0]
    h,m = [quantities(t['submitted'][0]) for t in books[1:]]
    key = next(k for k in sorted(h.keys() | m.keys()) if h.get(k)!=m.get(k))
    assert h[key][1] == m[key][1] and key == 'CUSIP.209115104'
    witness = {}
    for code,book in zip('HM',books[1:]):
        first = next(t for t in book['fills'] if t[1]==key)
        witness[code] = dict(target=book['signals'][day]['targets'][key],
                             order=quantities(book['submitted'][0])[key],fill=first,
                             nav=book['daily'][1]['nav_usd'])
    dt,security,qty,price,fee = books[0]['fills'][0]
    base = abs(F(qty))*F(price)
    reprice = dict(day=dt, security=security, notional=usd(base), fee3=fee, static_fee10=usd(base/1000),
                   static_delta=usd(base/1000-F(fee)))
    return series,full,dict(execution_split=split, totals=totals, last_day=terminal, last_components=change,
                       first_control_difference=dict(signal=day,security=key,**witness), first_B_fee=reprice)


def first_targets(nom):
    # The state is cash only. The fee on the fixed target is f*x of initial NAV.
    code = DATA['tools/s07/allocation.py'].decode()
    assert 'weights.sum() > risky_cap * (1 - fee) + WEIGHT_TOLERANCE' in code
    assert 'WEIGHT_TOLERANCE = 1e-9' in code
    out = {}
    for key in MODELS:
        s = nom['branches'][key]['signals'][DATES[0]]
        assert not s['positions'] and F(s['nav_usd']) == START
        x = sum(map(F, s['targets'].values()))
        gaps = [x-F(4,5)*(1-x*rate/10000) for rate in (3,10)]
        assert gaps[0] <= F(1,10**9) < gaps[1]
        out[key] = dict(target=str(x), excess_3_usd=fmt(dec(START*gaps[0])),
                        excess_10_usd=fmt(dec(START*gaps[1])))
    return out


def scenario_risk(ann):
    weights = tuple(F(ann['market_weights'][k]) for k in '012')
    plan = js('research/s09_conditional_path_2020/annual_forecast_pair/protocol.json')
    cal = js(G+'calibration.json')
    assert digest(DATA[G+'price_model.py']) == plan['price_model_sha256']
    assert digest(DATA[G+'calibration.json']) == plan['calibration_sha256']
    assert plan['market_weights'] == ann['market_weights'] and weights == MASS
    assert len(cal['regimes']) == 3
    for i, regime in enumerate(cal['regimes']):
        assert i == regime['id'] and F(regime['weight']) == MASS[i] and len(regime['levels']) == 253
    assert ann['calendar'] == dict(marks=253, origin=DATES[0], terminal=DATES[1], transitions=252)
    assert all(t['access'] == 'published' for t in ann['market_transform'].values())
    result = {}
    for leg in [ann, ann['price_objective_10bp']]:
        for key, summary in leg['tails'].items():
            nav = []
            for p in '012':
                group = leg['books'][p]
                assert set(group) == set(leg['tails'])
                book = group[key]
                acc = book['accounting']
                assert book['status'] == 'complete' and book['missing_input'] is None
                assert book['sessions'] == acc['independent_daily_nav_marks'] == 253
                assert book['decisions'] == 12 and book['last_reconciled_date'] == DATES[1]
                assert F(acc['maximum_nav_error_usd']) == 0
                assert F(acc['fees_usd'])*10000 == 3*F(acc['traded_notional_usd'])
                assert book['causal_prefix']['through'] == '2020-02-03'
                assert set(book['ledger_sha256']) == set(FIELDS)
                if key == 'boosted_risk':
                    assert book['package_choices'] == {'hold':12}
                nav.append(F(acc['terminal_nav_usd']))
                assert START-nav[-1] == F(book['terminal_loss_usd'])
            assert not F(summary['unknown_mass'])
            values = {}
            for level in ('19/20', '99/100'):
                v, es = tails(nav, weights, F(level))
                saved = summary['var_es'][level]
                assert v == F(saved['var_usd']) and es == F(saved['es_usd'])
                values[level] = [usd(v), usd(es)]
            for limit in (10000, 25000):
                mass = sum((p for p,x in zip(weights, nav) if START-x>limit), F(0))
                bounds = summary['exceedance'][str(limit)]
                assert mass == F(bounds['lower']) == F(bounds['upper'])
                values['p_gt_'+str(limit)] = str(mass)
            result[key] = dict(nav=list(map(usd,nav)), risks=values,
                               expected_log_bp=fmt(sum(dec(p)*bp(x/START) for p,x in zip(weights,nav))))
    assert set(result) == {B,H,'boosted_risk','boosted_risk_10bp'} and M not in result
    return result


def guard_effects(guard):
    pair,alloc,replay = guard
    cap = pair['experiments']['equity_5pct']
    arms = replay['arms']
    boosted = cap['forecasts']['boosted_market']
    for group in guard:
        assert F(group['setup']['target']) == F(1,20)
        assert tuple(F(group['setup']['market_weights'][k]) for k in '012') == MASS
    for name in ('market_paths','market_tails','calendar_2021'):
        assert boosted[name] == alloc['kelly'][name] == arms['equity_5pct'][name]
    assert set(cap['forecasts']) == {'boosted_market','history'}
    for period in pair['forecast_support'].values():
        assert len(period) == 12 and all(s == {'assets':16,'scenarios':60} for s in period.values())
    first = boosted['market_paths']['0']['signals'][DATES[0]]
    assert F(first['original_purchase_usage_usd']) > F(first['pretrade_budget_usd']) == 5000
    assert F(first['retained_purchase_usage_usd']) < 5000
    groups = {'B':boosted, 'history':cap['forecasts']['history'], 'equal':alloc['equal'],
              'no_cap':arms['control'], 'cap_2_5':arms['equity_2_5pct']}
    monthly = rows(R+'r11/monthly_effects.csv')
    targets = {(t['window'],t['metric']):D(t['value']) for t in rows(R+'r14/money_table.csv')
               if t['experiment']=='S09-D3'}
    assert len(monthly)==48 and len(targets)==12
    terminal = {k:[] for k in groups}
    max_error = D(0)
    for p in ('0','1','2','2021'):
        section = [r for r in monthly if r['path']==p]
        assert len(section)==12
        nav = {key:F(START) for key in groups}
        before = DATES[2] if p=='2021' else DATES[0]
        for row,mon in zip(section,alloc['pairs'][p]['months'],strict=True):
            assert before==row['start']==mon['start'] and row['end']==mon['end']
            before = row['end']
            growth = {}
            for key in groups:
                assert nav[key]==F(row[key+'_start_usd'])
                new = F(row[key+'_end_usd'])
                growth[key] = bp(new/nav[key])
                nav[key] = new
            for key in list(groups)[1:]:
                error = abs(growth['B']-growth[key]-D(row['B_minus_'+key+'_log_bp']))
                max_error = max(max_error,error)
        for key,arm in groups.items():
            obj = arm['calendar_2021'] if p=='2021' else arm['market_paths'][p]
            book = obj['book']
            acc = book['accounting']
            assert before == book['last_reconciled_date'] and F(acc['terminal_nav_usd']) == nav[key]
            assert F(acc['fees_usd'])*10000 == 3*F(acc['traded_notional_usd'])
            terminal[key].append(nav[key])
    effects = {}
    for name in list(groups)[1:]:
        ratios = [bp(b/k) for b,k in zip(terminal['B'],terminal[name])]
        effect = sum(dec(p)*g for p,g in zip(MASS,ratios[:3]))
        es = [tails(terminal[k][:3],MASS,F(99,100))[1] for k in ('B',name)]
        field = 'B_minus_'+name
        for code,value in [(('M04',field),effect),(('2021',field),ratios[3]),
                           (('M04',field+'_ES99_loss'),dec(es[0]-es[1]))]:
            max_error = max(max_error,abs(value-targets[code]))
        effects[field] = dict(path_bp=list(map(fmt,ratios)), M04_bp=fmt(effect), ES99_usd=usd(es[0]-es[1]))
    assert max_error < D('1e-9'), max_error
    return dict(first_usage_usd=[first[k+'_usd'] for k in
                ('original_purchase_usage','pretrade_budget','retained_purchase_usage')],
                effects=effects, max_abs_bp_or_usd_error=fmt(max_error),
                B_terminal=list(map(usd,terminal['B'])), paths=['0','1','2','2021_unweighted'])


def m05_terminal():
    pins = js(T2+'inputs.json')
    for path,sha in pins['archived_input_sha256'].items():
        assert digest(DATA[G+path]) == sha
    for k in ('annual','development','ledger_gate'):
        entry = pins['imports'][k]
        assert digest(DATA[entry['path'].split('/',1)[1]]) == entry['sha256']
    c = '2020-12-31'
    archives = json.loads(gzip.decompress(DATA[G+'transfer/paths.json.gz']))
    archives[c] = json.loads(gzip.decompress(DATA[G+'paths.json.gz']))
    records = rows(T3+'tables/books.csv')
    hashes, seen = set(), set()
    for rec in records:
        day, mode, method, mask = rec['key'].split('/')
        assert rec['key'] not in seen and rec['status']=='PASS'
        seen.add(rec['key'])
        saved = archives[day][int(mode)]
        assert saved['mode'] == int(mode) and F(saved['market']['weight'])==MASS[int(mode)]==F(rec['regime_weight'])
        if day == c:
            assert saved['source_sha256']['nominal_year'] == pins['imports']['year_end']['sha256']
        book = saved['results']['conservative/'+method+'/20'][mask]
        assert rec['trace_sha256']==book['trace_sha256'] and book['complete']
        hashes.add(book['trace_sha256'])
        v,a,f,u,w = [F(rec[t+'_usd']) for t in ('nav','equity','fees','turnover','R')]
        assert (v,a,f)==tuple(F(book[t+'_usd']) for t in ('nav','retained_equity','fees'))
        assert 10000*f==3*u and v==F(rec['settled_cash_usd'])+F(rec['unsettled_sales_usd'])+a+w
        assert F(rec['rights_accrued_usd'])-F(rec['rights_paid_usd'])==w
        assert F(rec['loss_after_writeoff_usd'])==START-v+F(26,125)*a+w
    assert len(seen)==90 and len(hashes)==85
    proof = js(T3+'results.json')['paired']['full']['groups']
    u5 = {v['name']:v for v in map(json.loads,DATA['M05_U5/result.jsonl'].splitlines())}
    # All three series columns have positive mass at q=1/2.
    result = {}
    for rule in ('raw','stress'):
        risk, growth = {}, {}
        for method in ('kelly','markowitz'):
            nav, mass, cells = [], [], []
            for z in records:
                if z['calendar_origin']!=c or z['method']!=method or z['mask'] not in ('base','pair_12','pair_34'):
                    continue
                p = F(z['series_mass_intercept'])+F(z['series_mass_q_coefficient'])/2
                assert p == F(z['regime_weight'])*(F(1,2) if z['mask']=='base' else F(1,4))
                val = F(z['nav_usd'])
                if rule=='stress':
                    val -= F(24,125)*F(z['equity_usd'])+F(z['R_usd'])
                nav.append(val)
                mass.append(p)
                cells.append(z['key'])
            assert len(nav)==9 and min(mass)>F(1,100)
            var,es = tails(nav,mass,F(99,100))
            assert var==es==START-min(nav)
            growth[method] = sum(dec(p)*bp(v/START) for p,v in zip(mass,nav))
            risk[method] = dict(var99=usd(var), es99=usd(es), worst=cells[nav.index(min(nav))])
        gap = F(risk['kelly']['var99'])-F(risk['markowitz']['var99'])
        result[rule] = dict(delta_VaR99_usd=usd(gap), delta_expected_log_bp=fmt(growth['kelly']-growth['markowitz']), **risk)
    t3 = next(t for t in proof if t['calendar']=='C' and t['family']=='series')
    assert F(result['raw']['delta_VaR99_usd']) < 0 < F(result['stress']['delta_VaR99_usd']) == F(t3['minimum'])
    assert F(t3['minimum']) == F(u5['C series']['full']['independent'][0][0])
    result['year_end_source_receipt_only'] = pins['imports']['year_end']['sha256']
    return result


def portability():
    results = js(P+'sequential_fill_2021/validation.json')['books']
    events = {}
    for method, obj in results.items():
        a = obj['archive']['first_difference']['submitted']
        old, new = a['archive'], a['native']
        assert old[:2]==new[:2]
        diff = set(map(tuple,old[2])) ^ set(map(tuple,new[2]))
        assert len(diff)==1
        sec,qty,px = diff.pop()
        assert qty=='-1'
        events[method] = dict(signal=old[0], security=sec, limit=px,
                              sale_in='archive' if [sec,qty,px] in old[2] else 'Windows')
    assert len(events)==3
    return dict(revision=js(P+'sequential_fill_2021/manifest.json')['revision'],
                first_submission_differences=events, cause='UNKNOWN')


def hq_replay():
    # Supply only the pinned public inputs read by weights_review.py.
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder).resolve()
        script = R+'r14/weights_review.py'
        for p in (P+GUARDS[1]+'PROTOCOL.md', P+GUARDS[1]+'result.json', R+'r11/monthly_effects.csv', script):
            dest = root/('ctrl' if p.startswith(R) else 'base')/p
            dest.parent.mkdir(parents=True,exist_ok=True)
            dest.write_bytes(DATA[p])
        out = subprocess.check_output([sys.executable,'-I','-B',str(root/'ctrl'/script),
                                       str(root/'base'),str(root/'ctrl')],cwd=root,timeout=600)
    out = out.replace(b'\r\n',b'\n')
    assert out == DATA[R+'r14/weights_review.txt']
    return out


def checks_extra(nom, ann):
    c = 'research/completion/m03_s01_monthly_replay_r2/'
    old = js(c+'gamma_3_summary.json')
    assert old['execution_fee_bps']==10 and old['common_marks']==503 and old['completed_common_months']==24
    assert old['fixed_position_path_risk_only'] and set(old['methods'])=={'kelly','markowitz'}
    assert set(js(c+'comparison.json')['kelly_against_each_markowitz_gamma'])=={'1','3','10'}
    assert js('research/s09_conditional_path_2020/annual_forecast_pair/protocol.json')['forecast_roles']==[
        'relative_fixed_blend','relative_ml_joint']
    assert len(js(R+'r14b/inputs.json')['inputs'])==26
    assert digest(DATA[R+'r14b/inputs.json'])=='5d22fb63386b059cd0c8c6e9d1ef415793152e0ab9d0283556555dc0fa825753'
    for k in ('history','boosted_market'):
        completed = js(P+'transfer_annual_2021/forecasts.json')['signals']
        assert len(completed)==12 and all(z['last_train_exit']<t and len(z['forecasts'][k])==16
                                          for t,z in completed.items())
    assert nom['branches'][B]['order_policy'] == 'standard'
    assert nom['branches']['boosted_risk']['order_policy'] == 'risk'
    assert all(ann['books'][k][B]['ledger_sha256'] != ann['books'][k]['boosted_risk']['ledger_sha256']
               for k in '012')
    x = [F(ann['books'][k][B]['accounting']['terminal_nav_usd']) for k in '012']
    delta = sum((dec(w)-dec(F(1,3)))*bp(v/START) for w,v in zip(MASS,x))
    assert delta != 0
    return dict(first_targets=first_targets(nom), B_expected_log_bp_original_minus_uniform=fmt(delta),
                M03_last=old['last_common_mark'], M03_fixed_only=old['fixed_position_path_risk_only'])


def validate_decision(proof):
    d = json.loads((HERE/'decision.json').read_bytes())
    assert d['inputs_sha256']==PIN and not d['run_authorized'] and d['needs_new_calculation']
    assert d['s10_selection'] is None and d['paired_annual_B_minus_M'] is None
    known = d['known']
    assert known['matched_growth'] == {**proof['totals'], 'mean_full_11_bp': proof['execution_split']['mean_bp']}
    assert known['var95_B_usd']==proof['annual'][B]['risks']['19/20'][0]
    assert known['var95_H_usd']==proof['annual'][H]['risks']['19/20'][0] and known['var95_M_usd'] is None
    proposal = d['proposal']
    assert (proposal['candidate'],proposal['control']) == (H,M)
    assert proposal['terminal']==DATES[1] and proposal['fees_bp_per_side']==3
    assert tuple(map(F,proposal['weights']))==MASS and proposal['budget']['new_weighted_books']==3
    data = list(csv.DictReader(io.StringIO((HERE/'compatibility.csv').read_text(encoding='utf-8'))))
    assert len(data)==len({x['id'] for x in data})==15
    for row in data:
        assert all(row.values())
        for path in row['evidence'].split(' | '):
            assert path in DATA or P+path in DATA, path
    matrix = {x['id']:x for x in data}
    assert matrix['N-BM']['annual_pair']=='NO' and matrix['A-BH']['annual_pair']=='YES'
    assert matrix['A-P']['candidate']=='boosted_risk_10bp'
    assert matrix['S01']['fee_bp_each_side']=='10' and matrix['A-BH']['fee_bp_each_side']=='3'


def calculate():
    nom, ann, costs, *guard = [js(P+x+'result.json') for x in [NOM, ANN, NOM+'cost_sensitivity/', *GUARDS]]
    links = verify_links(nom,ann,costs,guard)
    n = nominal(nom,ann,costs,links['signals'])
    seq,full,witness = chain(nom,links['signals'])
    proof = dict(links=links, **n, **witness, annual=scenario_risk(ann), guard=guard_effects(guard),
                 M05_C_series_half=m05_terminal(), N1=portability(), **checks_extra(nom,ann))
    validate_decision(proof)
    return {'witness.json':encode(proof), 'monthly.csv':table(seq),
            'execution_intervals.csv':table(full), 'weights.txt':hq_replay()}


if __name__ == '__main__':
    if not __debug__:
        raise SystemExit('Do not use -O')
    parser = argparse.ArgumentParser()
    option = parser.add_mutually_exclusive_group(required=True)
    option.add_argument('--check',action='store_true')
    option.add_argument('--emit',action='store_true')
    args = parser.parse_args()
    DATA = load()
    for path,b in calculate().items():
        if args.emit:
            (HERE/path).write_bytes(b)
        if b != (HERE/path).read_bytes():
            raise ValueError(path)
        print(path,digest(b))
    print('PASS 100 pins | 5 nominal branches | 12 M04 books | 48 HQ intervals | 90 M05 books')
