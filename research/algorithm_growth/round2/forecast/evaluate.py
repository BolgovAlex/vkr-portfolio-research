"""Run the frozen H31/H34 extensions using published development artifacts."""

from argparse import ArgumentParser
from collections import Counter
from datetime import date, datetime, timezone
from decimal import Decimal
from hashlib import sha256
from itertools import islice
import gzip
import json
from math import log
from pathlib import Path
from random import Random
from statistics import mean


HERE = Path(__file__).resolve().parent
BEGIN = {
    'archive_2017_2019.json.gz': ('research/completion/m03_long_common/holding_edition.json.gz',
                                'cda3ab071d8091688673f5c8bcde7f13824492dc5e4c1a221445f121890e7fcd'),
    'archive_2020.json.gz': ('research/completion/m03_wide_development/year_end.json.gz',
                            '4e41c3fcc844ca1ac9ac143b5e748c3896e66e0490ec59b0529dacf3ae2310ab'),
    'previous_forecasts.json': ('research/algorithm_growth/preflight/forecasts/result.json',
                               '3c14f89215228b66c029375c08de23edee301aa538666f1dd5b5d11cc0a93025'),
}


def load_inputs(folder):
    out = {}
    for name, (_, expected) in BEGIN.items():
        raw = (folder / name).read_bytes()
        assert sha256(raw).hexdigest() == expected, name
        out[name] = json.loads(gzip.decompress(raw) if name.endswith('.gz') else raw)
    return out


def quantile(values, p):
    values = sorted(values)
    position = (len(values) - 1) * p
    lo = int(position)
    return values[lo] + (position - lo) * (values[min(lo + 1, len(values) - 1)] - values[lo])


def robust_by_date(rows, metric, test, reference, seed):
    books = {}
    for row in rows:
        change = row['scores'][test][metric] - row['scores'][reference][metric]
        books.setdefault(row['book'], []).append((row['date'], change))
    cloud = []
    rng = Random(seed)
    inputs = [[delta for _, delta in rows_by_date] for rows_by_date in books.values()]
    for _ in range(10_000):
        resample = []
        for series in inputs:
            n = len(series)
            blocks = [rng.randrange(n) for _ in range((n + 2) // 3)]
            values = (series[(start + offset) % n] for start in blocks for offset in range(3))
            resample.extend(islice(values, n))
        cloud.append(mean(resample))
    dates = [(day, delta) for group in books.values() for day, delta in group]
    omit = {day: mean(delta for j, (_, delta) in enumerate(dates) if i != j)
            for i, (day, _) in enumerate(dates)}
    return {
        'mean_difference_test_minus_control': mean(delta for _, delta in dates),
        'dates_test_wins': sum(delta < 0 for _, delta in dates),
        'by_book_mean_differences': {book: mean(delta for _, delta in group) for book, group in books.items()},
        'within_book_block_95_interval_descriptive': [quantile(cloud, .025), quantile(cloud, .975)],
        'leave_one_date_out_means': omit,
    }


def bucket(case, omit_issue=None):
    fills = {(day, key): (Decimal(quantity), Decimal(price))
             for day, key, quantity, price, _ in case['fills_common']}
    assert len(fills) == len(case['fills_common'])
    seen = set()
    batches = []
    refusals = Counter()
    refused_issue_counts = Counter()
    for day, submitted in case['orders_common']:
        execution = case['decisions'][day]['after_trade']['execution_session']
        assert date.fromisoformat(execution) > date.fromisoformat(day)
        batch = []
        for key, quantity, cap in submitted:
            quantity = Decimal(quantity)
            cap = Decimal(cap)
            actual, price = fills.get((execution, key), (Decimal(0), Decimal(0)))
            side = 'buy' if quantity > 0 else 'sell'
            assert quantity and quantity == quantity.to_integral_value() and cap > 0
            assert actual == actual.to_integral_value() and 0 <= actual / quantity <= 1
            if actual:
                assert (execution, key) not in seen and (price - cap) * actual <= 0
                seen.add((execution, key))
            outcome = 'no_fill' if actual == 0 else 'full' if actual == quantity else 'partial'
            refusals[outcome] += 1
            if outcome == 'no_fill':
                refused_issue_counts[key] += 1
            if key != omit_issue:
                batch.append((side, outcome))
        batches.append((date.fromisoformat(day), date.fromisoformat(execution), batch))
    assert seen == fills.keys()
    assert refusals['no_fill'] == sum(case['execution_refusals_full_trace'].values())
    return batches, dict(refusals), refused_issue_counts


def beta_by_side(current, history, decayed):
    ratios = {side: [1., 2.] for side in ('buy', 'sell')}
    for earlier, _, batch in history:
        elapsed_months = 12 * (current.year - earlier.year) + current.month - earlier.month
        assert elapsed_months > 0
        weight = 2 ** (-elapsed_months / 3) if decayed else 1.
        for side, outcome in batch:
            ratios[side][0] += weight * (outcome == 'no_fill')
            ratios[side][1] += weight
    return {side: f / n for side, (f, n) in ratios.items()}


def binary_scores(batch, probs):
    brier, log_loss = [], []
    for side, realized in batch:
        y = realized == 'no_fill'
        p = probs[side]
        brier.append((y - p) ** 2)
        log_loss.append(-log(p if y else 1 - p))
    return {'brier': mean(brier), 'log_loss': mean(log_loss)}


def refusal(old, new, omit_most_refused=False):
    rows = []
    totals = {}
    concentration = {}
    for book, case in [('2017_2019', old), ('2020', new)]:
        batches, counts, issue_counts = bucket(case)
        totals[book] = counts
        issue = min(issue_counts, key=lambda candidate: (-issue_counts[candidate], candidate))
        concentration[book] = {'highest_count_issue': issue, 'highest_count': issue_counts[issue],
                               'all_no_fill': sum(issue_counts.values()), 'unique_refused_issues': len(issue_counts)}
        if omit_most_refused:
            batches, _, _ = bucket(case, omit_issue=issue)
        for day, executed, requests in batches:
            past = [earlier for earlier in batches if earlier[1] < day and earlier[2]]
            if not requests or len(past) < 4:
                continue
            prior_probabilities = {'expanding_beta': beta_by_side(day, past, False),
                                   'recency_beta': beta_by_side(day, past, True)}
            rows.append({'book': book, 'date': day.isoformat(), 'execution_date': executed.isoformat(),
                         'prior_completed_nonempty_batches': len(past), 'orders': len(requests),
                         'no_fill': sum(outcome == 'no_fill' for _, outcome in requests),
                         'probabilities_at_signal': prior_probabilities,
                         'scores': {name: binary_scores(requests, probabilities)
                                    for name, probabilities in prior_probabilities.items()}})
    comparison = {metric: robust_by_date(rows, metric, 'recency_beta', 'expanding_beta', 3101)
                  for metric in ('brier', 'log_loss')}
    return {'archive_census_by_book': totals, 'common_scored_dates': len(rows), 'rows': rows,
            'comparisons': comparison, 'concentration': concentration,
            'most_refused_issue_dropped_before_train_and_score': omit_most_refused}


def qlike(realized, forecast):
    ratio = max(realized, 1e-10) / max(forecast, 1e-10)
    return ratio - log(ratio) - 1


def directional(previous):
    dataset = previous['directional_variance']['rows']
    marked = [r for r in dataset if r['status'] == 'marked']
    rows = []
    for row in marked:
        if 'loss' not in row:
            continue
        def label_mature_at(r):
            return datetime.fromisoformat(r['mature_at']).astimezone(timezone.utc)
        cutoff = date.fromisoformat(row['signal'])
        sources = sorted((r for r in marked if label_mature_at(r).date() < cutoff),
                         key=lambda r: (label_mature_at(r), r['signal']))[-12:]
        if len(sources) != 12:
            continue
        assert all(r['signal'] < row['signal'] and label_mature_at(r).date() < cutoff for r in sources)
        correction = min(2., max(.5, (12 + sum(r['y'] / r['ewma'] for r in sources)) / 24))
        results = {m: {'qlike': qlike(row['y'], row[m])} for m in ('ewma', 'diagonal', 'ridge')}
        assert all(abs(results[m]['qlike'] - row['loss'][m]) <= 1e-13 for m in results)
        results['calibrated_ewma'] = {'qlike': qlike(row['y'], row['ewma'] * correction)}
        rows.append({'date': row['signal'], 'book': '2017_2019' if row['book'].startswith('S01') else '2020',
                     'known_mature_training_dates': [r['signal'] for r in sources], 'scale_calibration': correction,
                     'scores': results})
    comparisons = {m: robust_by_date(rows, 'qlike', m, 'ewma', 3401)
                   for m in ('calibrated_ewma', 'diagonal', 'ridge')}
    return {'archive_diagnostic_dates': len(dataset), 'archive_marked_dates': len(marked),
            'common_scored_dates': len(rows), 'rows': rows, 'comparisons_against_ewma': comparisons}


def average_scores(rows):
    return {book: {
        'dates': len(active),
        'means': {model: {key: mean(row['scores'][model][key] for row in active)
                          for key in values} for model, values in active[0]['scores'].items()},
    } for book in ('all', '2017_2019', '2020')
        if (active := [row for row in rows if book == 'all' or row['book'] == book])}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--input-dir', type=Path, default=HERE / 'input')
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    material = load_inputs(args.input_dir)
    older = material['archive_2017_2019.json.gz']['methods']['equal']
    recent = material['archive_2020.json.gz']['pvh_cases']['2020-03-19']['methods']['equal']
    h31 = refusal(older, recent)
    h31_sensitivity = refusal(older, recent, omit_most_refused=True)
    h34 = directional(material['previous_forecasts.json'])
    for case in (h31, h31_sensitivity, h34):
        case['mean_scores_by_book'] = average_scores(case['rows'])
    protocol = (HERE / 'protocol.json').read_bytes()
    sensitivity_protocol = (HERE / 'supplemental_protocol.json').read_bytes()
    results = {'protocol': json.loads(protocol)['id'], 'protocol_sha256': sha256(protocol).hexdigest(),
               'script_sha256': sha256(Path(__file__).read_bytes()).hexdigest(), 'h31': h31, 'h34': h34,
               'h31_sensitivity': h31_sensitivity, 'sensitivity_protocol_sha256': sha256(sensitivity_protocol).hexdigest(),
               'inputs': {name: {'path': path, 'sha256': digest} for name, (path, digest) in BEGIN.items()}}
    output = HERE / 'result.json'
    if args.check:
        assert json.loads(output.read_text()) == results
    else:
        output.write_text(json.dumps(results, ensure_ascii=False, indent=2, allow_nan=False) + '\n')
    for name, case in [('h31', h31), ('h34', h34), ('h31_sensitivity', h31_sensitivity)]:
        print(name, json.dumps(case['mean_scores_by_book'], ensure_ascii=False))


if __name__ == '__main__':
    main()
