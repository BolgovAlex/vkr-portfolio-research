"""Verify checkpoint identity, account totals and weighted quantiles independently."""

from argparse import ArgumentParser
from fractions import Fraction
import gzip
from hashlib import sha256
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
BALANCES = ('settled_cash_usd', 'unsettled_sales_usd', 'dividend_receivables_usd', 'marked_positions_usd')


def verify(checkpoints, summary_path=None):
    frozen = (HERE / 'protocol.json').read_bytes()
    plan = json.loads(frozen)
    if summary_path is None:
        summary_path = HERE / 'primary_summary.json'
    summary = json.loads(summary_path.read_bytes())
    if 'primary' not in summary:
        primary_bytes = (HERE / 'primary_summary.json').read_bytes()
        assert sha256(primary_bytes).hexdigest() == summary['primary_summary_sha256']
        primary = json.loads(primary_bytes)
        assert primary['receipt'] == summary['receipt']
        summary['primary'] = primary['primary']
    assert summary['receipt']['protocol_sha256'] == sha256(frozen).hexdigest()
    prefix = json.loads((checkpoints / 'native_prefix.json').read_bytes())
    assert prefix['receipt'] == summary['receipt']
    assert prefix['first_signal_matches_original_design_factors_digest_and_targets']
    assert prefix['both_forecasts_match_frozen_orders_fills_nav']
    assert prefix['price_shock']['preserves_past_orders_and_nav'] and prefix['price_shock']['eliminated_original_purchase']
    assert prefix['access_shock']['earlier_marks_and_orders_preserved'] and prefix['access_shock']['fill_removed']
    cases = {}
    comparisons = {'primary': summary['primary'], **summary.get('sensitivity', {})}

    for label, law in comparisons.items():
        mass = Fraction(plan['optional_access']['total_family_weight'])
        access_weights = {'published': Fraction(1)} if label == 'primary' else {
            'published': 1 - mass, f'{label}_0': mass / 2, f'{label}_1': mass / 2,
        }
        expected = {(regime, access): Fraction(weight) * access_weight
                    for regime, weight in plan['market_weights'].items() for access, access_weight in access_weights.items()}
        for role, arm in law['arms'].items():
            reported = {(row['regime'], row['access']): Fraction(row['weight']) for row in arm['cases']}
            assert reported == expected and len(reported) == len(arm['cases']), (label, role)
            points = []
            for row in arm['cases']:
                case = (row['regime'], row['access'], role)
                path = checkpoints / f'regime_{case[0]}-{case[1]}-{case[2]}.json.gz'
                if row['checkpoint_sha256'] is None:
                    assert row['loss_usd'] is None and not path.exists(), case
                    continue
                data = path.read_bytes()
                assert sha256(data).hexdigest() == row['checkpoint_sha256'], case
                if case not in cases:
                    stored = json.loads(gzip.decompress(data))
                    assert stored['receipt'] == summary['receipt'] and stored['status'] in ('complete', 'incomplete'), case
                    assert (stored['regime'], stored['access'], stored['forecast']) == case
                    account = stored['ledger']
                    marks = account['daily_common']
                    dates = [mark['date'] for mark in marks]
                    assert dates[0] == plan['origin'] and dates == sorted(set(dates)), case
                    assert len(dates) <= plan['sessions'] + 1 and len(account['decisions']) <= plan['decisions'], case
                    assert Fraction(account['accounting_full_own_trace']['maximum_nav_error_usd']) == 0, case
                    for mark in marks:
                        assert sum(Fraction(mark[k]) for k in BALANCES) == Fraction(mark['nav_usd']), (case, mark['date'])
                    assert not stored['rank_invariance']['rank_changes'] and not stored['rank_invariance']['forecast_value_changes']
                    start, end = [Fraction(marks[i]['nav_usd']) for i in (0, -1)]
                    assert start == Fraction(plan['initial_capital_usd'])
                    if stored['status'] == 'complete':
                        assert len(dates) == plan['sessions'] + 1 and dates[-1] == plan['terminal'], case
                        assert len(account['decisions']) == plan['decisions'], case
                        assert start - end == Fraction(stored['terminal_loss_usd']) == Fraction(row['loss_usd'])
                    else:
                        assert len(dates) < plan['sessions'] + 1 and dates[-1] < plan['terminal'], case
                        assert stored['terminal_loss_usd'] is None and row['loss_usd'] is None and account['stop'], case
                    cases[case] = {'status': stored['status'], 'loss': row['loss_usd'], 'last_nav_usd': str(end),
                                   'marks': len(dates), 'stop': account['stop'], 'runtime_seconds': stored['runtime_seconds'],
                                   'draws': {day: audit['selection_draws_sha256'] for day, audit in account['decisions'].items()}}
                assert row['loss_usd'] == cases[case]['loss']
                if row['loss_usd'] is not None:
                    points.append((Fraction(row['loss_usd']), Fraction(row['weight'])))
            assert sum(Fraction(row['weight']) for row in arm['cases']) == 1, (label, role)
            mass = sum((weight for _, weight in points), Fraction(0))
            assert mass == Fraction(arm['complete_mass']) and 1 - mass == Fraction(arm['unresolved_mass']), (label, role)
            if mass < 1:
                assert label != 'primary' and not arm['tail'], (label, role)
                continue
            for level in plan['tail_levels']:
                alpha = Fraction(level)
                var = min(x for x, _ in points if sum(w for y, w in points if y <= x) >= alpha)
                es = var + sum(w * max(x - var, 0) for x, w in points) / (1 - alpha)
                reported = arm['tail'][level]
                assert (Fraction(reported['VaR_usd']), Fraction(reported['ES_usd'])) == (var, es), (label, role, level)
        control, challenger = (law['arms'][role]['tail'] for role in plan['forecast_roles'])
        assert set(law['candidate_minus_control']) == control.keys() & challenger.keys()
        for level in law['candidate_minus_control']:
            for metric, before in control[level].items():
                assert Fraction(law['candidate_minus_control'][level][metric]) == Fraction(challenger[level][metric]) - Fraction(before)
    first = plan['forecast_roles'][0]
    for (regime, _access, _role), row in cases.items():
        baseline = cases[(regime, 'published', first)]['draws']
        for day in row['draws'].keys() & baseline.keys():
            assert row['draws'][day] == baseline[day]
    return {'verified_laws': list(comparisons), 'complete_accounts': sum(x['status'] == 'complete' for x in cases.values()),
            'incomplete_accounts': sum(x['status'] == 'incomplete' for x in cases.values()),
            'independent_nav_marks': sum(x['marks'] for x in cases.values()),
            'summary_sha256': sha256(summary_path.read_bytes()).hexdigest(),
            'same_risk_draws_by_regime_access_and_signal': True,
            'native_price_access_prefix_verified': True,
            'maximum_independent_nav_error_usd': '0',
            'accounts': {'/'.join(key): {k: v for k, v in value.items() if k != 'draws'} for key, value in cases.items()}}


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('checkpoints', nargs='?', default=HERE / 'checkpoints_certified', type=Path)
    parser.add_argument('--summary', type=Path, default=HERE / 'primary_summary.json')
    args = parser.parse_args()
    print(json.dumps(verify(args.checkpoints, args.summary), indent=2))
