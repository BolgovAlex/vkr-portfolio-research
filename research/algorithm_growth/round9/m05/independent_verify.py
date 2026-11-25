"""Independent rational audit of round-nine archived strategy traces and finite tails."""

from argparse import ArgumentParser
from collections import Counter
from fractions import Fraction as Q
import csv
import gzip
from hashlib import sha256
import json
from math import ceil
from pathlib import Path


ROOT = Path('research/algorithm_growth/round9/m05')
ROUND8 = ROOT.parent.parent / 'round8/m05'
MODERATE = Path('research/completion/m03_wide_development/year_end.json.gz')
STRICT = Path('research/completion/m05_moving_roster_strict/result.json.gz')
REFERENCE_DATE = '2020-03-19'
TOTAL = ['settled_cash_usd', 'unsettled_sales_usd', 'dividend_receivables_usd', 'marked_positions_usd']


def archive(path):
    with gzip.open(path, 'rt') as stream:
        return json.load(stream)


def q(value):
    return Q(str(value))


def ledger_checks(trace, paths, cap, initial, fee):
    dated = [row['date'] for row in trace['daily_common']]
    assert dated == paths[:len(dated)]
    index = dict(zip(paths[:-1], paths[1:], strict=True))
    peak = Q(0)
    worst = Q(0)
    lowest = initial
    for row in trace['daily_common']:
        nav = q(row['nav_usd'])
        assert all(q(row[name]) >= 0 for name in TOTAL)
        assert nav == sum((q(row[key]) for key in TOTAL), Q(0))
        peak = max(peak, nav)
        draw = (peak - nav) / peak
        assert abs(draw - q(row['drawdown'])) < Q(1, 10**37)
        worst = max(worst, draw)
        lowest = min(lowest, nav)
    cumulative_fees = Q(0)
    batches = {}
    for day, orders in trace['orders_common']:
        for issue, quantity, limit in orders:
            key = index[day], issue
            assert key not in batches
            batches[key] = q(quantity), q(limit)
    filled = set()
    for day, issue, size, price, commission in trace['fills_common']:
        key = day, issue
        assert key not in filled
        filled.add(key)
        qty, limit = batches[key]
        assert qty == q(size) and qty.denominator == 1
        assert (q(price) - limit) * qty <= 0 and q(price) > 0
        assert q(commission) == abs(qty) * q(price) * fee
        cumulative_fees += q(commission)
    assert cumulative_fees == q(trace['fees_on_common_dates_usd'])
    assert all(q(row['submitted_fraction']) <= cap for row in trace['decisions'].values())
    return {'marks': len(dated), 'fills': len(filled), 'orders': len(batches), 'fee_usd': str(cumulative_fees),
            'terminal_loss': initial - q(trace['daily_common'][-1]['nav_usd']),
            'floor_loss': initial - lowest, 'max_drawdown': worst}


def find_first_difference(a, b):
    if len(a) != len(b):
        return {'length': [len(a), len(b)]}
    for index, (old, new) in enumerate(zip(a, b, strict=True)):
        if old != new:
            return {'index': index, 'old': old, 'new': new}
    return None


def exact_tail(losses, alpha):
    assert losses and all(obs is not None for obs in losses)
    sorted_losses = sorted(losses)
    rank = ceil(alpha * len(losses))
    var = sorted_losses[rank - 1]
    es = var + sum((max(Q(0), obs - var) for obs in sorted_losses), Q(0)) / (len(losses) * (1 - alpha))
    return {'var_usd': str(var), 'es_usd': str(es)}


def upper_rank(size, alpha, confidence=Q(95, 100)):
    probability = (1 - alpha) ** size
    cdf = probability
    for k in range(size + 1):
        if cdf >= confidence:
            return k + 1
        probability *= Q(size - k, k + 1) * alpha / (1 - alpha)
        cdf += probability
    raise AssertionError('Binomial CDF failed to reach confidence')


def cohorts(plan, outcomes):
    import numpy as np

    atoms = [(donor, arm) for donor in plan['donors'] for arm in plan['paths']]
    selection, validation = plan['selection'], plan['validation']
    assert len(atoms) == 6 and selection['seed'] != validation['seed']
    drawn = {key: np.random.default_rng(sample['seed']).integers(0, len(atoms), sample['draws']).tolist()
             for key, sample in (('selection', selection), ('validation', validation))}
    fingerprint = lambda items: sha256(json.dumps(items, separators=(',', ':')).encode('ascii')).hexdigest()
    assert drawn['selection'] != drawn['validation']
    counts = {key: dict(sorted(Counter(ids).items())) for key, ids in drawn.items()}
    compared = {}
    for profile in plan['profiles']:
        alpha, limit = (q('.95'), q('25000')) if profile == 'moderate' else (q('.99'), q('10000'))
        rank = upper_rank(validation['draws'], alpha)
        for method in plan['methods']:
            stages = {}
            chosen = None
            for cap in sorted(plan['caps'], reverse=True):
                population = [outcomes[donor, arm, str(cap), profile, method] for donor, arm in atoms]
                sample = [population[i] for i in drawn['selection']]
                favorable = False
                result = {'incomplete_draws': sample.count(None)}
                if None not in sample:
                    result.update(exact_tail(sample, alpha))
                    favorable = q(result['var_usd']) <= limit
                result['passed_selection'] = favorable
                stages[str(cap)] = result
                if favorable and chosen is None:
                    chosen = cap
            checked = None
            if chosen is not None:
                population = [outcomes[donor, arm, str(chosen), profile, method] for donor, arm in atoms]
                sample = [population[i] for i in drawn['validation']]
                checked = {'incomplete_draws': sample.count(None), 'upper_order_rank': rank}
                if None not in sample:
                    checked.update(exact_tail(sample, alpha))
                    upper = sorted(sample)[rank - 1] if rank <= len(sample) else None
                    checked['upper_one_sided_usd'] = None if upper is None else str(upper)
                    checked['passed_validation'] = upper is not None and upper <= limit
                else:
                    checked['passed_validation'] = False
            compared[f'{profile}/{method}'] = {'chosen_cap': chosen, 'selection': stages, 'validation': checked,
                                                'annual_loss_limit_usd': str(limit)}
    return {'atoms': atoms, 'sample_index_sha256': {key: fingerprint(ids) for key, ids in drawn.items()},
            'sample_counts': counts, 'methods': compared}


def compare_report(summary, report_path):
    published = json.loads(report_path.read_text())
    checked = summary['seeded_selection_and_validation']
    assert published['atoms_in_index_order'] == [list(row) for row in checked['atoms']]
    for part, draws in published['draws'].items():
        packed = json.dumps(draws, separators=(',', ':')).encode('ascii')
        assert sha256(packed).hexdigest() == checked['sample_index_sha256'][part]
        assert published['draw_counts'][part] == {str(index): n for index, n in checked['sample_counts'][part].items()}
    tolerance = Q(1, 10**8)
    comparisons = 0

    def compare_tail(release, audit):
        nonlocal comparisons
        assert release['incomplete'] == audit.get('incomplete_draws', audit.get('incomplete_paths', 0))
        if release['incomplete']:
            assert 'var_usd' not in audit
            return
        assert abs(q(release['empirical_var']) - q(audit['var_usd'])) < tolerance
        assert abs(q(release['expected_shortfall']) - q(audit['es_usd'])) < tolerance
        comparisons += 2

    for method, check in checked['methods'].items():
        from_file = published['results'][method]
        assert from_file['selected_cap'] == check['chosen_cap']
        for cap, selection in check['selection'].items():
            release_selection = from_file['selection'][cap]
            compare_tail(release_selection, selection)
            assert bool(release_selection.get('point_limit_met')) == selection['passed_selection']
            compare_tail(from_file['exact_equal_atom_law'][cap], summary['tails'][f'{method}/{cap}'])
        assert (check['validation'] is None) == (from_file['independent_validation'] is None)
        if check['validation'] is not None:
            compare_tail(from_file['independent_validation'], check['validation'])
            actual = from_file['independent_validation']
            expected = check['validation']
            if expected.get('upper_one_sided_usd') is not None:
                assert abs(q(actual['quantile_upper_one_sided']) - q(expected['upper_one_sided_usd'])) < tolerance
                comparisons += 1
            assert bool(actual.get('upper_limit_met')) == expected['passed_validation']
    summary['published_summary_independent_numeric_comparisons'] = comparisons


def verify(origins, report_path=None):
    plan = json.loads((ROOT / 'protocol.json').read_text())
    with Path('data/long_history/market/sessions.csv').open(newline='') as f:
        calendar = [row['date'] for row in csv.DictReader(f)]
    initial, fees = Q(100000), Q(3, 10000)
    exact, windows, outcomes = {}, {}, {}
    cause_effect = {}
    references_2020 = {'moderate': archive(MODERATE)['pvh_cases'][REFERENCE_DATE]['methods'],
                       'conservative': archive(STRICT)['traces']['control']}
    for origin in origins:
        window = archive(ROOT / f'{origin}.json.gz')
        close = window['end_close']
        sequence = [day for day in calendar if origin <= day <= close]
        assert len(sequence) == 253
        windows[origin] = sequence[1:]
        per_book = window['outcomes']
        assert len(per_book) == len(plan['paths']) * len(plan['caps']) * len(plan['profiles']) * len(plan['methods'])
        if origin == '2019-12-31':
            references = references_2020
        else:
            references = {profile: {m: row['trace'] for m, row in archive(
                ROUND8 / f'{profile}_{REFERENCE_DATE}.json.gz')['branches'].items()} for profile in plan['profiles']}
        replays, mismatches = {}, {}
        stopped = []
        for book, row in per_book.items():
            arm, cap, profile, method = book.split('/')
            trace = row['trace']
            metrics = ledger_checks(trace, sequence, q(cap), initial, fees)
            assert metrics['marks'] == row['reconciled_marks']
            assert abs(metrics['max_drawdown'] - q(row['maximum_drawdown'])) < Q(1, 10**37)
            assert row['complete'] == (trace['stop'] is None and metrics['marks'] == 253)
            assert abs(metrics['terminal_loss'] - q(row['terminal_loss_usd'])) < Q(1, 10**20) if row['complete'] else row['terminal_loss_usd'] is None
            assert abs(metrics['floor_loss'] - q(row['loss_from_origin_usd'])) < Q(1, 10**20) if row['complete'] else row['loss_from_origin_usd'] is None
            if not row['complete']:
                stopped.append({'path': book, 'stop': trace['stop'], 'last_mark': row['last_mark']})
            if arm != 'archive':
                base = per_book[f'archive/{cap}/{profile}/{method}']['trace']
                cutoff = window['affected_execution']
                for field in ('daily_common', 'orders_common', 'fills_common'):
                    assert [x for x in base[field] if (x['date'] if isinstance(x, dict) else x[0]) < cutoff] == [
                        x for x in trace[field] if (x['date'] if isinstance(x, dict) else x[0]) < cutoff]
                for decision, values in base['decisions'].items():
                    if decision < cutoff:
                        public = lambda row: {key: value for key, value in row.items() if key != 'after_trade'}
                        assert public(values) == public(trace['decisions'][decision])
                cause_effect[origin + '/' + book] = {'first_allowed_difference': cutoff}
            if arm == 'gap_and_interruption':
                assert window['affected_execution'] not in {r[0] for r in trace['fills_common']}
            if arm == 'archive' and q(cap) == 1:
                reference = references[profile][method]
                for field in ('daily_common', 'orders_common', 'fills_common'):
                    main = [r for r in reference[field] if (r['date'] if isinstance(r, dict) else r[0]) <= close]
                    found = find_first_difference(main, trace[field])
                    if found:
                        mismatches.setdefault(book, {})[field] = found
            replays[book] = {key: str(value) for key, value in metrics.items()}
            outcomes[origin, arm, cap, profile, method] = q(row['terminal_loss_usd']) if row['complete'] else None
        exact[origin] = {'parity_differences': mismatches, 'book_count': len(replays),
                         'daily_marks': sum(int(m['marks']) for m in replays.values()),
                         'fills': sum(int(m['fills']) for m in replays.values()),
                         'orders': sum(int(m['orders']) for m in replays.values()), 'incomplete': stopped}
    summary = {'verified': exact, 'tails': {}, 'causal_prefix_checks': len(cause_effect),
               'conditional_overlap': len(set.intersection(*map(set, windows.values())))}
    for profile in plan['profiles']:
        alpha = q('.95' if profile == 'moderate' else '.99')
        for method in plan['methods']:
            for cap in plan['caps']:
                pairs = [loss for (_donor, _arm, a, b, c), loss in outcomes.items()
                         if (a, b, c) == (str(cap), profile, method)]
                key = f'{profile}/{method}/{cap}'
                summary['tails'][key] = exact_tail(pairs, alpha) if None not in pairs else {'incomplete_paths': pairs.count(None)}
    if set(origins) == set(plan['donors']):
        summary['seeded_selection_and_validation'] = cohorts(plan, outcomes)
        if report_path is not None:
            compare_report(summary, report_path)
    print(json.dumps(summary, indent=2, ensure_ascii=False))


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('origins', nargs='+')
    parser.add_argument('--report', type=Path)
    opts = parser.parse_args()
    verify(opts.origins, opts.report)


if __name__ == '__main__':
    main()
