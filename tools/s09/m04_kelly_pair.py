"""Run the preregistered same-Kelly forecast replacement on the M03 S04 tape."""

from argparse import ArgumentParser
from contextlib import contextmanager
from datetime import date
from decimal import Decimal, localcontext
from functools import lru_cache
import gzip
from hashlib import sha256
import json
from math import log
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from tools.s09 import m03_rollins as rollins
from tools.s09 import m03_wide_development as development
from tools.s09 import m03_wide_year_end as year_end
from tools.s09 import wide_2020_risk_gate as gate
from tools.stage_close.s03 import ROOT, file_info, load_json


OUT = ROOT / 'research/completion/m04_kelly_pair'
PROTOCOL = OUT / 'protocol.json'


def shift_joint_blocks(law, forecast):
    """Move block means in simple-return units, preserving the centered joint vectors."""
    residual = law - law.mean(axis=0)
    centered = forecast - forecast.mean()
    target = law.mean() + centered
    shifted = residual + target
    if not np.isfinite(shifted).all() or not (shifted > -1).all():
        raise ValueError('Shifted design would create a nonpositive price factor')
    np.testing.assert_allclose(shifted.mean(axis=0), target, rtol=0, atol=2e-12)
    np.testing.assert_allclose(shifted - shifted.mean(axis=0), residual, rtol=0, atol=2e-12)
    return shifted, target


def check_math():
    law = np.array([[-.03, .01], [.11, -.1], [-.04, .14]])
    shifts = [shift_joint_blocks(law, np.array(forecast))[0] for forecast in ([.02, .01], [-.02, .02])]
    invariant = np.cov(law, rowvar=False)
    np.testing.assert_allclose(np.cov(shifts[0], rowvar=False), invariant, rtol=0, atol=2e-12)
    np.testing.assert_allclose(np.cov(shifts[1], rowvar=False), invariant, rtol=0, atol=2e-12)
    try:
        shift_joint_blocks(law, np.array([3, -3]))
    except ValueError:
        return True
    raise AssertionError('Nonpositive price scenarios must fail before optimization')


def forecasts(path, fields, windows):
    loaded = pd.read_csv(path, dtype={'signal_date': str, 'security_id': str})
    assert not loaded.duplicated(['signal_date', 'security_id']).any()
    assert set(fields) <= set(loaded)
    keyed = loaded.set_index(['signal_date', 'security_id'])
    schedules = {}
    for day, (names, _) in windows.items():
        current = keyed.loc[str(day)]
        assert set(current.index) == set(names), (day, len(current), len(names))
        ordered = current.loc[list(names), list(fields)]
        assert np.isfinite(ordered.to_numpy()).all()
        schedules[day] = {field: ordered[field].to_numpy(copy=True) for field in fields}
    assert len(keyed) == sum(len(names) for names, _ in windows.values())
    return schedules


def design_directions(law, forecasts_by_model, config, random_seed, risk_digest):
    paths = config['selection_paths']
    count = config['sessions_per_year'] // config['block_sessions']
    starts = np.random.default_rng(random_seed).integers(0, len(law), size=(paths, count))
    assert gate.ledger_hash(starts.tolist()) == risk_digest
    probability = np.full(paths, 1 / paths)
    targets, details = {}, {}
    for name, vector in forecasts_by_model.items():
        shifted, means = shift_joint_blocks(law, vector)
        terminal = np.prod(1 + shifted[starts], axis=1) - 1
        result = gate.replay.allocation.solve_allocation(
            'kelly', terminal, probability, max_weight=config['max_name_fraction'],
            max_risky_weight=config['max_equity_fraction'], fee_rate=config['fee_bps_per_trade_side'] / 10000,
            gamma=config['markowitz_gamma'],
        )
        if not result.success:
            raise RuntimeError(f'{name} Kelly optimization: {result.status}, {result.message}')
        targets[name] = result.weights
        details[name] = {'block_mean_min': float(means.min()), 'block_mean_max': float(means.max()),
                         'block_mean_average': float(means.mean()), 'objective': float(result.objective),
                         'target_weights_sha256': sha256(result.weights.tobytes()).hexdigest()}
    return targets, details


@contextmanager
def policies(profile, config):
    original = gate.choose_orders

    def choose(ctx, _, __, variant, held, marks, nav, cash, fee, band, grid, seed):
        names, history, law, covariance, model_targets, risk_factors, digest = ctx
        shared = names, history, law, covariance, {'kelly': model_targets[variant]}, risk_factors, digest
        return original(shared, profile, config, 'kelly', held, marks, nav, cash, fee, band, grid, seed)

    with (patch.object(gate, 'choose_orders', choose),
          patch.object(gate, 'independent_assess', development.active_independent_assess)):
        yield


def last_measures(archive):
    nav = Decimal(archive['nav_on_common_last_mark_usd'])
    trade_dollars = sum(abs(Decimal(qty)) * Decimal(price) for _, _, qty, price, _ in archive['fills_common'])
    return {'terminal_nav_usd': str(nav), 'gross_traded_notional_usd': str(trade_dollars),
            'fees_usd': archive['fees_on_common_dates_usd'], 'fill_count': archive['fills_on_common_dates'],
            'maximum_drawdown': str(max(Decimal(row['drawdown']) for row in archive['daily_common'])),
            'complete_independent_nav_error_usd': archive['accounting_full_own_trace']['maximum_nav_error_usd'],
            'last_independently_completed_mark': archive['last_mark'],
            'achieved_fixed_target_risk_not_verified': [signal for signal, audit in archive['decisions'].items()
                                                        if audit.get('after_trade', {}).get('fixed_target_passed') is False
                                                        and audit['after_trade']['execution_session'] <= archive['daily_common'][-1]['date']]}


def causal_check(runs, tape, settings, design_at, seeds, grid, config, profile):
    variant = next(iter(runs))
    trace = runs[variant][0]
    day, name = next(row[:2] for row in trace[2] if row[2] > 0)
    limited, setup = gate.through(tape, settings, day)
    marks = limited[0].copy()
    marks.at[(pd.Timestamp(day), name), gate.replay.joint.MARK] *= 1.20
    changed = gate.ledger_case(variant, (marks, *limited[1:]), setup, design_at, seeds.__getitem__, grid, config, profile)
    assert changed[0][1] == [row for row in trace[1] if row[0] < day]
    assert [row for row in changed[0][3] if row[0] < day] == [row for row in trace[3] if row[0] < day]
    assert all(row[:2] != (day, name) for row in changed[0][2])
    return {'method': variant, 'execution': str(day), 'security_id': name, 'preserves_past_orders_and_nav': True,
            'eliminated_original_purchase': True, 'independent_nav_error': changed[1]['maximum_nav_error_usd']}


def identical_forecast_check(fields, tape, settings, design_at, seeds, grid, config, profile):
    first_day = min(seeds)
    execution = pd.Timestamp(tape[2][first_day].next_scheduled_session.iloc[0]).date()
    limited, setup = gate.through(tape, settings, execution)

    def identical(day):
        names, history, law, covariance, targets, factors, digest = design_at(day)
        same = dict.fromkeys(fields, targets[fields[0]])
        return names, history, law, covariance, same, factors, digest

    left, right = [gate.ledger_case(field, limited, setup, identical, seeds.__getitem__,
                                    grid, config, profile) for field in fields]
    assert left[0][1:] == right[0][1:] and left[2] == right[2]
    return {'end': str(execution), 'identical_reported_order_fill_and_nav': True,
            'common_fills': len(left[0][2]), 'independent_nav_rows_per_arm': len(left[2])}


def run():
    protocol = load_json(PROTOCOL)
    forecast_fields = protocol['control'], protocol['candidate']
    plan = load_json(gate.replay.PROTOCOL)
    gate_protocol = load_json(gate.PROTOCOL)
    config = load_json(ROOT / plan['path_protocol'])
    schedule_rule = load_json(ROOT / plan['s06_protocol'])
    settings = load_json(ROOT / plan['s04_protocol'])
    profile = config['profiles'][protocol['profile']]
    assert config['block_sessions'] == schedule_rule['horizon_sessions'] == 21
    end = date.fromisoformat(protocol['end'])
    tape, windows = gate.shared_inputs(settings, schedule_rule, end)
    original, _ = gate.fortive_inputs(tape)
    apply_dividends = rollins.overlay(development.actions.apply)
    initial, cash_evidence = apply_dividends(original, date.fromisoformat(protocol['pvh_date']), through_september=True)
    tape, rights, events = year_end.extend(initial)
    grid = gate_protocol['grid']
    forecast_path = ROOT / protocol['forecast_release']
    fit_receipt = forecast_path.with_name('summary.json')
    fit = load_json(fit_receipt)
    assert fit['forecasts_csv_sha256'] == file_info(forecast_path)['sha256']
    prediction = forecasts(forecast_path, forecast_fields, windows)
    indexes = {day: index for index, day in enumerate(windows)}
    seeds = {day: gate_protocol['evaluation_seed'] + 100 * index for day, index in indexes.items()}
    assert check_math()

    with localcontext() as money, threadpool_limits(limits=1), TemporaryDirectory() as directory:
        money.prec = 40
        memo, treatment_by_day = {}, {}

        @lru_cache(maxsize=2)
        def design_at(day):
            if day not in memo:
                seed = gate_protocol['selection_seed'] + indexes[day]
                names, history, law, covariance, _, factors, digest = gate.design_for(
                    windows[day], schedule_rule, config, seed)
                targets, treatment_by_day[str(day)] = design_directions(law, prediction[day], config, seed, digest)
                path = Path(directory) / f'{day}.npy'
                np.save(path, factors)
                memo[day] = names, history, law, covariance, targets, path, digest
            names, history, law, covariance, targets, path, digest = memo[day]
            return names, history, law, covariance, targets, np.load(path, mmap_mode='r'), digest

        cases = {}
        with policies(profile, config), rights.adapt():
            for arm in forecast_fields:
                cases[arm] = gate.ledger_case(arm, tape, settings, design_at, seeds.__getitem__, grid, config, profile)
                receipt = cases[arm][0][0]
                print(arm, receipt['last_completed_session'], receipt['unknown'] and receipt['unknown']['key'], flush=True)
            causal = causal_check(cases, tape, settings, design_at, seeds, grid, config, profile)
            identity = identical_forecast_check(forecast_fields, tape, settings, design_at, seeds, grid, config, profile)
        dates = sorted(set.intersection(*(set(row['date'] for row in result[2]) for result in cases.values())))
        assert dates == [day for day in tape[3] if day <= dates[-1]]
        records = {name: development.compact_case(result, dates) for name, result in cases.items()}
        outcomes = {name: last_measures(archive) for name, archive in records.items()}

    one, two = (Decimal(outcomes[name]['terminal_nav_usd']) for name in forecast_fields)
    references, code = gate.replay.joint.stage_receipts(tape[-1])
    extra = [file_info(path) for path in (
        PROTOCOL, forecast_path, fit_receipt, forecast_path.with_name('protocol.json'),
        Path(__file__), Path(year_end.__file__), Path(gate.__file__), Path(development.__file__),
        gate.PROTOCOL, ROOT / protocol['source_contract'], year_end.OUT,
        ROOT / plan['path_protocol'], ROOT / plan['s06_protocol'], ROOT / plan['s04_protocol'],
    )]
    return {'id': protocol['id'], 'common_first_session': str(dates[0]), 'common_last_session': str(dates[-1]),
            'common_marks': len(dates), 'all_requested_sessions': dates[-1] == end,
            'common_name_counts': {str(day): len(values[0]) for day, values in windows.items()},
            'predeclared_control_then_candidate': list(forecast_fields),
            'pvh_date': protocol['pvh_date'], 'changes_checked': 'additive optimization block mean only',
            'risk_assessment_common_historical_law': True, 'fixed_target_risk_is_not_adaptive_annual_VaR': True,
            'treatment_by_signal': treatment_by_day, 'future_close_test': causal, 'identical_forecast_test': identity,
            'outcomes': outcomes,
            'candidate_minus_control_terminal_nav_usd': str(two - one),
            'pair_net_log_wealth_difference': log(float(two / one)),
            'primary_ml_admitted': False, 'decision_reason': protocol['gate'],
            'common_event_evidence': [cash_evidence, events],
            'receipts': list({row['path']: row for row in [*references, *code, *extra]}.values()), 'ledgers': records}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = run()
    full = (json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2) + '\n').encode()
    summary = json.dumps({key: value for key, value in result.items() if key != 'ledgers'},
                         ensure_ascii=False, allow_nan=False, indent=2) + '\n'
    if args.check:
        assert gzip.decompress((OUT / 'result.json.gz').read_bytes()) == full
        assert (OUT / 'summary.json').read_text() == summary
    else:
        (OUT / 'result.json.gz').write_bytes(gzip.compress(full, mtime=0))
        (OUT / 'summary.json').write_text(summary)


if __name__ == '__main__':
    main()
