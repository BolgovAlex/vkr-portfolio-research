"""Точный пересчет итогового риска по общей конечной выборке М05."""

from argparse import ArgumentParser
from collections import Counter
from fractions import Fraction as Q
import gzip
from hashlib import sha256
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
PLAN = HERE / 'protocol.json'


def study_spec(transfer_path=None, origin=None):
    source = PLAN.read_bytes()
    plan = json.loads(source)
    source_hash = sha256(source).hexdigest()
    if transfer_path is None:
        if origin is not None:
            raise ValueError('Новый календарь требует зафиксированного протокола переноса')
        return plan, source_hash
    raw_transfer = transfer_path.read_bytes()
    transfer = json.loads(raw_transfer)
    if transfer['base_protocol_sha256'] != source_hash or origin not in transfer['calendars']:
        raise ValueError('Календарь или базовая постановка отличаются от замороженной версии')
    calendar = transfer['calendars'][origin]
    plan = {**plan, 'id': transfer['id'], 'origin': origin, 'terminal': calendar['terminal'],
            'scheduled_decisions': calendar['scheduled_decisions'],
            'profiles': {name: plan['profiles'][name] for name in transfer['profiles']}}
    return plan, sha256(source + b'\0' + raw_transfer + b'\0' + origin.encode()).hexdigest()


def check_support(reports, plan, study_sha=None):
    first = reports[0]
    study_sha = study_sha or sha256(PLAN.read_bytes()).hexdigest()
    names = {f'{profile}/{method}/{cap}' for profile in plan['profiles'] for method in plan['methods']
             for cap in plan['ceiling_percent']}
    assert [r['mode'] for r in reports] == plan['regimes']
    assert [Q(r['market']['weight']) for r in reports] == [Q(1, 9), Q(4, 9), Q(4, 9)]
    fixed = ('scheduled_exec', 'initial_trade_keys', 'common_issue_count', 'common_issue_ids_sha256',
             'masks', 'source_sha256')
    decisions = plan.get('scheduled_decisions', 12)
    for r in reports:
        assert r['protocol_sha256'] == study_sha and r['prefix_checks'] == 10 * len(names)
        assert all(r[key] == first[key] for key in fixed)
        assert r['results'].keys() == names
        for key, cases in r['results'].items():
            assert cases.keys() == plan['access'].keys()
            opening_hash = first['results'][key]['base']['first_orders_sha256']
            cap = Q(int(key.split('/')[-1]), 100)
            for book in cases.values():
                assert book['first_orders_sha256'] == opening_hash
                assert Q(book['maximum_target_share']) <= cap
                assert book['complete'] == (book['stop'] is None and book['marks'] == 253)
                if book['complete']:
                    assert book['last_mark'] == plan['terminal'] and book['signals'] == decisions
                    assert Q(book['loss_usd']) == plan['initial_usd'] - Q(book['nav_usd'])
    assert len(first['scheduled_exec']) == decisions and first['common_issue_count'] > 0
    days = list(first['scheduled_exec'].values())
    assert days == sorted(set(days))
    assert all(plan['origin'] <= signal < execution <= plan['terminal']
               for signal, execution in first['scheduled_exec'].items())
    chosen = [days[i - 1] for i in plan['execution_ordinals']]
    assert first['masks']['base'] == {'dates': [], 'keys': 0}
    for family, cases in plan['families'].items():
        count = Counter()
        for case in cases:
            indices = plan['access'][case]
            assert len(indices) == 2 and (indices[1] == indices[0] + 1) == (family == 'series')
            count.update(indices)
            assert first['masks'][case]['dates'] == [chosen[i - 1] for i in indices]
            assert first['masks'][case]['keys'] == 2 * first['common_issue_count']
        assert count == Counter({i: 1 for i in range(1, 5)})
    return {key: first[key] for key in fixed}


def law_for(reports, key, family, access_mass):
    cases = {'base': 1 - access_mass, **{case: access_mass / 2 for case in family}}
    weights = [(r['results'][key][case], Q(r['market']['weight']) * weight)
               for r in reports for case, weight in cases.items() if weight]
    assert sum(weight for _, weight in weights) == 1
    return weights


def tail(losses, confidence):
    tail_mass = 1 - confidence
    remaining = tail_mass
    weighted = Q(0)
    cumulative = Q(0)
    var = None
    for loss, weight in sorted(losses):
        cumulative += weight
        if var is None and cumulative >= confidence:
            var = loss
        retained = min(weight, max(Q(0), cumulative - confidence))
        weighted += retained * loss
        remaining -= retained
    assert var is not None and remaining == 0
    return var, weighted / tail_mass


def metrics(law, haircut, limit, confidence):
    losses = []
    incomplete, price_only_crossing, before_haircut, expected_equity = (Q(0),) * 4
    for book, mass in law:
        if not book['complete']:
            incomplete += mass
            continue
        equity = Q(book['retained_equity_usd'])
        assert equity >= 0
        base = Q(book['loss_usd'])
        loss = base + haircut * equity
        expected_equity += equity * mass
        losses.append((loss, mass))
        if base <= limit < loss:
            price_only_crossing += mass
        if base > limit:
            before_haircut += mass
    p = sum((weight for loss, weight in losses if loss > limit), Q(0))
    assert p == before_haircut + price_only_crossing
    result = {'breach_lower': str(p), 'breach_upper': str(p + incomplete),
              'unknown_mass': str(incomplete), 'cross_only_after_haircut': str(price_only_crossing),
              'passes': not incomplete and p <= 1 - confidence}
    if incomplete:
        return result
    var, es = tail(losses, confidence)
    assert (var <= limit) == result['passes']
    result.update({
        'var_usd': str(var), 'es_usd': str(es), 'worst_usd': str(max(loss for loss, _ in losses)),
        'mean_loss_usd': str(sum(loss * weight for loss, weight in losses)),
        'mean_added_terminal_loss_usd': str(haircut * expected_equity),
        'mean_daily_realized_share': str(round(sum(Q(b['average_realized_share']) * w for b, w in law), 12)),
        'max_daily_realized_share': str(round(max(Q(b['maximum_realized_share']) for b, _ in law), 12)),
        'mean_terminal_share': str(round(sum(Q(b['terminal_realized_share']) * w for b, w in law), 12)),
    })
    return result


def compare(series, separated):
    fields = ('mean_loss_usd', 'breach_lower', 'var_usd')
    return {field: str(Q(series[field]) - Q(separated[field])) for field in fields
            if not Q(series['unknown_mass']) and not Q(separated['unknown_mass'])}


def evaluate(reports, archive_hash, plan, study_sha=None):
    common = check_support(reports, plan, study_sha)
    results, effects = {}, {}
    haircuts = [Q(h) for h in plan['terminal_equity_haircuts']]
    weights = [Q(w) for w in plan['access_mass']]
    settings = {'base': ((), Q(0)), **{f'{family}/{w}': (cases, w)
                for family, cases in plan['families'].items() for w in weights if w}}
    for profile, criteria in plan['profiles'].items():
        limit, level = Q(criteria['loss_limit_usd']), Q(criteria['confidence'])
        for method in plan['methods']:
            name = f'{profile}/{method}'
            results[name], effects[name] = {}, {}
            for label, (family, mass) in settings.items():
                for haircut in haircuts:
                    rows = {str(cap): metrics(law_for(reports, f'{name}/{cap}', family, mass), haircut, limit, level)
                            for cap in plan['ceiling_percent']}
                    passing = [cap for cap in plan['ceiling_percent'] if rows[str(cap)]['passes']]
                    results[name][f'{label}/h={haircut}'] = {'selected_cap_pct': max(passing, default=None),
                                                           'passing_cap_pct': passing, 'grid': rows}
            primary = Q(plan['primary_access_mass'])
            for haircut in haircuts:
                a = results[name][f'series/{primary}/h={haircut}']['grid']
                b = results[name][f'separated/{primary}/h={haircut}']['grid']
                effects[name][f'h={haircut}'] = {cap: compare(a[cap], b[cap]) for cap in a}
    return {'paths_sha256': archive_hash, 'common': common,
            'prefix_checks': sum(r['prefix_checks'] for r in reports),
            'accounts': sum(len(cases) for r in reports for cases in r['results'].values()),
            'incomplete_accounts': sum(not b['complete'] for r in reports for cases in r['results'].values()
                                       for b in cases.values()),
            'market_modes': [r['market'] for r in reports], 'results': results,
            'primary_series_minus_separated': effects}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--assemble', type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    plan = json.loads(PLAN.read_text())
    path = HERE / 'paths.json.gz'
    if args.assemble:
        reports = [json.loads((args.assemble / f'regime-{n}.json').read_text()) for n in plan['regimes']]
        check_support(reports, plan)
        path.write_bytes(gzip.compress((json.dumps(reports, separators=(',', ':'), ensure_ascii=False) + '\n').encode(), mtime=0))
    encoded = path.read_bytes()
    calculated = evaluate(json.loads(gzip.decompress(encoded)), sha256(encoded).hexdigest(), plan)
    if args.check:
        if calculated != json.loads((HERE / 'evidence.json').read_text()):
            raise SystemExit('Сохраненные результаты не совпали')
        summary = {'accounts': calculated['accounts'], 'incomplete': calculated['incomplete_accounts'],
                   'prefix_checks': calculated['prefix_checks']}
        print('Годовые сценарии и допуск воспроизведены', summary)
    else:
        print(json.dumps(calculated, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    main()
