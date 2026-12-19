"""Независимая сверка S09-M1. Читаются только закрепленные входы разработки."""

import argparse
import csv
import gzip
import hashlib
import io
import json
import os
from decimal import Decimal as D, localcontext
from fractions import Fraction as Q
from pathlib import Path
from subprocess import check_output


HERE = Path(__file__).resolve().parent
MANIFEST = '2c8eecb77e13aaf4c1991b5479e57699566c3e3a9e3cc18e3b464cbc1afaecea'
MOP = 'research/mop_dynamic_policy/'
CAP = 'research/algorithm_growth/annual_joint_caps/'
T3 = 'research/algorithm_growth/m05_t3_r13/'
B, H, M = 'boosted_standard', 'historical_standard', 'markowitz_standard'
START, END, FULL = '2019-12-31', '2020-12-30', '2020-12-31'
MONEY = 100000
LAW = {'0': Q(1, 9), '1': Q(4, 9), '2': Q(4, 9)}
RATE = Q(3, 10000)


def require(ok, label):
    if not ok:
        raise ValueError(label)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def verified_inputs():
    manifest = (HERE / 'inputs.json').read_bytes()
    require(sha(manifest) == MANIFEST, 'inputs.json SHA256')
    root = os.getenv('M1_INPUTS')
    if not root:
        repo = check_output(['git', 'rev-parse', '--show-toplevel'], cwd=HERE).decode().strip()
    files = {}
    for rec in json.loads(manifest):
        source, path = rec['dir'], rec['path']
        data = ((Path(root) / source / path).read_bytes() if root else
                check_output(['git', 'show', rec['revision'] + ':' + path], cwd=repo))
        oid = hashlib.sha1(b'blob %d\0' % len(data) + data).hexdigest()
        require(sha(data) == rec['sha256'] and oid == rec['blob'], (source, path))
        require((source, path) not in files, 'duplicate input')
        files[source, path] = data
    require(len(files) == 100, 'input count')
    print('inputs SHA-256 + Git blob', len(files), MANIFEST)
    return files


def decimal(q):
    return D(q.numerator) / q.denominator


def log_ratio(x, y):
    return decimal(Q(x) / Q(y)).ln()


def tails(losses, alpha):
    """Левый квантиль и средняя потеря сверх него с долей граничного атома."""
    require(sum(p for x, p in losses) == 1 and min(p for x, p in losses) >= 0, 'mass')
    cdf = Q(0)
    for var, mass in sorted(losses):
        cdf += mass
        if cdf >= alpha:
            excess = sum(max(x - var, 0) * p for x, p in losses)
            return var, var + excess / (1 - alpha)
    raise ValueError('missing tail')


def first_gradient(weights, rank, forecast, markowitz):
    """Аналитическая проверка первого решения из денег, без вызова оптимизатора."""
    def interpolate(u, quantiles):
        lo, mid, hi = quantiles
        knots = [(0, max(-1, lo - (mid - lo) / 6)), (.05, lo), (.5, mid),
                 (.95, hi), (1, hi + (hi - mid) / 6)]
        for (a, x), (b, y) in zip(knots, knots[1:]):
            if u <= b:
                return x + (u - a) * (y - x) / (b - a)
        raise ValueError('rank')

    fee = float(RATE)
    rows = [[interpolate(u, q) - fee for u, q in zip(row, forecast, strict=True)]
            for row in rank['ranks']]
    w = [float(weights[k]) for k in rank['ids']]
    returns = [sum(x * y for x, y in zip(row, w)) for row in rows]
    require(min(returns) > -1, 'positive gross')
    mean = sum(returns) / len(rows)
    scale = [1 - 3 * (r - mean) if markowitz else 1 / (1 + r) for r in returns]
    grad = [sum(x * y for x, y in zip(col, scale)) / len(rows) for col in zip(*rows)]
    # В долях после комиссии вершины содержат k=0..8 имен по 10%.
    # В исходных долях каждая ненулевая координата равна 1/(10 + k*f).
    ordered = sorted(grad, reverse=True)
    best = max(sum(ordered[:k]) / (10 + k * fee) for k in range(9))
    return best - sum(x * y for x, y in zip(w, grad))


def tape_checks(files, results):
    for output in results:
        for rec in [output['protocol'], output['code'], *output['inputs']]:
            key = ('base', rec['path'])
            if key in files:
                require(sha(files[key]) == rec['sha256'] and len(files[key]) == rec['bytes'], key)
    fr = files['base', MOP + 'nominal_forecast_tape/result.json']
    rr = files['base', MOP + 'monthly_rank_tape/result.json']
    fc, rk = json.loads(fr), json.loads(rr)
    require(fc['input_sha256']['result.json'] == sha(rr), 'rank source')
    for output in results:
        hashes = {i['sha256'] for i in output['inputs']}
        require({sha(fr), sha(rr)} <= hashes, 'forecast/rank receipts')
    require(fc['signals'].keys() == rk['signals'].keys() and len(fc['signals']) == 12, 'signal support')
    for day, obs in fc['signals'].items():
        r = rk['signals'][day]
        require(obs['last_train_exit'] < day and max(t[-1] for t in r['complete_intervals']) < day, day)
        require(obs['ids'] == r['ids'] and len(set(obs['ids'])) == len(obs['ids']) == 16, day)
        require(len(r['ranks']) == r['matched'] == 60 and r['probability_per_row'] == 1/60, day)
        require(all(len(row) == 16 for row in r['ranks']), day)
        predictions = obs['forecasts']
        require(all(len(predictions[k]) == 16 for k in ('history', 'boosted_market')), day)
        require(len(set(map(tuple, predictions['history']))) == 1, 'pooled history')
    return fc['signals'], rk['signals']


def ledger(book, fc, rate=RATE, lag=1):
    """Проверка фактических сумм и привязок без имитации исполнения."""
    rows = {r['date']: r for r in book['daily']}
    days = list(rows)
    require(len(days) == len(book['daily']) == 254 and days == sorted(days), 'calendar')
    require(days[0] == START and days[-2:] == [END, FULL], 'terminal')
    require(Q(rows[START]['nav_usd']) == MONEY, 'initial NAV')
    fields = ['settled_cash_usd', 'unsettled_sales_usd', 'dividend_receivables_usd']
    for day, rec in rows.items():
        total = sum(Q(rec[k]) for k in fields) + Q(rec['marked_positions_usd'])
        require(total == Q(rec['nav_usd']) and Q(rec['settled_cash_usd']) >= 0, 'balance ' + day)
    require(list(book['signals']) == list(fc) == [d for d, _, _ in book['submitted']], 'signals')
    orders = {}
    for day, _, batch in book['submitted']:
        obs = book['signals'][day]
        require(all(Q(obs[k]) == Q(rows[day][k]) for k in fields + ['nav_usd']), 'signal balance')
        require(batch == obs['full_local_orders'], 'order selection')
        targets = {k: Q(x) for k, x in obs['targets'].items()}
        require(targets.keys() == set(fc[day]['ids']) | obs['positions'].keys(), 'universe')
        require(all(0 <= w <= Q(1, 10) and (k in fc[day]['ids'] or w == 0)
                    for k, w in targets.items()) and sum(targets.values()) <= Q(4, 5), 'weights')
        reserved = Q(0)
        for key, qty, limit in batch:
            index = (days[days.index(day) + lag], key)
            require(index not in orders and Q(qty).denominator == 1, 'lot')
            orders[index] = (Q(qty), Q(limit))
            reserved += max(Q(qty), 0) * Q(limit) * (1 + rate)
        require(reserved <= Q(obs['settled_cash_usd']), 'buy reserve')
    gross = costs = signed = Q(0)
    for day, key, qty, price, fee in book['fills']:
        q, p, f = Q(qty), Q(price), Q(fee)
        require((day, key) in orders, 'execution date')
        size, limit = orders.pop((day, key))
        require(size == q and q * (limit - p) >= 0, 'execution terms')
        require(f == abs(q) * p * rate, 'fee')
        gross += abs(q) * p
        costs += f
        signed += q * p
    audit = book['accounting']
    require(costs == Q(audit['fees_usd']) and gross == Q(audit['traded_notional_usd']), 'turnover')
    # Начисленные и еще не выплаченные дивиденды входят в NAV отдельно.
    free = MONEY - signed - costs + Q(audit['gross_distributions_usd'])
    require(free == sum(Q(rows[FULL][k]) for k in fields[:2]), 'cash closure')
    require(Q(rows[FULL]['nav_usd']) == Q(audit['terminal_nav_usd']), 'NAV closure')
    return days


def reject(label, operation, reason):
    try:
        operation()
    except ValueError as exc:
        require(str(exc) == reason, (label, str(exc)))
        print('rejected', label, reason)
    else:
        raise ValueError('mutation accepted ' + label)


def growth(books, fc, rk):
    days = None
    for name in (B, H, M):
        book = books[name]
        pred = 'boosted_market' if name == B else 'history'
        require(book['forecast'] == pred and book['order_policy'] == 'standard' and
                book['method'] == ('markowitz' if name == M else 'kelly'), name)
        checked = ledger(book, fc)
        require(days is None or days == checked, 'common dates')
        days = checked
        start = book['signals'][START]
        require(not start['positions'], 'initial holdings')
        weights = start['targets']
        total = sum(map(Q, weights.values()))
        require(abs(total - Q(4, 5) * (1 - RATE * total)) < Q(1, 10**9), 'first target')
        excess = total - Q(4, 5) * (1 - Q(10, 10000) * total)
        require(excess > Q(44, MONEY), '10bp target incompatible')
        gap = first_gradient(weights, rk[START], fc[START]['forecasts'][pred], name == M)
        require(abs(gap) <= 1e-7, 'gradient ' + name)
        print(name, 'fills', len(book['fills']), 'first gap %.9g' % gap,
              '10bp cap excess USD', decimal(excess * MONEY))
    wrong = first_gradient(books[B]['signals'][START]['targets'], rk[START],
                           fc[START]['forecasts']['history'], False)
    require(wrong > 1e-7, 'forecast mutation')
    print('rejected forecast substitution, gap %.9g' % wrong)
    reject('fee 10bp', lambda: ledger(books[B], fc, rate=Q(1, 1000)), 'fee')
    reject('same close', lambda: ledger(books[B], fc, lag=0), 'execution date')
    require(books[B]['signals'][START]['targets'] == books['boosted_risk']['signals'][START]['targets']
            and books[B]['submitted'][0][2] and not books['boosted_risk']['submitted'][0][2], 'package')
    nav = {name: {r['date']: Q(r['nav_usd']) for r in books[name]['daily']} for name in (B, H, M)}
    for end in (END, FULL):
        dates = [*fc, end]
        effects = []
        for a, b in ((B, H), (H, M), (B, M)):
            x, y = nav[a], nav[b]
            changes = [log_ratio(x[t] * y[s], x[s] * y[t]) for s, t in zip(dates, dates[1:])]
            total = sum(changes)
            require(abs(total - log_ratio(x[end], y[end])) < D('1e-50'), 'telescoping')
            effects.append(total)
            print(end, a, '-', b, 'USD', decimal(x[end]-y[end]), 'dlog', format(total, '.18f'))
        require(abs(effects[0] + effects[1] - effects[2]) < D('1e-50'), 'pair chain')
    shift = (nav[B][FULL] - nav[M][FULL]) - (nav[B][END] - nav[M][END])
    require(shift == Q('-540.56'), 'terminal witness')
    print('31 minus 30 B-M USD', decimal(shift), 'bp',
          format(10000 * log_ratio(nav[B][FULL]*nav[M][END], nav[B][END]*nav[M][FULL]), '.15f'))


def hashes(book, terminal):
    observed = {}
    for field in ('signals', 'submitted', 'fills', 'daily'):
        values = book[field]
        if field == 'signals':
            values = {k: v for k, v in values.items() if k <= terminal}
        elif field == 'daily':
            values = [r for r in values if r['date'] <= terminal]
        else:
            values = [r for r in values if r[0] <= terminal]
        observed[field] = sha(json.dumps(values, sort_keys=True, ensure_ascii=False).encode())
    return observed


def annual_checks(files, books, cost, annual):
    model = json.loads(files['base', CAP + 'calibration.json'])
    require(len(model['regimes']) == 3 and all(len(r['levels']) == 253 for r in model['regimes']),
            'market transitions')
    require({str(r['id']): Q(r['weight']) for r in model['regimes']} == LAW, 'market law')
    require(annual['calendar'] == dict(marks=253, origin=START, terminal=END, transitions=252), 'M04')
    require({k: Q(v) for k, v in annual['market_weights'].items()} == LAW, 'annual law')
    fees = cost['books_by_commission_bps_per_side']
    require(set(fees) == {'3', '13', '33'} and all(M not in arm for arm in fees.values()), 'grid')
    for name in (B, H):
        require(hashes(books[name], FULL) == fees['3'][name]['ledger_sha256'], '3bp control')
        for rate, pair in fees.items():
            rec = pair[name]['independent_accounting']
            require(Q(rec['fees_usd']) == Q(rec['traded_notional_usd'])*Q(int(rate), 10000), rate)
        prefix = hashes(books[name], END)
        for branch in ('nominal_prefix', 'zero_price_replacement'):
            rec = annual[branch][name]
            require(prefix == rec['ledger_sha256'] and rec['last_reconciled_date'] == END, 'prefix')
            require(Q(rec['accounting']['terminal_nav_usd']) ==
                    Q(books[name]['daily'][-2]['nav_usd']), 'prefix value')
        print('matched prefix and zero substitution', name, 'daily', prefix['daily'])
    reference = annual['nominal_prefix'][B]['ledger_sha256']
    reject('horizon', lambda: require(hashes(books[B], FULL) == reference, 'prefix mismatch'),
           'prefix mismatch')
    reject('order package', lambda: require(hashes(books['boosted_risk'], END) == reference,
                                            'ledger mismatch'), 'ledger mismatch')
    risk10 = annual['price_objective_10bp']
    for k in LAW:
        require(set(annual['books'][k]) == {B, H, 'boosted_risk'} and
                set(risk10['books'][k]) == {'boosted_risk_10bp'}, 'annual coverage')
    require(all(M not in annual[k] for k in ('nominal_prefix', 'zero_price_replacement', 'tails')),
            'unexpected M')
    print('annual Markowitz standard missing on 3/3 regimes')
    for experiment in (annual, risk10):
        for name, summary in experiment['tails'].items():
            atoms = []
            for mode, mass in LAW.items():
                obs = experiment['books'][mode][name]
                account = obs['accounting']
                require(obs['status'] == 'complete' and obs['sessions'] == 253 and
                        obs['last_reconciled_date'] == END and obs['decisions'] == 12, 'annual book')
                require(Q(account['fees_usd']) == RATE * Q(account['traded_notional_usd']), 'annual fee')
                loss = MONEY - Q(account['terminal_nav_usd'])
                require(loss == Q(obs['terminal_loss_usd']), 'annual loss')
                atoms.append((loss, mass))
            require(Q(summary['unknown_mass']) == 0, 'unknown mass')
            for level in ('19/20', '99/100'):
                var, es = tails(atoms, Q(level))
                ref = summary['var_es'][level]
                require((var, es) == (Q(ref['var_usd']), Q(ref['es_usd'])), 'tail values')
            for threshold in (10000, 25000):
                breach = sum(p for x, p in atoms if x > threshold)
                bounds = summary['exceedance'][str(threshold)]
                require(Q(bounds['lower']) == breach == Q(bounds['upper']), 'tail probability')
            print(name, 'VaR99', decimal(var), 'ES99', decimal(es), 'P(loss>25000)', breach)
            if name == B:
                # Подмена сохраняет полную массу и величину худшей потери.
                # Но равные веса меняют вероятность нарушения с 1/9 на 1/3.
                equal = sum(Q(1, 3) for x, p in atoms if x > 25000)
                require((breach, equal) == (Q(1, 9), Q(1, 3)), 'law witness')
                reject('equal mass', lambda: require(equal == breach, 'breach mismatch'),
                       'breach mismatch')


def c_series(files):
    plan = json.loads(files['base', CAP + 'protocol.json'])
    q = Q(plan['primary_access_mass'])
    require(q == Q(1, 2) and plan['families']['series'] == ['pair_12', 'pair_34'], 'series law')
    path = json.loads(gzip.decompress(files['base', CAP + 'paths.json.gz']))
    source = {str(r['mode']): r for r in path}
    require(set(source) == set(LAW) and len(path) == 3, 'C regimes')
    family = {'base': 1-q, 'pair_12': q/2, 'pair_34': q/2}
    laws = {m: {} for m in ('kelly', 'markowitz')}
    checks = 0
    for row in csv.DictReader(io.StringIO(files['t3', T3 + 'tables/books.csv'].decode())):
        if row['calendar_origin'] != FULL:
            continue
        method, regime, mask = row['method'], row['regime'], row['mask']
        market = source[regime]
        require(market['protocol_sha256'] == sha(files['base', CAP + 'protocol.json']), 'C protocol')
        require(Q(market['market']['weight']) == Q(row['regime_weight']) == LAW[regime], 'C law')
        base = market['results']['conservative/' + method + '/20'][mask]
        require(base['complete'] and base['last_mark'] == '2021-12-31' and
                Q(base['maximum_target_share']) <= Q(1, 5), 'C cap')
        require(base['trace_sha256'] == row['trace_sha256'], 'C trace')
        for k in ('orders', 'fills', 'fees_usd', 'nav_usd'):
            require(Q(base[k]) == Q(row[k]), 'C ' + k)
        v, e, r = (Q(row[k]) for k in ('nav_usd', 'equity_usd', 'R_usd'))
        require(e == Q(base['retained_equity_usd']) and Q(base['fees_usd']) == RATE * Q(row['turnover_usd']),
                'C stock/fee')
        require(v == e + r + Q(row['settled_cash_usd']) + Q(row['unsettled_sales_usd']), 'C balance')
        # T3 хранит +1%. При -1% множитель E равен 0.192 вместо 0.208.
        plain = MONEY - v
        require(plain + Q(26, 125)*e + r == Q(row['loss_after_writeoff_usd']), 'T3 upper endpoint')
        stressed = plain + Q(24, 125)*e + r
        p = LAW[regime] * family.get(mask, 0)
        require(p == Q(row['series_mass_intercept']) + q*Q(row['series_mass_q_coefficient']), 'mass')
        if p:
            laws[method][regime, mask] = (p, plain, stressed, row['key'])
        checks += 1
    k, m = laws.values()
    require(checks == 30 and k.keys() == m.keys() and len(k) == 9, 'paired C cells')
    require(all(k[i][0] == m[i][0] for i in k), 'common C weights')
    growth_gap = sum(decimal(k[i][0])*log_ratio(MONEY-k[i][1], MONEY-m[i][1]) for i in k)
    print('C series q=1/2', checks, 'matched base traces, ordinary E[dlog]', format(growth_gap, '.18f'))
    t3 = json.loads(files['t3', T3 + 'results.json'])['paired']['full']['minimum']
    require(t3['calendar'] == 'C' and t3['family'] == 'series' and Q(t3['q']) == q
            and Q(t3['error']) == Q(-1, 100), 'T3 witness')
    for index, label in ((1, 'NAV'), (2, 'T3 delta=-1%')):
        risk = {}
        for method, cells in laws.items():
            var, es = tails([(c[index], c[0]) for c in cells.values()], Q(99, 100))
            worst = max(cells.values(), key=lambda c: c[index])
            require(var == es == worst[index] and worst[0] == Q(1, 36), 'C tail')
            if index == 2:
                require(var == Q(t3[method + '_var']) and worst[3] == t3[method + '_key'], 'T3 amounts')
            risk[method] = var
        delta = risk['kelly'] - risk['markowitz']
        print(label, 'VaR99=ES99 K/M', decimal(risk['kelly']), decimal(risk['markowitz']),
              'difference', decimal(delta))
        require(delta == (Q('-230.442447') if index == 1 else Q(t3['difference'])) and
                (index == 1 or delta > 0), 'C loss definition')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', required=True)
    parser.parse_args()
    files = verified_inputs()
    with localcontext() as ctx:
        ctx.prec = 60
        paths = ('nominal_backtest', 'nominal_backtest/cost_sensitivity', 'annual_replay')
        nominal, cost, annual = [json.loads(files['base', MOP + name + '/result.json']) for name in paths]
        fc, rk = tape_checks(files, [nominal, cost, annual])
        growth(nominal['branches'], fc, rk)
        annual_checks(files, nominal['branches'], cost, annual)
        c_series(files)
    print('PASS. No common B/M annual comparison identified. No trading engine invoked.')


if __name__ == '__main__':
    main()
