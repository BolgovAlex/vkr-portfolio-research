"""Compare path allocations with calendar controls on the reconciled S04 Close ledger."""

from argparse import ArgumentParser
from datetime import date, datetime, timezone
from decimal import ROUND_CEILING, ROUND_FLOOR, localcontext
import hashlib
from pathlib import Path
import platform
from unittest.mock import patch

import numpy as np
import pandas as pd
import pyarrow
import scipy
from threadpoolctl import threadpool_limits

from tools import s06_paths, s06_scenarios
from tools.data_foundation import s04_joint_2020_r5 as joint
from tools.s07 import allocation, path_allocation, path_feedback
from tools.s08 import risk
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


OUT = ROOT / 'research/stages/s09/conditional_path_2020'
PROTOCOL = OUT / 'protocol.json'
D = joint.D
ENGINE = joint.engine
VERIFIER = joint.verifier


def past_roster(signal, roster, prices, day, history_size, ranking, count):
    signal_names = signal[['security_id', 'volatility_63_annualized']].dropna()
    candidates = signal_names.merge(roster, on='security_id', validate='one_to_one')
    if ranking == 'low_volatility':
        candidates = candidates.sort_values(['volatility_63_annualized', 'security_id'])
    else:
        candidates = candidates.sort_values('security_id')
    history = prices.loc[:str(day), candidates.provider_ticker].tail(history_size)
    assert len(history) == history_size and history.index[-1].date() == day
    good = np.isfinite(history).all(axis=0) & history.gt(0).all(axis=0)
    selected = candidates.loc[candidates.provider_ticker.map(good)].head(count)
    assert len(selected) == count and len(candidates) >= count
    return tuple(selected.security_id), np.ascontiguousarray(history[selected.provider_ticker].to_numpy())


def blocks(history, rule, recent):
    horizon = rule['horizon_sessions']
    returns = history[horizon:] / history[:-horizon] - 1
    uniform = np.full(len(returns), 1 / len(returns))
    if not recent:
        (law, _), _ = s06_scenarios.joint_blocks(history, horizon, rule['recency_half_life_sessions'],
                                                rule['common_mean_shrinkage'])
        return law
    weights = np.exp2(-np.arange(len(returns) - 1, -1, -1) / rule['recency_half_life_sessions'])
    mean = (weights / weights.sum()) @ returns
    shrink = rule['common_mean_shrinkage']
    return s06_scenarios.recenter_returns(returns, uniform, (1 - shrink) * mean + shrink * mean.mean())


def model_weights(history, laws, config, profile, methods, seed, evaluation_seed):
    base_law, law = laws
    block, year = config['block_sessions'], config['sessions_per_year']
    fee = config['fee_bps_per_trade_side'] / 10000
    cap, name = config['max_equity_fraction'], config['max_name_fraction']
    covariance = np.cov(base_law, rowvar=False, ddof=0) * (year / block)
    paths, indexes = s06_paths.path_factors(history, law, block, year // block, config['selection_paths'], seed)
    assert (paths > 0).all()
    coefficients = path_allocation.gradients(paths, fee)
    annual = [0, year + 1]
    fits = {}
    for method in sorted(set(methods) - {'adaptive_kelly', 'scaled_kelly', 'scaled_markowitz'}):
        if method.startswith('path_'):
            weights, certificate = path_allocation.solve_path(
                coefficients, profile, annual, covariance, fee=fee, name_limit=name,
                equity_limit=cap, objective=method.removeprefix('path_'),
            )
        else:
            fit = allocation.solve_allocation(
                method, paths[:, -1] - 1, np.full(len(paths), 1 / len(paths)),
                max_weight=name, max_risky_weight=cap, fee_rate=fee, gamma=config['markowitz_gamma'],
            )
            assert fit.success, (method, fit.status, fit.message)
            weights = fit.weights
            certificate = {'objective_gap': float(fit.optimality_gap)} if fit.optimality_gap is not None else {}
        fits[method] = {'weights': weights, 'certificate': certificate}
    for method in sorted(set(methods) & {'scaled_kelly', 'scaled_markowitz', 'adaptive_kelly'}):
        direction = fits['kelly' if method == 'adaptive_kelly' else method.removeprefix('scaled_')]['weights']
        if method == 'adaptive_kelly':
            basket = direction / direction.sum() if direction.sum() > 1e-12 else direction.copy()
            support = path_feedback.guard_constants(history, law, basket, block, profile['drawdown_limit'])
            variance = np.sqrt(max(0, basket @ covariance @ basket))
            support['volatility_ceiling'] = profile['annual_volatility_limit'] / variance if variance else cap
            fits[method] = {'weights': basket, 'support': support}
            continue
        fits[method] = {'weights': path_allocation.scale_to_limits(direction, coefficients, profile, annual, covariance)}

    evaluation, _ = s06_paths.path_factors(
        history, base_law, block, year // block, config['evaluation_paths'], evaluation_seed,
    )
    draw_receipt = hashlib.sha256(indexes.tobytes()).hexdigest()
    for method, fit in fits.items():
        weights = fit['weights']
        fit['sample_digest'] = draw_receipt
        if method == 'adaptive_kelly':
            continue
        residual = path_allocation.risk_rows(coefficients, profile, annual, covariance, weights, cuts=False)
        fit['design_max_risk_residual'] = float(residual.max())
        if method.startswith(('path_', 'scaled_')):
            assert residual.max() <= path_allocation.EPS, (method, residual)
        nav = 1 + (evaluation - (1 + fee)) @ weights
        nav = np.column_stack([np.ones(len(nav)), np.full(len(nav), 1 - fee * weights.sum()), nav])
        loss = 1 - nav[:, -1]
        max_draw = (1 - nav / np.maximum.accumulate(nav, axis=1)).max(axis=1)
        fit['fixed_target_simulated_var'] = float(risk.empirical_var(loss, profile['var_confidence']))
        fit['fixed_target_simulated_var_upper95'] = float(
            risk.quantile_bounds(loss, profile['var_confidence'], .95).upper_one_sided
        )
        fit['fixed_target_simulated_drawdown_breach_rate'] = float(np.mean(max_draw > profile['drawdown_limit']))
        fit['estimated_annual_volatility'] = float(np.sqrt(max(0, weights @ covariance @ weights)))
    if 'path_log' in fits and 'scaled_kelly' in fits:
        terminal = coefficients[:, -1]
        log_joint = np.log1p(terminal @ fits['path_log']['weights']).mean()
        log_ray = np.log1p(terminal @ fits['scaled_kelly']['weights']).mean()
        assert log_joint >= log_ray - 1e-7
    return fits


def fit_all(plan, path, rule, decisions):
    cutoff = plan['last_price_history_date']
    calendar, roster, prices, receipts = s06_scenarios.load_frozen_inputs({**rule, 'development_end': cutoff})
    assert prices.index.max() == pd.Timestamp(cutoff)
    cases = {item['name']: {} for item in plan['cases']}
    prefix_checks = []
    for day_index, (day, signal) in enumerate(decisions.items()):
        roster_now = roster.loc[roster.signal_date.eq(str(day)), ['security_id', 'provider_ticker']]
        assert calendar.loc[:str(day), 'daily_bar_available_at_utc'].tail(rule['historical_sessions']).le(
            signal.signal_at_utc.min()
        ).all()
        for ranking in ('low_volatility', 'identifier'):
            names, history = past_roster(
                signal, roster_now, prices, day, rule['historical_sessions'], ranking, plan['name_count'],
            )
            if day_index == 0:
                future_mutation = prices.copy()
                future_mutation.loc[future_mutation.index > str(day), :] = -1.
                alternate = past_roster(
                    signal, roster_now, future_mutation, day, rule['historical_sessions'], ranking, plan['name_count'],
                )
                assert names == alternate[0]
                np.testing.assert_array_equal(history, alternate[1])
                prefix_checks.append(ranking)
            base_law = blocks(history, rule, recent=False)
            for forecast in ('historical', 'recent_mean'):
                items = [case for case in plan['cases'] if case['constitution'] == ranking and case['forecast'] == forecast]
                if not items:
                    continue
                law = blocks(history, rule, recent=True) if forecast == 'recent_mean' else base_law
                fits = model_weights(history, (base_law, law), path, path['profiles'][plan['common_profile']],
                                     [case['allocation'] for case in items], plan['seed'] + day_index,
                                     plan['evaluation_seed'] + day_index)
                for case in items:
                    fit = fits[case['allocation']]
                    cases[case['name']][day] = {'ids': names, **fit}
        print('Fitted through', day, flush=True)
    return cases, receipts, prefix_checks


def target_for(case, decision, day, nav, held, references, peak, config, profile, initial):
    weights = decision['weights']
    evidence = {'measured_signal_peak_usd': str(peak), 'stock_fraction_on_signal': float(weights.sum())}
    if case['frequency'] == 'quarterly' and day.month not in (3, 6, 9, 12):
        return None, evidence
    if case['allocation'] == 'adaptive_kelly':
        support = decision['support']
        fee = config['fee_bps_per_trade_side'] / 10000
        prior_equity = float(sum(quantity * references[key] for key, quantity in held.items()) / nav)
        floor = max((1 - profile['drawdown_limit']) * float(peak), (1 - profile['annual_loss_limit']) * float(initial))
        slack = 1 - floor / float(nav) - fee * prior_equity
        reserve = fee * support['highest_basket_multiplier']
        draw = profile['drawdown_limit']
        equity_cap = config['max_equity_fraction']
        name_cap = config['max_name_fraction']
        after_sale_reserve = 1 - fee * prior_equity
        if weights.sum() > 0:
            cap = min(
                slack / (support['worst_decline_from_entry'] + fee + reserve),
                draw * after_sale_reserve / (support['worst_fractional_peak_coefficient'] + draw * fee + reserve),
                equity_cap * after_sale_reserve / (1 + equity_cap * fee),
                name_cap * after_sale_reserve / (weights.max() + name_cap * fee),
                support['volatility_ceiling'],
            )
            weights = max(0, cap) * weights
        evidence.update(stock_fraction_on_signal=float(weights.sum()), prior_equity_fraction=prior_equity,
                        guarded_floor_usd=floor, floor_slack_fraction=slack)
    return {key: D(str(weight)) for key, weight in zip(decision['ids'], weights, strict=True)}, evidence


def nominal_orders(targets, references, held, nav, cash, fee, band):
    if targets is None:
        return []
    sales, purchases = [], []
    for key in sorted(targets.keys() | held.keys()):
        price = references[key]
        delta = D(int(nav * targets.get(key, D(0)) / price)) - held.get(key, D(0))
        if delta < 0:
            sales.append((key, delta, (price * (1 - band)).quantize(D('.01'), rounding=ROUND_CEILING)))
        elif delta > 0:
            purchases.append((key, delta, (price * (1 + band)).quantize(D('.01'), rounding=ROUND_FLOOR)))
    reserved = sum(qty * price * (1 + fee) for _, qty, price in purchases)
    scale = min(D(1), cash / reserved) if reserved else D(1)
    buys = [(key, D(int(qty * scale)), price) for key, qty, price in purchases]
    return sales + [entry for entry in buys if entry[1]]


def independent_orders(targets, references, units, nav, cash, fee, band):
    if targets is None:
        return ()
    import math
    sells, buys = [], []
    for key in sorted(set(units) | set(targets)):
        shares = int(nav * targets.get(key, D(0)) / references[key]) - units.get(key, D(0))
        if shares < 0:
            sells.append((key, shares, D(math.ceil(references[key] * (1 - band) * 100)) / 100))
        elif shares > 0:
            buys.append((key, shares, D(math.floor(references[key] * (1 + band) * 100)) / 100))
    maximum = sum(size * limit * (1 + fee) for _, size, limit in buys)
    if maximum > cash:
        buys = [(key, int(size * cash / maximum), limit) for key, size, limit in buys]
    return tuple(sells + [entry for entry in buys if entry[1]])


def replay(case, fitted, inputs, settings, config, profile, mutation=None):
    marks = inputs[0][joint.MARK].dropna()
    references = {day: {key: D(str(value)) for key, value in
                        signal.set_index('security_id').close_nominal_candidate_usd.items()}
                  for day, signal in inputs[2].items()}
    initial = D(settings['initial_capital_usd'])
    peak = initial
    previous_day = None
    diagnostics = {}
    targets_by_day = {}
    original_post = ENGINE.post_events
    band = D(settings['limit_band'])

    def observe_previous_nav(book, day, events, payments, shares, claims):
        nonlocal previous_day, peak
        if previous_day is not None and case['allocation'] == 'adaptive_kelly':
            held_value = D(0)
            for key, qty in book.state.positions.items():
                if qty:
                    value = marks.at[pd.Timestamp(previous_day), key]
                    if mutation and (previous_day, key) == mutation:
                        value *= 1.2
                    held_value += qty * D(str(value))
            previous_nav = book.state.cash + sum(claims.values()) + held_value
            peak = max(peak, previous_nav)
        previous_day = day
        return original_post(book, day, events, payments, shares, claims)

    def order(snapshot, signal, nav, cash, policy, plan, fee, *, round_limits):
        nonlocal peak
        assert round_limits and policy == case['name']
        day = signal.signal_date.iloc[0].date()
        held = {key: qty for key, qty in snapshot.positions.items() if qty}
        costs_reference = {key: snapshot.marks[key].value for key in held}
        peak = max(peak, nav)
        targets, evidence = target_for(case, fitted[day], day, nav, held, costs_reference, peak, config, profile, initial)
        diagnostics[day] = evidence
        targets_by_day[day] = targets
        limits_reference = {**costs_reference, **references[day]}
        return nominal_orders(targets, limits_reference, held, nav, cash, fee, band)

    with patch.object(ENGINE, 'post_events', observe_previous_nav), patch.object(ENGINE, 'order_batch', order):
        trace = ENGINE.replay(
            settings, inputs, start=date.fromisoformat(settings['first_session']), policy=case['name'],
            bps=settings['commission_bps_per_side'], mutation=mutation,
        )

    observed_peak = {}
    high = initial
    for day, nav, _, _ in trace[3]:
        high = max(high, nav)
        observed_peak[day] = high

    def recompute(_, plan, signal, units, closing, nav, cash, fund_ids, fee):
        day = signal.signal_date.iloc[0].date()
        targets, _ = target_for(case, fitted[day], day, nav, units, closing, observed_peak[day],
                                config, profile, initial)
        assert targets == targets_by_day[day]
        if case['allocation'] == 'adaptive_kelly':
            assert observed_peak[day] == D(diagnostics[day]['measured_signal_peak_usd'])
        return independent_orders(targets, {**closing, **references[day]}, units, nav, cash, fee, band)

    with patch.object(VERIFIER, 'recalculate_orders', recompute):
        checks, daily = VERIFIER.reconcile(case, settings, inputs, trace, {}, mutation=mutation)
    weights = [{'signal_date': day, 'security_id': key, 'target_weight': str(weight)}
               for day, targets in targets_by_day.items() if targets is not None for key, weight in targets.items()]
    return trace, checks, daily, diagnostics, weights


def collect_case(case, trace, daily, common, initial):
    dates = sorted(common)
    dates_set = set(dates)
    last = dates[-1]
    closes = np.array([float(row['nav_usd']) for row in daily if row['date'] in dates_set])
    assert len(closes) == len(dates)
    daily_returns = closes[1:] / closes[:-1] - 1
    fills = [fill for fill in trace[2] if fill[0] <= last]
    fees = sum((row[-1] for row in fills), D(0))
    traded = sum((abs(row[2]) * row[3] for row in fills), D(0))
    return {'case': case, 'common_first_mark': str(dates[0]), 'common_last_mark': str(last),
            'marks': len(closes), 'terminal_nav_usd': closes[-1], 'net_return': closes[-1] / float(initial) - 1,
            'max_drawdown': float((1 - closes / np.maximum.accumulate(closes)).max()),
            'daily_realized_annualized_volatility': float(daily_returns.std(ddof=1) * np.sqrt(252)),
            'notional_to_initial_nav': float(traded / initial), 'fees_usd': float(fees), 'fills': len(fills)}


def comparisons(summary):
    baseline = 'markowitz'
    pairs = [
        ('joint_vs_markowitz', 'path_log', baseline),
        ('joint_vs_scaled_kelly', 'path_log', 'scaled_kelly'),
        ('joint_vs_scaled_markowitz', 'path_log', 'scaled_markowitz'),
        ('kelly_vs_markowitz', 'kelly', baseline),
        ('adaptive_risk', 'adaptive_kelly', 'scaled_kelly'),
        ('joint_objective', 'path_mean', 'path_log'),
        ('constituents', 'path_log_identifier', 'path_log'),
        ('trade_frequency', 'path_log_quarterly', 'path_log'),
        ('historical_forecast', 'path_log_recent_mean', 'path_log'),
    ]
    rows = []
    for effect, treatment, control in pairs:
        a, b = summary[treatment], summary[control]
        row = {'effect': effect, 'treatment': treatment, 'control': control,
               'common_log_growth_gap': np.log(a['terminal_nav_usd'] / b['terminal_nav_usd'])}
        for key in ('net_return', 'max_drawdown', 'daily_realized_annualized_volatility',
                    'notional_to_initial_nav', 'fees_usd'):
            row[key + '_gap'] = a[key] - b[key]
        rows.append(row)
    return rows


def run(plan, check, started):
    settings = load_json(ROOT / plan['s04_protocol'])
    rule = load_json(ROOT / plan['s06_protocol'])
    path = load_json(ROOT / plan['path_protocol'])
    for key in ('first_session', 'last_signal', 'last_session'):
        assert settings[key] == plan[key]
    assert len(plan['cases']) == plan['max_cases']
    assert D(settings['commission_bps_per_side']) == D(path['fee_bps_per_trade_side'])
    inputs, _, _ = joint.study_inputs(settings)
    print('Loaded S04 session inputs', flush=True)
    profile = path['profiles'][plan['common_profile']]
    with threadpool_limits(limits=1):
        fits, price_files, prefix_checks = fit_all(plan, path, rule, inputs[2])
    traces, daily, summaries, diagnostics = {}, {}, {}, {}
    order_rows, fill_rows, weight_rows, daily_rows, risk_rows = [], [], [], [], []
    with localcontext() as context:
        context.prec = 40
        for case in plan['cases']:
            name = case['name']
            trace, checks, marks, decision_info, weights = replay(case, fits[name], inputs, settings, path, profile)
            print(name, trace[0]['last_completed_session'], checks['terminal_nav_usd'], flush=True)
            traces[name] = trace
            daily[name] = marks
            summaries[name] = {'engine': trace[0], 'independent_reconciliation': checks}
            diagnostics[name] = {str(day): data for day, data in decision_info.items()}
            daily_rows.extend({'case': name, **row} for row in marks)
            order_rows.extend((name, day, key, qty, limit) for day, _, orders in trace[1] for key, qty, limit in orders)
            fill_rows.extend((name, *row) for row in trace[2])
            weight_rows.extend({'case': name, **row} for row in weights)
            risk_rows.extend({'case': name, 'signal_date': day, 'design_draws_sha256': fit['sample_digest'],
                              **{key: val for key, val in fit.items() if key not in
                                 ('ids', 'weights', 'sample_digest', 'certificate', 'support')},
                              **fit.get('certificate', {})} for day, fit in fits[name].items())
        case = next(case for case in plan['cases'] if case['name'] == 'path_log')
        baseline = traces['path_log']
        first_buy = next(fill for fill in baseline[2] if fill[2] > 0)
        mutation = first_buy[:2]
        altered, *_ = replay(case, fits['path_log'], inputs, settings, path, profile, mutation=mutation)
        assert altered[1][0] == baseline[1][0]
        assert [row for row in altered[3] if row[0] < mutation[0]] == [row for row in baseline[3] if row[0] < mutation[0]]
        assert not any(fill[:2] == mutation for fill in altered[2])

    common = set.intersection(*(set(row['date'] for row in rows) for rows in daily.values()))
    assert min(common).isoformat() == plan['first_session']
    summary = {name: collect_case(name, trace, daily[name], common, D(settings['initial_capital_usd']))
               for name, trace in traces.items()}
    files = {
        'summary.csv': pd.DataFrame(summary.values()),
        'pairs.csv': pd.DataFrame(comparisons(summary)),
        'daily.csv': pd.DataFrame(daily_rows),
        'orders.csv': pd.DataFrame(order_rows, columns=['case', 'signal_date', 'security_id', 'quantity', 'limit_usd']),
        'fills.csv': pd.DataFrame(fill_rows, columns=['case', 'date', 'security_id', 'quantity', 'price_usd', 'fee_usd']),
        'weights.csv': pd.DataFrame(weight_rows),
        'scenario_diagnostics.csv': pd.DataFrame(risk_rows),
    }
    for name, frame in files.items():
        output = OUT / name
        generated = frame.to_csv(index=False, lineterminator='\n')
        if check:
            assert generated == output.read_text(encoding='utf-8'), name
        else:
            output.write_text(generated, encoding='utf-8', newline='\n')
    inputs_receipts, code = joint.stage_receipts(inputs[-1])
    input_files = [*inputs_receipts, *price_files, *(file_info(ROOT / plan[key]) for key in ('path_protocol', 's06_protocol')),
                   file_info(s06_scenarios.S02 / 'build_manifest.json'), file_info(s06_scenarios.S02 / 'protocol.json'),
                   file_info(PROTOCOL)]
    code_files = [*code, file_info(Path(__file__)),
                  *(file_info(Path(module.__file__)) for module in (s06_paths, s06_scenarios, path_allocation,
                                                                     allocation, path_feedback, risk))]
    report = {'run_id': plan['id'], 'status': 'complete', 'question_id': plan['question_id'], 'stage': plan['stage'],
              'protocol_id': plan['id'], 'reason_for_run': plan['reason_for_run'],
              'configuration': plan, 'seed': plan['seed'], 'evaluation_seed': plan['evaluation_seed'],
              'data_period': [str(min(common)), str(max(common))], 'fit_label_cutoff': None,
              'inputs': input_files, 'code': code_files, 'outputs': [file_info(OUT / name) for name in files],
              'environment': {'python': platform.python_version(), 'pandas': pd.__version__, 'pyarrow': pyarrow.__version__,
                              'numpy': np.__version__, 'scipy': scipy.__version__},
              'metrics': {'cases': len(traces), 'common_daily_marks': len(common),
                          'full_period_cases': sum(trace[0]['unknown'] is None for trace in traces.values())},
              'reserved_outcomes_read': False, 'strict_execution_certified': False,
              'runs': summaries, 'decision_diagnostics': diagnostics,
              'verification': {'price_history_prefix_checks': prefix_checks, 'future_quote_mutation': {
                  'date': str(mutation[0]), 'security_id': mutation[1], 'first_orders_match': True,
                  'prior_marks_match': True, 'original_fill_removed': True},
                  'independent_daily_nav_marks': sum(len(rows) for rows in daily.values())}}
    if check:
        previous = load_json(OUT / 'result.json')
        assert report == {key: value for key, value in previous.items() if key not in ('started_at', 'ended_at')}
        print('Reproduced all saved comparisons, CSVs, source receipts and validation', flush=True)
    else:
        save_json(OUT / 'result.json', {**report, 'started_at': started, 'ended_at': datetime.now(timezone.utc).isoformat()})


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument('--check', action='store_true')
    options = cli.parse_args()
    started = datetime.now(timezone.utc).isoformat()
    run(load_json(PROTOCOL), options.check, started)


if __name__ == '__main__':
    main()
