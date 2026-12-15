"""Reconcile signal NAVs without trading. Input root is a checkout of f434111."""
from collections import Counter
from decimal import Decimal as D, localcontext
from fractions import Fraction as Q
from hashlib import sha256
from pathlib import Path
import argparse, csv, json

PINS = {
    'moment_guard_replay': 'b5c1fd4351080cd703c69f4b0507a881003734d57658a36c2397c0b395a230b8',
    'reachable_guard_replay': 'd8ef00743e3040e88e91aa6158a90ded84b8ab49006d6656be17796f249e316f',
    'reachable_guard_forecast_pair': '6f7975f7aabcdd901bc7142e7e84c2912cf49a516beb5f1428b2721f16acc372',
    'reachable_guard_allocation_control': 'ecc8986166b4a8b723c867c749f67f1dc7979851f442fab6e5fba1c55dd1b5ad',
}
ROLES = ('B', 'history', 'equal', 'no_cap', 'cap25')
PATHS = ('0', '1', '2', '2021')


def need(ok, what):
    if not ok:
        raise ValueError(what)


def load(root):
    data = {}
    for folder, digest in PINS.items():
        raw = (root / 'research/mop_dynamic_policy' / folder / 'result.json').read_bytes()
        need(sha256(raw).hexdigest() == digest, folder)
        data[folder] = raw
    return tuple(json.loads(raw, parse_float=D) for raw in data.values())


def dec(x):
    return D(x.numerator) / D(x.denominator)


def masked(source, path):
    return source['calendar_2021'] if path == '2021' else source['market_paths'][path]


def control(source, path):
    if path == '2021':
        item = source['calendar_2021']['books']['guard']
        return item['book'], item['moment_signals']
    return source['guard']['books'][path]['boosted_risk_10bp'], source['guard']['moments'][path]['signals']


def recover(signal, cap):
    # cap_purchases in reachable_guard_replay/run.py uses exact fractions.
    budget, part = Q(signal['pretrade_budget_usd']), Q(signal['pretrade_equity_share'])
    need(budget > 0 and 0 <= part < cap and signal['pretrade_over_cap'] is False,
         'no unique inversion of cap budget')
    return budget / (cap - part)


def verify(m, r, f, a):
    need(m['setup'] == r['setup'] == f['setup'] == a['setup'], 'settings')
    need([item['sha256'] for item in r['inputs'] if item['path'].endswith('/moment_guard_replay/result.json')]
         == [PINS['moment_guard_replay']], 'original moment receipt')
    w = {k: Q(v) for k,v in m['setup']['market_weights'].items()}
    need(w == {'0': Q(1,9), '1': Q(4,9), '2': Q(4,9)}, 'weights')
    ex = f['experiments']['equity_5pct']
    arms = (r['arms']['equity_5pct'], ex['forecasts']['history'], a['equal'], r['arms']['control'],
            r['arms']['equity_2_5pct'])
    paths, losses, hashes = {}, {}, set()
    errors, duplicate, records = [], [], []
    for path in PATHS:
        ref, signals = control(m, path)
        rows = [masked(source, path) for source in arms]
        need(rows[3]['book'] == ref, 'different no-cap book')
        need(rows[0] == masked(a['kelly'],path) == masked(ex['forecasts']['boosted_market'],path), 'different B')
        need(rows[4] == masked(f['experiments']['equity_2_5pct']['forecasts']['boosted_market'],path), 'different cap25')
        days = sorted(signals)
        end = '2021-12-31' if path == '2021' else '2020-12-30'
        need(len(days) == 12 and days[-1] < end, 'calendar')
        capital = {}
        for role, row in zip(ROLES, rows):
            b = row['book']
            need(b['status'] == 'complete' and b['sessions'] == 253 and b['last_reconciled_date']==end, role)
            need(sorted(row['signals'])==days, role+' dates')
            hashes.add(b['ledger_sha256']['daily'])
            if role == 'no_cap':
                for day, original in signals.items():
                    x = row['signals'][day]
                    need(original['selected_package']==x['selected_package'], 'no-cap action')
                    need(original['moment_breach']==x['selected_moment_breach'], 'no-cap moment breach')
                    need(Q(original['K_t'])==Q(x['selected_moment']), 'no-cap selected moment')
                    need(Q(original['candidate_scores']['hold']['K_t'])==Q(x['holding_moment']), 'no-cap holding')
                    need(original['monthly_probability_breach']==x['selected_monthly_probability_breach'], 'no-cap flag')
                    need(Q(original['upper_monthly_loss_probability'])==0, 'no-cap probability')
                start = [Q(signals[day]['pre_order_nav_usd']) for day in days]
            else:
                cap = Q(1,40) if role=='cap25' else Q(1,20)
                start = [recover(row['signals'][day], cap) for day in days]
            last = Q(b['accounting']['terminal_nav_usd'])
            need(start[0]==100000 and last==100000-Q(b['terminal_loss_usd']), 'endpoints')
            capital[role] = start + [last]
        losses[path] = {k:100000-v[-1] for k,v in capital.items()}
        paths[path] = {k:(dec(capital['B'][-1]/capital[k][-1])).ln()*10000 for k in ROLES[1:]}
        months = ex['paired'][path]['months']
        alloc = a['pairs'][path]['months']
        need(len(months)==len(alloc)==12, 'number of months')
        for idx,start in enumerate(days):
            stop = days[idx+1] if idx<11 else end
            ratios = {k:v[idx+1]/v[idx] for k,v in capital.items()}
            logs = {k:dec(v).ln() for k,v in ratios.items()}
            left, right = months[idx], alloc[idx]
            for item, x,y,diff,peer in ((left,'boosted_market','history','boosting_minus_history','history'),
                                        (right,'kelly','equal','kelly_minus_equal','equal')):
                need((item['start'],item['end'])==(start,stop), 'monthly dates')
                for col,target in ((x,logs['B']), (y,logs[peer]),(diff,logs['B']-logs[peer])):
                    errors.append(abs(item[col]-target))
                    need(errors[-1]<D('1e-12'), 'monthly NAV mismatch '+path+' '+start+' '+col)
            duplicate.append(abs(left['boosted_market']-right['kelly']))
            need(duplicate[-1]<D('1e-12'), 'two versions of B')
            order = ('boosting_higher' if ratios['B']>ratios['history'] else
                     'history_higher' if ratios['B']<ratios['history'] else 'equal')
            need(left['exact_nav_ratio_order']==order, 'exact forecast rank')
            for k in ROLES[1:]:
                records.append({'path':path,'start':start,'end':stop,'peer':k,
                                'B_start':capital['B'][idx],'B_end':capital['B'][idx+1],
                                'X_start':capital[k][idx],'X_end':capital[k][idx+1],
                                'delta_bp':(logs['B']-logs[k])*10000})
        for k in ROLES[1:]:
            need(abs(sum(t['delta_bp'] for t in records if t['path']==path and t['peer']==k)-paths[path][k])
                 <D('1e-45'), 'monthly telescope')
    need(len(hashes)==20 and len(records)==192, 'coverage')
    es = {}
    for k,s in zip(ROLES,arms):
        tail, total = Q(1,100), Q(0)
        for loss, mass in sorted(((losses[j][k],w[j]) for j in w),reverse=True):
            use=min(mass,tail)
            total += use*loss
            tail -= use
        es[k]=100*total
        need(tail==0 and es[k]==Q(s['market_tails']['var_es']['99/100']['es_usd']),'ES99 '+k)
    print('20 unique books, 192 positive budgets + 48 no-cap NAV + 20 endpoints')
    print('monthly deltas',len(records),'published',len(errors)//3,'max diff',max(errors),'B double',max(duplicate))
    print('ES99',*(f'{k}={dec(v)}' for k,v in es.items()),'B-equal',dec(es['B']-es['equal']))
    for k in ROLES[1:]:
        pooled=sum(paths[j][k]*dec(w[j]) for j in w)
        print(k,'M04',f'{pooled:+.8f}', '2021',f"{paths['2021'][k]:+.8f}")
    return records


if __name__ == '__main__':
    p=argparse.ArgumentParser()
    p.add_argument('repo',nargs='?',type=Path,default=Path('.'))
    p.add_argument('--csv',type=Path)
    opt=p.parse_args()
    with localcontext() as ctx:
        ctx.prec=70
        rows=verify(*load(opt.repo))
        if opt.csv:
            with opt.csv.open('x',encoding='utf-8',newline='') as h:
                writer=csv.DictWriter(h,fieldnames=rows[0].keys())
                writer.writeheader()
                writer.writerows(rows)
