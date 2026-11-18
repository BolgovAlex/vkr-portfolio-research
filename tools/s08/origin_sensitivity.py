"""Transfer the frozen S08 fraction to two different scenario origins."""

from time import perf_counter

import pandas as pd
from threadpoolctl import threadpool_limits

from tools.s06_scenarios import CALENDAR, PROTOCOL as S06
from tools.s08.risk import summarize_paths
from tools.s08.run import CONFIG, REPORT, risk_config, scaled
from tools.s08.simulation import origin_inputs, simulate_sleeves
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


def main():
    path = REPORT / 'origin_sensitivity_protocol.json'
    plan, settings, s06 = load_json(path), load_json(CONFIG), load_json(S06)
    primary = load_json(ROOT / plan['reference'])[0]
    fraction = plan['fraction']
    assert fraction == primary['selected_fraction'] and primary['acceptance_status'] == 'confirmed'
    horizons = settings['horizon_sessions'], settings['decision_step_sessions']
    config = risk_config(settings, settings['loss_limit_fraction'])
    table = pd.read_csv(CALENDAR, usecols=['date'], dtype=str)
    past = table.loc[table.date.le(settings['development_end']), 'date'].tolist()

    def window(origin):
        end = past.index(origin) + 1
        return set(past[end-s06['historical_sessions']:end])

    results, receipts = [], []
    for origin, seed in plan['seed_by_origin'].items():
        with threadpool_limits(1):
            context, inputs = origin_inputs(origin)
            start = perf_counter()
            active, _, _, _, failures = simulate_sleeves(context, *horizons, plan['paths_per_origin'], seed, plan['workers'])
            elapsed = perf_counter()-start
        assert not failures
        risk = summarize_paths(scaled(active, settings['capital'], fraction), config)
        results.append({'origin': origin, 'seed': seed, 'paths': len(active), 'runtime_seconds': elapsed,
                        'common_historical_sessions_with_primary': len(window(origin) & window(settings['origin'])),
                        'risk': risk.to_dict()})
        receipts = inputs
    save_json(REPORT / 'origin_sensitivity.json', {'status': 'complete', 'results': results, 'input': receipts,
              'method_files': [file_info(item) for item in (path, CONFIG, ROOT / plan['reference'],
                                                            ROOT / 'tools/s08/origin_sensitivity.py')],
              'fraction': fraction, 'reserved_outcomes_read': False})
    print([(row['origin'], row['risk']['empirical_var'], row['risk']['quantile_upper_one_sided']) for row in results])


if __name__ == '__main__':
    main()
