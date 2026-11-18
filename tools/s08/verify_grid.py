"""Recompute S08 grid decisions, tail mass and order-statistic bounds independently."""

from math import ceil, comb, fsum

import numpy as np

from tools.s08.run import CONFIG, OUT, REPORT
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


def verify_stats(data, config, fraction, summary):
    capital, alpha = config['capital'], config['alpha']
    confidence, limit, floor = (config[key] for key in ('confidence', 'loss_limit', 'capital_floor'))
    nav = (1-fraction) * capital + (fraction*capital) * data
    losses = np.sort(capital - nav[:, -1])
    n = len(losses)
    kth = ceil(n*alpha)
    tail_size = n*(1-alpha)
    tail_values = [val * min(1.0, max(0.0, tail_size-i)) for i, val in enumerate(losses[::-1][:ceil(tail_size)])]
    masses = [comb(n,k) * alpha**k * (1-alpha)**(n-k) for k in range(n+1)]
    cdf = np.cumsum(masses)
    high = int(np.searchsorted(cdf, 1-(1-confidence)/2)) + 1
    low = int(np.searchsorted(cdf, (1-confidence)/2))
    upper = int(np.searchsorted(cdf, confidence)) + 1
    drawdowns = (1 - nav/np.maximum.accumulate(nav, axis=1)).max(axis=1)
    calculated = {'empirical_var': losses[kth-1], 'expected_shortfall': fsum(tail_values)/tail_size,
                  'quantile_ci_low': losses[low-1], 'quantile_ci_high': losses[high-1],
                  'quantile_ci_width': losses[high-1] - losses[low-1], 'quantile_upper_one_sided': losses[upper-1],
                  'terminal_exceedances': np.count_nonzero(losses > limit), 'floor_touches': np.count_nonzero(nav.min(axis=1) <= floor),
                  'mean_max_drawdown': drawdowns.mean(), 'worst_max_drawdown': drawdowns.max()}
    for metric, value in calculated.items():
        np.testing.assert_allclose(summary[metric], value, rtol=0, atol=1e-8)
    return len(calculated)


def main():
    protocol = load_json(CONFIG)
    checks = []
    for phase in ('pilot', 'acceptance'):
        directory = OUT / phase
        run = load_json(directory / 'run.json')
        for item in run['outputs'] + run['code_version_or_hash']:
            assert file_info(ROOT / item['path']) == item
        paths = {}
        for item in run['metrics']['simulations']:
            seed, count = item['seed'], item['paths']
            assert not item['failed']
            with np.load(directory / f'paths_{seed}.npz') as source:
                paths[seed] = {key: source[key] for key in ('adaptive', 'buy_and_hold', 'blocks')}
            assert paths[seed]['adaptive'].shape == (count, protocol['horizon_sessions']+1)
            assert paths[seed]['blocks'].shape == (count, protocol['horizon_sessions']//protocol['decision_step_sessions'])
        assert len(paths) == 2
        paired_checks = 0
        for decision in load_json(directory / 'grid.json'):
            config = decision['config']
            for stage in decision['selection_runs'] + [decision['validation_run']]:
                assert not stage['path_failures'] and not stage['batch_error']
                paired_checks += verify_stats(paths[stage['seed']]['adaptive'], config, stage['fraction'], stage['summary'])
            assert decision['selection_seed'] != decision['validation_seed']
            affordable = [item['fraction'] for item in decision['selection_runs']
                          if item['summary']['empirical_var'] <= config['loss_limit']]
            assert decision['selected_fraction'] == max(affordable)
            assert decision['validation_run']['fraction'] == decision['selected_fraction']
            assert decision['validation_run']['summary']['quantile_upper_one_sided'] <= config['loss_limit']
            paired_checks += verify_stats(paths[decision['validation_seed']]['buy_and_hold'], config,
                                          decision['selected_fraction'], decision['static_initial_buy_and_hold'])
        checks.append({'phase': phase, 'distinct_seeds': list(paths), 'metric_checks': paired_checks,
                       'n_total_paths': sum(len(path['adaptive']) for path in paths.values())})
    assert not set(checks[0]['distinct_seeds']) & set(checks[1]['distinct_seeds'])
    result = {'status': 'passed', 'phases': checks, 'code': file_info(ROOT / 'tools/s08/verify_grid.py'),
              'reserved_outcomes_read': False}
    save_json(REPORT / 'grid_verification.json', result)
    print(result)


if __name__ == '__main__':
    main()
