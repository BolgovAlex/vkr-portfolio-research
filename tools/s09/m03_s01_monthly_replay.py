"""Replay the S01 target grid with live holdings in the accepted M03 development ledger."""

from argparse import ArgumentParser
from hashlib import sha256
import gzip
import json
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd

from tools.s09 import m01_s01_control_bridge as bridge
from tools.s09 import m03_fee_sensitivity as fee_case
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


OUT = ROOT / 'research/completion/m03_s01_monthly_replay'
PROTOCOL = OUT / 'protocol.json'
FORECASTS = bridge.OUT / 'forecast_coverage.csv'
FORECAST_REPORT = bridge.OUT / 'summary.json'


def forecasts(protocol):
    reference = load_json(FORECAST_REPORT)
    data = FORECASTS.read_bytes()
    assert sha256(data).hexdigest() == reference['forecast_csv_sha256']
    frame = pd.read_csv(FORECASTS, float_precision='round_trip')
    assert not frame.duplicated(['signal_date', 'security_id']).any()
    assert frame.forecast.notna().eq(frame.mature_labels.eq(24)).all()
    dated = {day: group.set_index('security_id').forecast for day, group in frame.groupby('signal_date')}
    widths = [int(group.notna().sum()) for group in dated.values()]
    assert min(widths) >= protocol['fallback_roster_width'] and min(widths) < protocol['primary_roster_width']
    return dated


def target(method, gamma, context, mean, config, held, prices, nav, fee):
    names, _, native_law, _, *_ = context
    assert tuple(mean.index) == names
    live = mean.notna().to_numpy()
    admitted = tuple(mean.index[live])
    exits = sorted(held.keys() - set(admitted))
    law = bridge.scenario_law(native_law[:, live], mean[live].to_numpy())
    # Zero columns are attached only to zero-cap positions, so no terminal
    # return for a currently held exit is asserted or used in the objective.
    augmented = np.column_stack((law, np.zeros((len(law), len(exits)))))
    caps = np.array([config['max_name_fraction']] * len(admitted) + [0.] * len(exits))
    current = np.array([float(held[key] * prices[key] / nav) if key in held else 0.
                        for key in (*admitted, *exits)])
    p = np.full(len(augmented), 1 / len(augmented))
    kwargs = dict(gamma=gamma, fee_rate=float(fee), current_weights=current, max_weight=caps,
                  max_risky_weight=config['max_equity_fraction'])
    result = bridge.allocation.solve_allocation(method, augmented, p, **kwargs)
    retried = False
    if (not result.success and result.status == 'solver_failed'
            and result.optimality_gap is not None and result.optimality_gap > bridge.allocation.OPTIMALITY_TOLERANCE):
        # Keep the same feasibility and independent optimality certificate.
        solver = bridge.allocation.minimize
        def refine(*args, **opts):
            return solver(*args, **{**opts, 'options': {**opts['options'], 'ftol': 1e-14, 'maxiter': 900}})
        with patch.object(bridge.allocation, 'minimize', refine):
            result = bridge.allocation.solve_allocation(method, augmented, p, **kwargs)
        retried = True
    audit = {'status': result.status, 'certified_gap': result.optimality_gap, 'numerical_retry': retried,
             'eligible_count': len(admitted), 'held_with_zero_target_cap': exits}
    aligned = np.zeros(len(names))
    if result.success:
        assert (result.weights[len(admitted):] == 0).all()
        aligned[live] = result.weights[:len(admitted)]
        audit.update({'fee_fraction': result.fee_fraction, 'turnover': result.turnover,
                      'objective': result.objective, 'minimum_gross_multiplier': result.min_gross})
    else:
        audit['message'] = result.message
    return aligned, audit


def run(gamma):
    protocol = load_json(PROTOCOL)
    assert gamma in protocol['control_gamma_grid']
    dated = forecasts(protocol)
    gate_protocol = load_json(bridge.gate.PROTOCOL)
    seeds = {gate_protocol['evaluation_seed'] + 100 * i: day for i, day in enumerate(dated)}
    native = bridge.gate.choose_orders
    pair = gamma == protocol['kelly_repeated_only_at']
    plan, _ = fee_case.require_protocol()
    arms = fee_case.ARMS if pair else ('markowitz',)

    def choose(context, profile, config, method, held, prices, nav, cash, fee, band, grid, seed):
        forecasts_for_day = dated[seeds[seed]]
        monthly, audit = target(method, gamma, context, forecasts_for_day, config, held, prices, nav, fee)
        names, hist, law, cov, targets, factors, digest = context
        adapted = names, hist, law, cov, {**targets, method: monthly}, factors, digest
        weights, orders, decision = native(adapted, profile, config, method, held, prices, nav, cash, fee, band, grid, seed)
        if audit['status'] != 'ok':
            assert all(quantity <= 0 for _, quantity, _ in orders)
        return weights, orders, {**decision, 's01_monthly_target': audit}

    with patch.object(bridge.gate, 'choose_orders', choose), patch.object(fee_case, 'ARMS', arms):
        # The nominal ledger, published corporate overlays and accounting
        # reconciliation are shared with the completed fee experiment.
        result = fee_case.run_pair(plan)
    archive = fee_case.metrics.read_archive(fee_case.HOLDING_ARCHIVE)
    seeds_verified = fee_case.selection_check(result, archive)
    methods = {}
    for method, observed in result['methods'].items():
        audits = [row['s01_monthly_target'] for row in observed['decisions'].values()]
        assert audits
        methods[method] = {
            'stop': observed['stop'], 'last_mark': observed['last_mark'],
            'terminal_nav_usd_on_common_close': observed['nav_on_common_last_mark_usd'],
            'fills': observed['fills_on_common_dates'], 'fees_usd': observed['fees_on_common_dates_usd'],
            'unaccepted_target_signals': sum(x['status'] != 'ok' for x in audits),
            'retried_target_signals': sum(x['numerical_retry'] for x in audits),
            'nominal_reconciliation': observed['accounting_full_own_trace'],
        }
    assert result['first_common_mark'] == protocol['start_signal']
    return {
        'id': protocol['id'], 'gamma': gamma, 'scope': protocol['admission'], 'final_candidate_selected': False,
        'reserved_outcomes_read': False, 'fixed_position_path_risk_only': True,
        'selection_draws_match_baseline': seeds_verified, 'execution_fee_bps': protocol['fee_bps_per_side'],
        'methods': methods, 'common_marks': result['common_marks'], 'last_common_mark': result['last_common_mark'],
        'completed_common_months': result['completed_common_months'], 'rerun': result,
        'inputs': [file_info(path) for path in (PROTOCOL, FORECASTS, FORECAST_REPORT, fee_case.PROTOCOL, fee_case.HOLDING_ARCHIVE)],
        'code': list(map(file_info, (Path(__file__), Path(fee_case.__file__), Path(bridge.__file__)))),
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--gamma', type=int, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    outcome = run(args.gamma)
    path = OUT / f'gamma_{args.gamma}.json.gz'
    summary_path = OUT / f'gamma_{args.gamma}_summary.json'
    payload = (json.dumps(outcome, indent=2, ensure_ascii=False, allow_nan=False) + '\n').encode()
    summary = {key: value for key, value in outcome.items() if key != 'rerun'}
    summary['archive_sha256_uncompressed'] = sha256(payload).hexdigest()
    if args.check:
        assert gzip.decompress(path.read_bytes()) == payload
        assert load_json(summary_path) == summary
    else:
        path.write_bytes(gzip.compress(payload, mtime=0))
        save_json(summary_path, summary)
    print(args.gamma, summary['last_common_mark'], summary['completed_common_months'])


if __name__ == '__main__':
    main()
