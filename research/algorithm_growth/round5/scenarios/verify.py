"""Independently recover H52 loss envelopes and decisions from the archived signals."""

from argparse import ArgumentParser
from decimal import Decimal as D, localcontext
from hashlib import sha256
import gzip
import json
from pathlib import Path

import numpy as np
from scipy.stats import binom
from threadpoolctl import threadpool_limits

from run import HERE, PATHS, WORK, read_inputs, released, select_donors


STRESS = {'centered_7': (7, 1.), 'centered_21': (21, 1.),
          'centered_63': (63, 1.), 'downside_21': (21, 1.2)}
CHECKS = {'conservative': (.99, .10), 'moderate': (.95, .25)}
RATIOS = ('0.00', '0.25', '0.50', '0.75', '1.00')


def returns(history, width, seed, expected):
    factors = history[width:] / history[:-width]
    average = factors.mean(axis=0)
    factors *= .5 * (1 + average.mean() / average)
    indices = np.random.default_rng(seed).integers(0, len(factors), size=(2048, 252 // width))
    assert sha256(indices.astype('<i8', copy=False).tobytes()).hexdigest() == expected
    return np.vstack([np.prod(factors[batch], axis=1) - 1. for batch in np.array_split(indices, 16)])


def measure(loss, level, cap):
    ordered = np.sort(loss)
    n = len(ordered)
    k = int(np.ceil(n * level))
    upper_index = int(binom.ppf(.95, n, level))
    es = (np.sum(ordered[k:]) + ordered[k-1]*(k - n*level)) / (n*(1-level))
    return (ordered[k-1], es, ordered[upper_index],
            bool(es <= cap and ordered[upper_index] <= cap))


def check_stats(loss, expected, level, cap):
    risk = measure(loss, level, cap)
    np.testing.assert_allclose(risk[:3], [expected[key] for key in ('var', 'es', 'upper_var_95')],
                               rtol=0., atol=4e-14)
    assert risk[3] == expected['passes']


def reconstruct(names, marks, snapshot, dispatch, scenario):
    held, orders, nav, cash = snapshot
    lookup = {issue: idx for idx, issue in enumerate(names)}
    loss_base = np.zeros(len(scenario))
    for issue, shares in held.items():
        loss_base -= scenario[:, lookup[issue]] * float(shares * marks[issue] / nav)
    scale = D('0.0003')
    increments = []
    for issue, qty, limit in orders:
        per_share = (limit - marks[issue]) * (1 if qty > 0 else -1) + limit * scale
        delta = scenario[:, lookup[issue]] * float(marks[issue] / nav)
        if qty > 0:
            delta = -delta
        inc = np.maximum(float(per_share / nav) + delta, 0.)
        increments.append((issue, qty, limit, inc))
    results = {'held_only': loss_base}
    for ratio in RATIOS:
        row = dispatch[ratio]
        used = D(0)
        path = loss_base.copy()
        chosen = row['orders_whole_lots']
        for issue, original, price, inc in increments:
            shares = D(chosen.get(issue, 0))
            assert shares == original if original < 0 else 0 <= shares <= original
            if shares > 0:
                used += shares * price * (1 + scale)
            path += inc * abs(float(shares))
        assert used <= cash and D(row['buy_reservation_at_limits_usd']) == used
        results[ratio] = path
    return results


def run(args):
    paths = {key: released(args.repository, args.inputs, value) for key, value in PATHS.items()}
    paths['archive'] = released(args.market_root, args.inputs, PATHS['archive'])
    paths['halts'] = released(args.market_root, args.inputs, PATHS['halts'])
    data, eligible, calendar, panel, excluded = read_inputs(paths)
    full = json.loads(gzip.decompress((HERE/'result.json.gz').read_bytes()))
    saved = {(row['signal'], row['method']): row for row in full['packets']}
    total = 0
    for signal, accounts in data.items():
        names, marks, history, roster = select_donors(eligible, calendar, panel, signal)
        assert full['rosters'][signal] == roster
        for data_split in ('design', 'validation'):
            split = full[f'{data_split}_draws'][signal]
            for law, (width, amplification) in STRESS.items():
                actual = returns(history, width, split[law]['seed'], split[law]['indices_sha256'])
                if amplification != 1.:
                    actual = np.maximum(-1., np.where(actual < 0., amplification*actual, actual))
                for method, snap in accounts.items():
                    row = saved[(signal, method)]
                    if row['status'] != 'scored':
                        continue
                    measures = reconstruct(names, marks, snap, row['dispatch'], actual)
                    for profile, (level, cap) in CHECKS.items():
                        for ratio, loss in measures.items():
                            check_stats(loss, row[data_split][profile][law][ratio], level, cap)
                            total += 1
        for method, snap in accounts.items():
            row = saved[(signal, method)]
            if row['status'] != 'scored':
                continue
            for profile in CHECKS:
                scores = row['design'][profile]
                joint = tuple(r for r in RATIOS if all(values[r]['passes'] for values in scores.values()))
                one = tuple(r for r in RATIOS if scores['centered_21'][r]['passes'])
                assert row['selected'][profile] == {
                    'joint': joint[-1] if joint else None, 'centered_21': one[-1] if one else None,
                }
    assert total == sum(row['status'] == 'scored' for row in full['packets']) * 2 * 4 * 2 * 6
    return total


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--repository', type=Path, default=WORK/'archive_root')
    parser.add_argument('--market-root', type=Path, default=WORK/'archive_root')
    parser.add_argument('--inputs', type=Path, default=WORK/'hyp_risk/inputs')
    args = parser.parse_args()
    with threadpool_limits(limits=1), localcontext() as money:
        money.prec = 40
        count = run(args)
    print(f'H52 independently confirmed {count} envelope scores and both decision rules.')
