"""Run independent annual VaR samples for the fixed S07 control policy."""

import argparse
import hashlib
from pathlib import Path
from time import perf_counter
from traceback import format_exc

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from tools.s08.risk import RiskConfig, SimulationBatch, run_grid, summarize_paths
from tools.s08.simulation import origin_inputs, simulate_sleeves
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


REPORT = ROOT / 'research/stages/s08/base'
CONFIG = REPORT / 'protocol.json'
OUT = ROOT / 'runs/s08'
CODE = ('tools/s08/run.py', 'tools/s08/simulation.py', 'tools/s08/risk.py', 'tools/s06_scenarios.py',
        'tools/s06_paths.py', 'tools/s07/allocation.py', 'tools/s07/run.py', 'research/stages/s06/scenarios/protocol.json',
        'research/stages/s07/base/protocol.json', 'research/stages/s02/final/identity_adjudications.csv',
        'research/stages/s02/final/corporate_action_adjudications.csv')


def scaled(active_wealth, capital, fraction):
    # This is algebraic equivalence under homogeneous sizing and proportional fees.
    # Set the known initial mark exactly to avoid floating addition in the reserve split.
    full = capital * (1 + fraction * (active_wealth - 1))
    full[:, 0] = capital
    return full


def risk_config(settings, limit):
    return RiskConfig(capital=settings['capital'], horizon_sessions=settings['horizon_sessions'],
                      alpha=settings['alpha'], loss_limit=settings['capital'] * limit,
                      confidence=settings['confidence'])


def run(name, settings, context, sources, workers):
    options = dict(settings[name])
    precision = options.pop('max_two_sided_quantile_interval_fraction', None)
    target = OUT / name
    target.mkdir(parents=True)
    receipt = load_json(ROOT / 'research/contracts/experiment_template.json')
    setup = {**settings, 'phase': name, 'workers': workers}
    materials = [file_info(CONFIG), *[file_info(ROOT / path) for path in CODE]]
    receipt.update(run_id=name, status='started', question_id='S08', reason_for_run=settings['scope'],
                   stage='synthetic_control', protocol_id=settings['id'], code_version_or_hash=materials,
                   input_hashes=sources, configuration=setup, seed=[options['selection_seed'], options['validation_seed']],
                   started_at=pd.Timestamp.now(tz='UTC').isoformat(), data_period={'as_of_origin': settings['origin']},
                   fit_label_cutoff='24 completed price labels S07 before origin; model fixed afterwards')
    save_json(target / 'run.json', receipt)
    cache = {}
    capital = settings['capital']

    def callback(fraction, seed, count):
        key = (seed, count)
        if fraction == 0:
            return np.full((count, settings['horizon_sessions'] + 1), capital, dtype=float)
        if key not in cache:
            print(name, seed, count, 'paths', flush=True)
            start = perf_counter()
            simulated = simulate_sleeves(context, settings['horizon_sessions'], settings['decision_step_sessions'],
                                         count, seed, workers)
            cache[key] = (*simulated, perf_counter() - start)
            print(name, seed, 'done', round(cache[key][-1], 2), 's', flush=True)
        active, _, _, _, failures, _ = cache[key]
        return SimulationBatch(scaled(active, capital, fraction), failures)

    try:
        limits = [settings['loss_limit_fraction'], *settings['diagnostic_loss_limit_fractions']]
        result = []
        for limit in limits:
            config = risk_config(settings, limit)
            grid = run_grid(config, settings['fraction_grid'], callback, **options)
            entry = grid.to_dict()
            validation = grid.validation_run
            entry['limit_fraction'] = limit
            if validation is not None and validation.summary is not None:
                summary = validation.summary
                entry['precision_gate_passed'] = precision is None or summary.quantile_ci_width <= precision * capital
                entry['acceptance_status'] = grid.status if entry['precision_gate_passed'] else 'precision_not_confirmed'
                seed, count = validation.seed, validation.n_requested
                if grid.selected_fraction == 0:
                    hold_path = callback(0, seed, count)
                else:
                    _, hold, _, _, _, _ = cache[(seed, count)]
                    hold_path = scaled(hold, capital, grid.selected_fraction)
                hold_risk = summarize_paths(hold_path, config)
                entry['static_initial_buy_and_hold'] = hold_risk.to_dict()
                entry['adaptive_minus_static_var'] = summary.empirical_var - hold_risk.empirical_var
            else:
                entry['acceptance_status'] = grid.status
            result.append(entry)
        save_json(target / 'grid.json', result)
        logs = []
        summaries = []
        for (seed, count), (active, hold, draws, stats, failures, seconds) in sorted(cache.items()):
            for index in range(count):
                row = {'seed': seed, 'path': index, 'blocks': '-'.join(map(str, draws[index])), 'failure': failures.get(index)}
                if index not in failures:
                    peak = np.maximum.accumulate(active[index])
                    row.update(active_final=active[index, -1], minimum_active=active[index].min(),
                               active_max_drawdown=np.max(1-active[index]/peak), hold_final=hold[index, -1], **stats[index])
                logs.append(row)
            archive = target / f'paths_{seed}.npz'
            np.savez_compressed(archive, adaptive=active, buy_and_hold=hold, blocks=draws)
            summaries.append({'seed': seed, 'paths': count, 'failed': len(failures),
                              'elapsed_seconds': seconds, 'path_archive_sha256': hashlib.sha256(archive.read_bytes()).hexdigest()})
        pd.DataFrame(logs).to_csv(target / 'paths.csv', index=False)
        receipt['metrics'] = {'simulations': summaries, 'grid_statuses': [item['acceptance_status'] for item in result],
                              'reserved_outcomes_read': False}
        receipt['status'] = 'complete' if result[0]['acceptance_status'] == 'confirmed' else 'inconclusive'
    except Exception:
        receipt.update(status='failed', errors=[format_exc()])
        raise
    finally:
        receipt['ended_at'] = pd.Timestamp.now(tz='UTC').isoformat()
        receipt['outputs'] = [file_info(path) for path in sorted(target.iterdir()) if path.name != 'run.json']
        save_json(target / 'run.json', receipt)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('freeze', 'pilot', 'acceptance'))
    parser.add_argument('--workers', type=int, default=4)
    args = parser.parse_args()
    settings = load_json(CONFIG)
    with threadpool_limits(1):
        context, sources = origin_inputs(settings['origin'])
        lock = {'materials': [file_info(CONFIG), *[file_info(ROOT / path) for path in CODE]], 'inputs': sources}
        preflight = REPORT / 'preflight.json'
        if args.action == 'freeze':
            if preflight.exists():
                raise FileExistsError('S08 protocol and code already frozen')
            save_json(preflight, {**lock, 'prepared_at_utc': pd.Timestamp.now(tz='UTC').isoformat()})
            return
        prefit = load_json(preflight)
        assert all(prefit[key] == value for key, value in lock.items())
        if args.action == 'acceptance':
            pilot = load_json(OUT / 'pilot/run.json')
            if pilot['status'] != 'complete':
                raise ValueError('Pilot acceptance must be inspected before confirmation')
            assert not set(pilot['seed']) & {settings['acceptance']['selection_seed'], settings['acceptance']['validation_seed']}
        run(args.action, settings, context, sources, args.workers)


if __name__ == '__main__':
    main()
