"""Independently reconstruct path commitments, terminal tails and confidence ranks."""

import argparse
from gzip import decompress
from hashlib import sha256
import json
from math import ceil, comb, isclose
from pathlib import Path

import numpy as np

from tools.stage_close.s03 import ROOT


BASE = ROOT / 'research/completion'
SCALE = BASE / 'm05_policy_year_scale'
METHODS = ('cash', 'equal', 'kelly', 'markowitz', 'markowitz_quarterly')
PROFILES = {'moderate': (.95, 25_000.), 'conservative': (.99, 10_000.)}


def read(path):
    return json.loads(path.read_text())


def load_archive(summary):
    paths = []
    for receipt in summary['raw_archives']:
        data = (SCALE / receipt['path']).read_bytes()
        assert len(data) == receipt['bytes'] and sha256(data).hexdigest() == receipt['sha256']
        paths.extend(json.loads(decompress(data)))
    return paths


def order_statistics(values, alpha):
    ordered = np.array(sorted(values))
    n = len(ordered)
    rank = ceil(n * alpha)
    tail = n * (1 - alpha)
    quantile = float(ordered[rank - 1])
    tail_mean = float((ordered[rank:].sum() + (tail - (n - rank)) * quantile) / tail)
    probabilities = [comb(n, k) * alpha**k * (1 - alpha)**(n - k) for k in range(n + 1)]
    cumulative = np.cumsum(probabilities)

    def upper(coverage):
        qualifying = np.flatnonzero(cumulative[:-1] >= coverage)
        return float(ordered[qualifying[0]]) if len(qualifying) else '+infinity'

    low = int(np.flatnonzero(cumulative >= .025)[0])
    lower = float(ordered[low - 1]) if low else '-infinity'
    return quantile, tail_mean, lower, upper(.975), upper(.95)


def paired_es_samples(values, indices, alpha):
    samples = np.sort(np.asarray(values)[indices], axis=1)
    n = len(values)
    rank = ceil(alpha * n)
    mass = n * (1 - alpha)
    return (samples[:, rank:].sum(axis=1) + (mass - (n - rank)) * samples[:, rank - 1]) / mass


def audit_count(count, width):
    manifest = read(SCALE / f'width_{width}_n{count}.json')
    paths = load_archive(manifest)
    plan = read(SCALE / 'protocol.json')
    base = read(BASE / 'm05_policy_year/protocol.json')
    tape = read(BASE / 'm05_joint_tape.json')
    start_count = tape['overlapping_blocks'][str(width)]
    assert start_count == tape['closes'] - width
    assert len(paths) == count and manifest['completed_tasks'] == count
    # Integer draws from 0…n-1 repeat the committed uniform sampling of
    # the source's complete list of consecutive starting closes.
    separate = [
        np.random.default_rng(seed + width).integers(start_count, size=((max(plan['path_counts']) + 1) // 2, 252 // width))
        for seed in plan['independent_series_seeds']
    ]
    residuals = []
    for index, path in enumerate(paths):
        task = path['task']
        assert (task['index'], task['width'], task['series'], task['series_index']) == (
            index, width, index % 2, index // 2)
        assert task['starts'] == separate[index % 2][index // 2].tolist()
        assert path['experiment'] == manifest['fingerprint']
        assert set(path['profiles']) == set(PROFILES)
        for group in path['profiles'].values():
            assert set(group) == set(METHODS)
            for method, out in group.items():
                assert out['completed'] and out['stop'] is None
                assert len(out['nav_usd']) == 253 and out['nav_usd'][0] == 100_000.
                assert len(out['decisions']) == 12
                residual = float(out['max_independent_nav_error_usd'])
                assert residual < 1e-22
                residuals.append(residual)
                if method == 'cash':
                    assert all(nav == 100_000. for nav in out['nav_usd'])
                    assert out['fills'] == 0

    checks = []
    cohorts = {'pooled': paths, 'series_0': paths[::2], 'series_1': paths[1::2]}
    for name, rows in cohorts.items():
        stored = manifest['statistics'][name]
        n = len(rows)
        assert stored['years'] == n
        indices = np.random.default_rng(base['bootstrap_seed']).integers(n, size=(base['bootstrap_paths'], n))
        for profile, (alpha, limit) in PROFILES.items():
            results = stored['profiles'][profile]
            losses, tails = {}, {}
            for method in METHODS:
                nav = np.array([path['profiles'][profile][method]['nav_usd'] for path in rows])
                losses[method] = 100_000. - nav[:, -1]
                metrics = order_statistics(losses[method], alpha)
                names = ('empirical_var', 'expected_shortfall', 'quantile_ci_low', 'quantile_ci_high',
                         'quantile_upper_one_sided')
                for field, expected in zip(names, metrics, strict=True):
                    if isinstance(expected, str):
                        assert results[method][field] == expected
                    else:
                        assert isclose(results[method][field], expected, abs_tol=1e-8)
                tails[method] = metrics[1]
                assert results[method]['terminal_exceedances'] == int(np.count_nonzero(losses[method] > limit))
                passed = not isinstance(metrics[-1], str) and metrics[-1] <= limit
                expected_status = ('pointwise_limit_confirmed_in_this_scenario_sample' if passed
                                   else 'limit_not_confirmed_in_this_scenario_sample')
                assert results[method]['status'] == expected_status
            paired = results['paired_vs_monthly_markowitz']
            reference = paired_es_samples(losses['markowitz'], indices, alpha)
            for method in ('kelly', 'markowitz_quarterly'):
                delta = paired_es_samples(losses[method], indices, alpha) - reference
                np.testing.assert_allclose(paired[method]['conditional_es_bootstrap_interval_usd'],
                                           np.quantile(delta, [.025, .975]), atol=1e-8, rtol=1e-12)
                assert isclose(paired[method]['es_difference_usd'], tails[method] - tails['markowitz'], abs_tol=1e-8)
            checks.append({'sample': name, 'years': n, 'profile': profile, 'alpha': alpha,
                           'maximum_order_statistic_coverage': 1 - alpha**n,
                           'methods_checked': len(METHODS), 'paired_es_intervals_checked': 2})
    prefix_verified = False
    if count > 59:
        earlier = read(SCALE / f'width_{width}_n59.json')
        assert earlier['fingerprint'] == manifest['fingerprint']
        assert earlier['raw_archives'] == manifest['raw_archives'][:len(earlier['raw_archives'])]
        assert earlier['checkpoint_receipts'] == manifest['checkpoint_receipts'][:59]
        assert load_archive(earlier) == paths[:59]
        prefix_verified = True
    return {
        'scope': 'Pointwise, conditional on one fixed block law. Seed series and profiles do not share simultaneous confidence guarantees.',
        'width': width, 'years': count, 'annual_accounts': len(residuals), 'maximum_independent_nav_error_usd': max(residuals),
        'original_59_checkpoint_is_exact_prefix': prefix_verified,
        'archive_receipts': manifest['raw_archives'], 'checks': checks,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--width', type=int, default=21)
    parser.add_argument('--count', type=int, default=59)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = json.dumps(audit_count(args.count, args.width), indent=2) + '\n'
    target = SCALE / f'audit_width_{args.width}_n{args.count}.json'
    if args.check:
        assert target.read_text() == result
        print(f'PASS: independent VaR, ES, probability ranks and {args.count} outer commitments')
    else:
        target.write_text(result)


if __name__ == '__main__':
    main()
