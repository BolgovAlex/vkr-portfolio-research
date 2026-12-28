"""Replay the frozen M04 forecast pair on common 2020 development scenarios."""

from argparse import ArgumentParser
from datetime import date, datetime, timezone
from decimal import localcontext
from fractions import Fraction
from functools import lru_cache
import gzip
from hashlib import sha256
import json
from pathlib import Path
import platform
import runpy
import tempfile
from time import perf_counter
from unittest.mock import patch

import numpy as np
import pandas as pd
import scipy
from threadpoolctl import threadpool_limits

from tools.s09 import m04_forecast_pair as forecast
from tools.s09 import m04_kelly_pair as pair
from tools.stage_close.s03 import ROOT, load_json


REPO = Path(__file__).resolve().parents[2]
STUDY = REPO / 'research/stages/s09/conditional_path_2020/annual_forecast_pair'
MARKET = REPO / 'research/algorithm_growth/annual_joint_caps'


def digest(path):
    with path.open('rb') as stream:
        return sha256(stream.read()).hexdigest()


def locked(path, expected):
    if digest(path) != expected:
        raise ValueError(f'Unexpected SHA-256: {path}')
    return path


def payload(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + '\n').encode()


def save(path, value):
    data = payload(value)
    if path.suffix == '.gz':
        data = gzip.compress(data, mtime=0)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        stream.write(data)
        temporary = Path(stream.name)
    temporary.replace(path)


def read_checkpoint(path, receipt):
    try:
        with gzip.open(path, 'rt', encoding='utf-8') as stream:
            record = json.load(stream)
    except FileNotFoundError:
        return None
    if record['receipt'] != receipt:
        raise ValueError(f'Checkpoint belongs to another replay: {path}')
    return record


def save_failure(output, case, receipt, error):
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    save(output / f'failed-{case}-{stamp}.json', {
        'receipt': receipt, 'case': case, 'error_type': type(error).__name__, 'error': str(error),
    })


def load_study(plan):
    inputs = {key: locked(ROOT / row['path'], row['sha256']) for key, row in plan['pinned_inputs'].items()}
    baseline = load_json(inputs['m04_protocol'])
    old_gate = load_json(inputs['gate_protocol'])
    for key in ('selection_seed', 'evaluation_seed'):
        assert plan[key] == old_gate[key]
    assert baseline['profile'] == plan['profile'] and baseline['pvh_date'] == plan['pvh_date']
    assert [baseline['control'], baseline['candidate']] == plan['forecast_roles']
    with gzip.open(inputs['m04_result'], 'rt', encoding='utf-8') as stream:
        reference = json.load(stream)
    paths = load_json(pair.gate.replay.PROTOCOL)
    settings = load_json(ROOT / paths['s04_protocol'])
    rule = load_json(ROOT / paths['s06_protocol'])
    config = load_json(inputs['path_protocol'])
    profile = config['profiles'][plan['profile']]
    origin, terminal = (date.fromisoformat(plan[key]) for key in ('origin', 'terminal'))
    tape, windows = pair.gate.shared_inputs(settings, rule, date.fromisoformat(baseline['end']))
    tape, _ = pair.gate.fortive_inputs(tape)
    tape, _ = pair.rollins.overlay(pair.development.actions.apply)(
        tape, date.fromisoformat(plan['pvh_date']), through_september=True,
    )
    tape, rights, _ = pair.year_end.extend(tape)
    tape, settings = pair.gate.through(tape, settings, terminal)
    days = list(tape[3])
    assert len(days) == plan['sessions'] + 1 and days[0] == origin and days[-1] == terminal
    assert list(tape[2]) == list(windows) and len(windows) == plan['decisions']
    assert sum(len(names) for names, _ in windows.values()) == plan['forecast_rows']
    predictions = pair.forecasts(inputs['forecast'], plan['forecast_roles'], windows)
    clock = forecast.calendar_inputs().index
    benchmark = pd.read_csv(inputs['benchmark'], usecols=['date', 'adjusted_close'], parse_dates=['date'])
    benchmark = benchmark.set_index('date', verify_integrity=True).loc[:pd.Timestamp(terminal), 'adjusted_close']
    assert benchmark.index.is_monotonic_increasing
    for day in windows:
        stamp = pd.Timestamp(day)
        width = rule['historical_sessions']
        assert benchmark.loc[:stamp].tail(width).index.equals(clock[clock <= stamp][-width:])
    return inputs, reference, settings, rule, config, profile, tape, windows, rights, predictions, benchmark, clock, days, old_gate['grid']


def rank_check(plan, features, history, modeled, prices, scale, clock, coefficients):
    frozen, _ = forecast.predict(features, history, coefficients)
    current = features.copy()
    prior_dates = {day: clock[clock.get_loc(day) - 21] for day in features.signal_date.unique()}
    ratios = features.signal_date.map(scale).to_numpy() / np.array([
        scale.get(prior_dates[day], 1.) for day in features.signal_date
    ])
    current['momentum_21'] = (1 + features.momentum_21.to_numpy()) * ratios - 1
    current['reversal'] = -forecast.frozen.ranks(current, 'momentum_21')
    current['blend'] = current.reversal + current.cfo
    recomputed, _ = forecast.predict(current, modeled, coefficients)
    columns = plan['forecast_roles']
    rank_changes = int((current.reversal != features.reversal).sum())
    value_changes = int(np.count_nonzero(frozen[columns].to_numpy() != recomputed[columns].to_numpy()))
    if rank_changes or value_changes:
        raise ValueError('The common multiplier changed a frozen forecast rank or value')
    maximum_error = 0.
    rounded_changes = 0
    for day, (_, native) in history.items():
        _, synthetic = modeled[day]
        native_return = native[-1] / native[-22] - 1
        scaled_return = synthetic[-1] / synthetic[-22] - 1
        date_now = pd.Timestamp(day)
        date_lag = clock[clock.get_loc(date_now) - 21]
        factor = scale[date_now] / scale.get(date_lag, 1.)
        maximum_error = max(maximum_error, float(np.max(np.abs(scaled_return - ((1 + native_return) * factor - 1)))))
        rounded = np.round(synthetic, 2)
        rounded_momentum = rounded[-1] / rounded[-22] - 1
        ranks = pd.Series(native_return).rank(method='average')
        if not pd.Series(scaled_return).rank(method='average').equals(ranks):
            raise ValueError(f'Adjusted price return ranks changed on {day}')
        rounded_changes += int((pd.Series(rounded_momentum).rank(method='average') != ranks).sum())
    assert len(features) == plan['full_rank_rows'] and len(frozen) == plan['forecast_rows']
    assert len(prices['published'][3]) == plan['sessions'] + 1
    return {'rank_changes': rank_changes, 'forecast_value_changes': value_changes,
            'max_gross_return_arithmetic_error': maximum_error,
            'rank_changes_if_analytical_prices_rounded_to_cents': rounded_changes}


def native_prefix(reference, tape, settings, design, seeds, grid, config, profile, fields):
    signal = min(seeds)
    first_execution = pd.Timestamp(tape[2][signal].next_scheduled_session.iat[0]).date()
    limited, setup = pair.gate.through(tape, settings, first_execution)
    runs = {field: pair.gate.ledger_case(field, limited, setup, design, seeds.__getitem__, grid, config, profile)
            for field in fields}
    for field, trace in runs.items():
        compact = pair.development.compact_case(trace, list(limited[3]))
        actual = json.loads(payload(compact))
        for key in ('orders_common', 'fills_common', 'daily_common'):
            expected = [row for row in reference['ledgers'][field][key]
                        if (row['date'] if isinstance(row, dict) else row[0]) <= first_execution.isoformat()]
            assert actual[key] == expected, (field, key)
        assert trace[1]['maximum_nav_error_usd'] == '0'
    price_check = pair.causal_check(runs, limited, setup, design, seeds, grid, config, profile)
    first = runs[fields[0]]
    day, security = next(row[:2] for row in first[0][2] if row[2] > 0)
    access = (*limited[:7], limited[7] - {(day, security)}, *limited[8:])
    changed = pair.gate.ledger_case(fields[0], access, setup, design, seeds.__getitem__, grid, config, profile)
    assert changed[0][1] == first[0][1]
    assert [row for row in changed[2] if row['date'] < day] == [row for row in first[2] if row['date'] < day]
    assert all(row[:2] != (day, security) for row in changed[0][2])
    assert changed[1]['maximum_nav_error_usd'] == '0'
    return {'native_prefix_through': str(first_execution), 'both_forecasts_match_frozen_orders_fills_nav': True,
            'price_shock': price_check, 'access_shock': {'date': str(day), 'security_id': security,
            'earlier_marks_and_orders_preserved': True, 'fill_removed': True}}


def paired_design(window, rule, config, seed, predictions):
    # The unshifted law and fixed-target risk draws are the same as gate.design_for.
    # Its unused Markowitz and unshifted Kelly targets are outside this pair.
    names, history = window
    law = pair.gate.replay.blocks(history, rule, recent=False)
    block, year = config['block_sessions'], config['sessions_per_year']
    factors, draws = pair.gate.replay.s06_paths.path_factors(
        history, law, block, year // block, config['selection_paths'], seed,
    )
    covariance = np.cov(law, rowvar=False, ddof=0) * (year / block)
    token = pair.gate.ledger_hash(draws.tolist())
    allocation = pair.gate.replay.allocation
    original_solve, original_minimize = allocation.solve_allocation, allocation.minimize
    retries = []
    roles = iter(predictions)

    def tighten(*args, **kwargs):
        options = {**kwargs['options'], 'ftol': 1e-14, 'maxiter': 900}
        return original_minimize(*args, **{**kwargs, 'options': options})

    def certified_solve(*args, **kwargs):
        role = next(roles)
        result = original_solve(*args, **kwargs)
        if result.status == 'solver_failed' and result.optimality_gap is not None:
            with patch.object(allocation, 'minimize', tighten):
                retried = original_solve(*args, **kwargs)
            retries.append({'role': role, 'initial_gap': result.optimality_gap,
                            'final_gap': retried.optimality_gap, 'final_status': retried.status})
            result = retried
        return result

    with patch.object(allocation, 'solve_allocation', certified_solve):
        targets, details = pair.design_directions(law, predictions, config, seed, token)
    details['certificate_retries'] = retries
    factors -= 1
    return names, history, law, covariance, targets, factors, token, details


def states_for(tape, plan, sensitivity):
    states = {'published': tape}
    if not sensitivity:
        return states
    stress = plan['optional_access']
    all_exec = [pd.Timestamp(frame.next_scheduled_session.iat[0]).date() for frame in tape[2].values()]
    budget_dates = [all_exec[i - 1] for i in stress['ordinals']]
    candidates = set.intersection(*({key for day, key in tape[7] if day == t} for t in budget_dates))
    assert candidates
    for family, pairs in stress['families'].items():
        for i, blocked in enumerate(pairs):
            unavailable = {(budget_dates[n - 1], key) for n in blocked for key in candidates}
            states[f'{family}_{i}'] = (*tape[:7], tape[7] - unavailable, *tape[8:])
    return states


def case_path(output, regime, access, role):
    return output / f'regime_{regime}-{access}-{role}.json.gz'


def summarize(plan, output, receipt, sensitivity, tail):
    def evaluate(access_weights):
        result = {}
        for role in plan['forecast_roles']:
            losses, cases = [], []
            for regime, market_weight in plan['market_weights'].items():
                for access, access_weight in access_weights.items():
                    path = case_path(output, regime, access, role)
                    row = read_checkpoint(path, receipt)
                    weight = Fraction(market_weight) * access_weight
                    loss = None if row is None else row['terminal_loss_usd']
                    cases.append({'regime': regime, 'access': access, 'weight': str(weight), 'loss_usd': loss,
                                  'checkpoint_sha256': None if row is None else digest(path)})
                    if loss is not None:
                        losses.append((Fraction(loss), weight))
            mass = sum((weight for _, weight in losses), Fraction(0))
            conditional = {}
            if mass == 1:
                for level in plan['tail_levels']:
                    var, es = tail(losses, Fraction(level))
                    conditional[level] = {'VaR_usd': str(var), 'ES_usd': str(es)}
            result[role] = {'complete_mass': str(mass), 'unresolved_mass': str(1 - mass),
                            'cases': cases, 'tail': conditional}
        prior, candidate = [result[role]['tail'] for role in plan['forecast_roles']]
        delta = {level: {key: str(Fraction(candidate[level][key]) - Fraction(prior[level][key]))
                         for key in prior[level]} for level in plan['tail_levels'] if level in prior and level in candidate}
        return {'arms': result, 'candidate_minus_control': delta}

    report = {'receipt': receipt, 'primary': evaluate({'published': Fraction(1)})}
    if sensitivity:
        mass = Fraction(plan['optional_access']['total_family_weight'])
        report['sensitivity'] = {family: evaluate({'published': 1 - mass, f'{family}_0': mass / 2,
                                                   f'{family}_1': mass / 2})
                                 for family in plan['optional_access']['families']}
    save(output / 'summary.json', report)


def replay(args):
    plan = load_json(args.protocol)
    price = runpy.run_path(str(locked(args.price_model, plan['price_model_sha256'])))
    calibration = load_json(locked(args.calibration, plan['calibration_sha256']))
    tail_source = args.calibration.with_name('assess.py')
    tail = runpy.run_path(str(tail_source))['tail']
    args.output.mkdir(parents=True, exist_ok=True)
    receipt = {'protocol_sha256': digest(args.protocol), 'runner_sha256': digest(Path(__file__)),
               'price_model_sha256': digest(args.price_model), 'calibration_sha256': digest(args.calibration),
               'tail_sha256': digest(tail_source), 'python': platform.python_version(),
               'numpy': np.__version__, 'pandas': pd.__version__, 'scipy': scipy.__version__}
    save(args.output / 'receipt.json', receipt)
    inputs, reference, settings, rule, config, profile, tape, windows, rights, preds, benchmark, clock, days, grid = load_study(plan)
    prior_forecasts = load_json(inputs['forecast_summary'])
    assert prior_forecasts['forecasts_csv_sha256'] == digest(inputs['forecast'])
    assert {str(regime['id']): regime['weight'] for regime in calibration['regimes']} == plan['market_weights']
    coeff = {name: np.array(list(values.values())) for name, values in prior_forecasts['coefficients'].items()}
    features = forecast.feature_panel(forecast.roster(pd.Timestamp(min(windows)), pd.Timestamp(max(windows))))
    ordinals = {day: i for i, day in enumerate(windows)}
    seeds = {day: plan['evaluation_seed'] + plan['evaluation_seed_stride'] * i for day, i in ordinals.items()}
    prefix_path = args.output / 'native_prefix.json'
    if prefix_path.exists():
        assert load_json(prefix_path)['receipt'] == receipt
    for regime in calibration['regimes']:
        regime_id = str(regime['id'])
        markets, modeled, price_receipt = price['replace_market'](
            tape, windows, days, benchmark, regime, rule['historical_sessions'], 5,
            calibration['access_return_threshold'],
        )
        stamps = pd.DatetimeIndex(days)
        native = benchmark.loc[stamps]
        scale = pd.Series(regime['levels'], index=stamps) / (native / native.iloc[0])
        ranks = rank_check(plan, features, windows, modeled, markets, scale, clock, coeff)
        states = states_for(markets['published'], plan, args.sensitivity)
        with tempfile.TemporaryDirectory() as temporary, localcontext() as money, threadpool_limits(limits=1):
            money.prec = 40
            memo = {}
            progress = args.output / f'regime_{regime_id}-progress.json'

            @lru_cache(maxsize=2)
            def design(day):
                if day not in memo:
                    seed = plan['selection_seed'] + ordinals[day]
                    names, history, law, covariance, targets, factors, token, summary = paired_design(
                        modeled[day], rule, config, seed, preds[day],
                    )
                    factor_path = Path(temporary) / f'{day}.npy'
                    np.save(factor_path, factors, allow_pickle=False)
                    memo[day] = names, history, law, covariance, targets, factor_path, token, summary
                    if len(memo) % 2 == 0:
                        save(progress, {'receipt': receipt, 'market': regime_id, 'last_design_date': str(day),
                                        'designs': {str(key): {'draws_sha256': val[6], 'targets': val[7]}
                                                    for key, val in sorted(memo.items())}})
                        print(f'{regime_id} prepared targets {len(memo)}/{len(windows)}', flush=True)
                names, history, law, covariance, targets, factor_path, token, _ = memo[day]
                return names, history, law, covariance, targets, np.load(factor_path, mmap_mode='r'), token

            with pair.policies(profile, config), rights.adapt():
                if not prefix_path.exists():
                    assert np.array_equal(windows[days[0]][1], modeled[days[0]][1])
                    day = days[0]
                    seed = plan['selection_seed']
                    original = pair.gate.design_for(windows[day], rule, config, seed)
                    original_targets, _ = pair.design_directions(original[2], preds[day], config, seed, original[6])
                    retained = design(day)
                    assert original[0] == retained[0] and original[6] == retained[6]
                    assert all(np.array_equal(original[i], retained[i]) for i in (1, 2, 3, 5))
                    assert all(np.array_equal(original_targets[role], retained[4][role]) for role in plan['forecast_roles'])
                    del original, original_targets, retained
                    prefix = native_prefix(reference, tape, settings, design, seeds, grid, config, profile, plan['forecast_roles'])
                    save(prefix_path, {'receipt': receipt, 'first_signal_matches_original_design_factors_digest_and_targets': True,
                                       **prefix})
                for access, scenario in states.items():
                    for role in plan['forecast_roles']:
                        path = case_path(args.output, regime_id, access, role)
                        if read_checkpoint(path, receipt) is not None:
                            continue
                        start = perf_counter()
                        try:
                            run = pair.gate.ledger_case(role, scenario, settings, design, seeds.__getitem__, grid, config, profile)
                            accounted = [row['date'] for row in run[2]]
                            complete = (accounted == days and len(run[3]) == plan['decisions']
                                        and run[0][0]['unknown'] is None
                                        and Fraction(run[1]['maximum_nav_error_usd']) == 0)
                            initial, terminal = (Fraction(run[2][i]['nav_usd']) for i in (0, -1))
                            assert initial == Fraction(plan['initial_capital_usd'])
                            record = {'receipt': receipt, 'runtime_seconds': perf_counter() - start,
                                      'status': 'complete' if complete else 'incomplete',
                                      'terminal_loss_usd': str(initial - terminal) if complete else None,
                                      'regime': regime_id, 'access': access, 'forecast': role,
                                      'market_transform': price_receipt, 'rank_invariance': ranks,
                                      'ledger': pair.development.compact_case(run, accounted)}
                            save(path, record)
                            print(f'{path.name}: {record["status"]}, {len(accounted)} marks, {record["runtime_seconds"]:.2f} s', flush=True)
                        except Exception as error:
                            save_failure(args.output, path.stem, receipt, error)
                            print(f'{path.name}: {type(error).__name__}: {error}', flush=True)
                        summarize(plan, args.output, receipt, args.sensitivity, tail)
    summarize(plan, args.output, receipt, args.sensitivity, tail)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--protocol', type=Path, default=STUDY / 'protocol.json')
    parser.add_argument('--calibration', type=Path, default=MARKET / 'calibration.json')
    parser.add_argument('--price-model', type=Path, default=MARKET / 'price_model.py')
    parser.add_argument('--output', type=Path, default=STUDY / 'checkpoints_certified')
    parser.add_argument('--sensitivity', action='store_true')
    replay(parser.parse_args())


if __name__ == '__main__':
    main()
