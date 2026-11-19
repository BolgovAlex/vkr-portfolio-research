"""Separate terminal loss, drawdown and floor risk on the accepted S08 paths."""

from math import ceil
from pathlib import Path

import numpy as np

from tools.s08.risk import RiskConfig, summarize_paths
from tools.s08.run import scaled
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


OUT = ROOT / 'research/supervisor_alignment'
PROTOCOL = OUT / 'risk_example_protocol.json'


def main():
    plan = load_json(PROTOCOL)
    source, grid, paths = (ROOT / plan[key] for key in ('source_run', 'source_grid', 'source_paths'))
    receipts = {row['path']: row for row in load_json(source)['outputs']}
    assert all(file_info(path) == receipts[path.relative_to(ROOT).as_posix()] for path in (grid, paths))
    with np.load(paths, allow_pickle=False) as data:
        factors = data['adaptive']
    horizon, capital = plan['horizon_sessions'], plan['initial_capital_usd']
    assert factors.shape == (512, horizon + 1)
    assert np.equal(factors[:, 0], 1.0).all()
    rows = []
    old = {int(row['config']['loss_limit']): row for row in load_json(grid)}
    for fraction in plan['fractions']:
        nav = scaled(factors, capital, fraction)
        dd = (1 - nav / np.maximum.accumulate(nav, axis=1)).max(axis=1)
        for profile in plan['profiles']:
            alpha, limit = profile['alpha'], profile['loss_limit']
            config = RiskConfig(capital=capital, horizon_sessions=horizon, alpha=alpha, loss_limit=limit,
                                confidence=plan['monte_carlo_confidence'], capital_floor=capital - limit)
            metrics = summarize_paths(nav, config).to_dict()
            rank = ceil(alpha * len(nav))
            terminal = capital - nav[:, -1]
            assert abs(metrics['empirical_var'] - np.sort(terminal)[rank - 1]) < 1e-8
            assert metrics['terminal_exceedances'] == np.count_nonzero(terminal > limit)
            assert metrics['floor_touches'] == np.count_nonzero(nav.min(axis=1) <= capital - limit)
            if alpha == 0.95 and old[limit]['selected_fraction'] == fraction:
                assert abs(metrics['empirical_var'] - old[limit]['validation_run']['summary']['empirical_var']) < 1e-8
            rows.append({'fraction': fraction, **profile, **metrics, 'empirical_rank': rank,
                         'max_drawdown_quantile_at_alpha': float(np.sort(dd)[rank - 1]),
                         'max_drawdowns_above_10pct': int((dd > plan['drawdown_probability_threshold_fraction']).sum())})
    result = {'protocol': plan['id'], 'rows': rows, 'reserved_outcomes_read': False,
              'inputs': [file_info(path) for path in (PROTOCOL, source, grid, paths)],
              'code': [file_info(Path(__file__)), file_info(Path(summarize_paths.__code__.co_filename)),
                       file_info(Path(scaled.__code__.co_filename))]}
    save_json(OUT / 'risk_example.json', result)
    for row in rows:
        print(row['fraction'], row['name'], row['empirical_var'], row['quantile_upper_one_sided'],
              row['terminal_exceedances'], row['floor_touches'], row['max_drawdowns_above_10pct'])


if __name__ == '__main__':
    main()
