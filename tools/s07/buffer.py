"""Compare the same optional-trade rules with an explicit target buffer."""

import argparse

import pandas as pd
from threadpoolctl import threadpool_limits

from tools.s07.run import OUTPUTS, PROTOCOL, REPORT, frozen_materials, inputs, simulate
from tools.s07.verify import reconcile
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


BUFFER = REPORT / 'buffer_protocol.json'
PREFIT = REPORT / 'buffer_preflight.json'
OUT = OUTPUTS / 'buffer_control'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('freeze', 'run'))
    args = parser.parse_args()
    config, probe = load_json(PROTOCOL), load_json(BUFFER)
    with threadpool_limits(1):
        cases, receipts = inputs(config)
        lock = {'inputs': receipts, 'files': [*frozen_materials(), file_info(BUFFER),
                                            file_info(ROOT / 'tools/s07/buffer.py'), file_info(OUTPUTS / 'run01/run.json')]}
        if args.action == 'freeze':
            if PREFIT.exists() or OUT.exists():
                raise FileExistsError('Buffer sensitivity is already frozen or run')
            save_json(PREFIT, {**lock, 'frozen_at_utc': pd.Timestamp.now(tz='UTC').isoformat()})
            return
        assert all(load_json(PREFIT)[key] == value for key, value in lock.items())
        config['target_fraction_of_hard_limits'] = probe['target_fraction_of_hard_limits']
        OUT.mkdir(parents=True)
        summary, decisions, fills, positions = [], [], [], []
        for case in cases:
            for rule in probe['rules']:
                for fee in probe['fees_bps']:
                    result, trace, trades, sizes = simulate(case, probe['path_index_per_origin'], rule, probe['method'], fee, config)
                    summary.append(result)
                    decisions.extend(trace)
                    fills.extend(trades)
                    positions.extend(sizes)
        for name, rows in [('paths', summary), ('decisions', decisions), ('trades', fills), ('positions', positions)]:
            pd.DataFrame(rows).to_csv(OUT / f'{name}.csv', index=False)
        combined = pd.DataFrame(summary).groupby(['rule', 'fee_bps'], sort=False)
        metrics = combined.agg(avg_close_return=('close_return', 'mean'), avg_fees=('total_fees', 'mean'),
                               avg_turnover=('total_turnover', 'mean'), avg_trading_steps=('trading_steps', 'mean'),
                               risk_overrides=('risk_overrides', 'sum'), holds=('holds', 'sum'))
        metrics.to_csv(OUT / 'summary.csv')
        checked = reconcile(OUT, config)
        gate_counts = pd.Series([row['gate'] for row in decisions]).value_counts().to_dict()
        assert 'calendar' in gate_counts and 'band_hold' in gate_counts and 'utility_hold' in gate_counts
        save_json(OUT / 'run.json', {'status': 'complete', 'protocol': probe['id'], 'checks': checked, 'gates': gate_counts,
                  'configuration': config, 'prefit': file_info(PREFIT), 'reserved_outcomes_read': False,
                  'outputs': [file_info(path) for path in sorted(OUT.glob('*.csv'))]})
        print(metrics.to_string())


if __name__ == '__main__':
    main()
