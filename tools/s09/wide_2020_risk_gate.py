"""Apply a common fixed-target risk check to wide S04 conditional executions."""

from argparse import ArgumentParser
from collections import defaultdict
from datetime import date
from decimal import localcontext
from functools import lru_cache
import json
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from tools.s09 import conditional_path_2020 as replay
from tools.s09 import dynamic_cushion_stocks_fortive as fortive
from tools.s09 import released_2020_crosscheck as released
from tools.s09.wide_2020_first_trade import ORIGIN, ledger_hash
from tools.stage_close.s03 import ROOT, file_info, load_json


OUT = ROOT / 'research/completion/wide_2020_risk_gate.json'
PROTOCOL = OUT.with_name('wide_2020_risk_gate_protocol.json')
METHODS = ('equal', 'cash', 'markowitz', 'kelly')
D = replay.D
EPS = 1e-8


def shared_inputs(settings, rule, end):
    stock, _, _ = replay.joint.study_inputs(settings)
    marks, events, signals, clocks, releases, tape, halts, trades, universe, files = stock
    signals = {day: frame for day, frame in signals.items() if day < end}
    clocks = {day: stamp for day, stamp in clocks.items() if day <= end}
    cuts = [('signal_date', '<', pd.Timestamp(end)), ('signal_date', '>=', pd.Timestamp(ORIGIN))]
    admissions = pd.read_parquet(released.ADMISSIONS, filters=cuts).merge(
        pd.read_parquet(released.WINDOWS, filters=cuts),
        on=['signal_date', 'security_id', 'provider_ticker'], validate='one_to_one',
    )
    manifest = load_json(released.MANIFEST)
    assert [file_info(released.BARS), file_info(released.WINDOWS)] == manifest['outputs']
    assert file_info(released.ADMISSIONS) in manifest['inputs']
    calendar = pd.read_csv(replay.s06_scenarios.CALENDAR, usecols=['date', 'daily_bar_available_at_utc'],
                           parse_dates=['date']).set_index('date')
    calendar['daily_bar_available_at_utc'] = pd.to_datetime(calendar.daily_bar_available_at_utc, utc=True, format='mixed')
    first = calendar.loc[:pd.Timestamp(ORIGIN)].tail(rule['historical_sessions']).index[0]
    bars = pd.read_parquet(released.BARS, filters=[('session_date', '>=', first),
                                                   ('session_date', '<=', pd.Timestamp(end))])
    windows = {}
    for day, signal in signals.items():
        names, prices = released.month_inputs(signal, pd.Timestamp(day), rule['historical_sessions'],
                                             admissions, bars, calendar)
        possible = signal[['security_id', 'close_nominal_candidate_usd']].merge(
            names, on='security_id', validate='one_to_one',
        )
        available = prices.notna().all()
        eligible = possible.loc[possible.provider_ticker.map(available) & possible.close_nominal_candidate_usd.gt(0)]
        eligible = eligible.sort_values('security_id')
        ids = tuple(eligible.security_id)
        windows[day] = (ids, prices[eligible.provider_ticker].to_numpy(copy=True))
    return (marks, events, signals, clocks, releases, tape, halts, trades, universe, files), windows


def design_for(window, rule, config, seed):
    names, history = window
    law = replay.blocks(history, rule, recent=False)
    block, days = config['block_sessions'], config['sessions_per_year']
    factors, index = replay.s06_paths.path_factors(history, law, block, days // block,
                                                  config['selection_paths'], seed)
    covariance = np.cov(law, rowvar=False, ddof=0) * (days / block)
    terminal = factors[:, -1] - 1
    fee = config['fee_bps_per_trade_side'] / 10000
    probabilities = np.full(len(terminal), 1 / len(terminal))
    targets = {}
    for name in METHODS:
        result = replay.allocation.solve_allocation(
            name, terminal, probabilities, max_weight=config['max_name_fraction'],
            max_risky_weight=config['max_equity_fraction'], fee_rate=fee, gamma=config['markowitz_gamma'],
        )
        if not result.success:
            raise RuntimeError(f'{name} allocation: {result.status}, {result.message}')
        targets[name] = result.weights
    factors -= 1
    return names, history, law, covariance, targets, factors, ledger_hash(index.tolist())


def projected(held, prices, nav, cash, orders, fee):
    """Adverse limit prices with signal marks. Sale proceeds stay unsettled."""
    results = {}
    for label in ('all_fills', 'no_sales', 'no_buys', 'no_fills'):
        units = dict(held)
        cost = D(0)
        spend = D(0)
        for key, qty, limit in orders:
            if label == 'no_fills' or (qty < 0 and label == 'no_sales') or (qty > 0 and label == 'no_buys'):
                continue
            units[key] = units.get(key, D(0)) + qty
            assert units[key] >= 0
            commission = abs(qty) * limit * fee
            cost += qty * (limit - prices[key]) + commission
            if qty > 0:
                spend += qty * limit + commission
        assert cost >= 0 and spend <= cash and nav - cost > 0
        results[label] = {
            'weights': {key: float(quantity * prices[key] / (nav - cost))
                        for key, quantity in units.items() if quantity},
            'nav_after_marked_cost': nav - cost, 'settled_cash_after': cash - spend,
        }
    return results


def array_weights(names, positions):
    missing = positions.keys() - set(names)
    return None if missing else np.asarray([positions.get(name, 0.) for name in names])


def risk_stats(changes, weights, covariance, profile):
    """Risk of holding already-paid positions from the marked capital after a trade."""
    terminal = -changes[:, -1]
    peak = np.maximum.accumulate(np.maximum(changes, 0.), axis=1)
    gap = ((1 - profile['drawdown_limit']) * peak - changes).max(axis=1)
    drawdown = (peak - changes) / (1 + peak)
    confidence = profile['var_confidence']
    vol = float(np.sqrt(max(0., weights @ covariance @ weights)))
    expected_shortfall = replay.path_allocation.tail_average(terminal, confidence)
    drawdown_tail = replay.path_allocation.tail_average(gap, 1 - profile['drawdown_breach_budget'])
    return {
        'var': replay.risk.empirical_var(terminal, confidence),
        'var_upper_95': replay.risk.quantile_bounds(terminal, confidence, .95).upper_one_sided,
        'expected_shortfall': expected_shortfall,
        'tail_drawdown_constraint_value': drawdown_tail,
        'drawdown_breach_frequency': float((drawdown.max(axis=1) > profile['drawdown_limit']).mean()),
        'annualized_volatility': vol,
        'risky_weight': float(weights.sum()), 'largest_weight': float(weights.max(initial=0.)),
    }


def admissible(row, profile, config, *, independent):
    return (row['expected_shortfall'] <= profile['annual_loss_limit'] + EPS
            and row['tail_drawdown_constraint_value'] <= profile['drawdown_limit'] + EPS
            and row['annualized_volatility'] <= profile['annual_volatility_limit'] + EPS
            and row['risky_weight'] <= config['max_equity_fraction'] + EPS
            and row['largest_weight'] <= config['max_name_fraction'] + EPS
            and (not independent or row['var_upper_95'] <= profile['annual_loss_limit'] + EPS))


def assess(factors, names, covariance, states, profile):
    report = {}
    for label, state in states.items():
        weights = array_weights(names, state['weights'])
        if weights is None:
            report[label] = {'missing_held_history': sorted(state['weights'].keys() - set(names))}
            continue
        distinct = next((source for source in report if states[source]['weights'] == state['weights']), None)
        summary = report[distinct] if distinct else risk_stats(factors @ weights, weights, covariance, profile)
        report[label] = {**summary, 'projected_nav_usd': str(state['nav_after_marked_cost']),
                         'projected_settled_cash_usd': str(state['settled_cash_after'])}
    return report


def all_admissible(rows, profile, config, independent):
    return all('missing_held_history' not in row and admissible(row, profile, config, independent=independent)
               for label, row in rows.items() if label != 'no_fills')


def choose_orders(context, profile, config, method, held, prices, nav, cash, fee, band, grid, evaluation_seed):
    names, history, law, covariance, targets, design, digest = context
    raw = targets[method]
    current = projected(held, prices, nav, cash, [], fee)
    current_stats = assess(design, names, covariance, {'current': current['no_fills']}, profile)['current']
    trials = []
    chosen = None
    last = None
    for alpha in grid:
        weights = {key: D(str(alpha * value)) for key, value in zip(names, raw, strict=True)}
        orders = replay.nominal_orders(weights, prices, held, nav, cash, fee, band)
        if last == orders:
            continue
        last = orders
        states = projected(held, prices, nav, cash, orders, fee)
        checks = assess(design, names, covariance, states, profile)
        passed = all_admissible(checks, profile, config, False)
        trials.append({'fraction': alpha, 'orders': len(orders), 'design_pass': passed})
        if passed:
            chosen = alpha, weights, orders, states, checks
            break

    evaluation = None
    status = 'no_supported_order_batch_reduce_only'
    if chosen is not None:
        alpha, weights, orders, states, design_stats = chosen
        evaluation = independent_assess(names, history, law, covariance, states, profile, config, evaluation_seed)
        if all_admissible(evaluation, profile, config, True):
            status = 'passed_design_and_independent_checks'
        else:
            status = 'independent_check_failed_reduce_only'
    if status != 'passed_design_and_independent_checks':
        alpha = 0.
        weights = {key: D(0) for key in held}
        orders = replay.nominal_orders(weights, prices, held, nav, cash, fee, band)
        design_stats = assess(design, names, covariance, projected(held, prices, nav, cash, orders, fee), profile)
    for rows, independent in ((design_stats, False), (evaluation or {}, True)):
        for row in rows.values():
            row['passes_fixed_target_profile'] = ('missing_held_history' not in row
                                                   and admissible(row, profile, config, independent=independent))
    for row in design_stats.values():
        if 'projected_nav_usd' in row:
            marked = D(row['projected_nav_usd'])
            change = 1. - float(marked / nav)
            row['projected_transition_cost_usd'] = str(nav - marked)
            row['signal_basis_var_diagnostic'] = change + (1. - change) * row['var']
    return weights, orders, {
        'status': status, 'selection_draws_sha256': digest, 'submitted_fraction': alpha,
        'raw_equity_fraction': float(raw.sum()), 'before_trade_risk': current_stats,
        'design_grid': trials, 'submitted_design_states': design_stats,
        'independent_candidate_before_fallback': evaluation,
        'signal_positions': {key: str(qty) for key, qty in sorted(held.items())},
        'settled_cash_on_signal_usd': str(cash), 'signal_nav_usd': str(nav),
    }


def independent_assess(names, history, law, covariance, states, profile, config, seed):
    block, days = config['block_sessions'], config['sessions_per_year']
    count, chunk = config['evaluation_paths'], 256
    vectors = {label: array_weights(names, row['weights']) for label, row in states.items()}
    used = {k: v for k, v in vectors.items() if v is not None and v.any()}
    results = {}
    changes = []
    if used:
        matrix = np.column_stack(list(used.values()))
        for index, left in enumerate(range(0, count, chunk)):
            sample, _ = replay.s06_paths.path_factors(history, law, block, days // block,
                                                             min(chunk, count - left), seed + index)
            sample -= 1
            changes.append(sample @ matrix)
        paths = np.concatenate(changes)
        for index, (label, vector) in enumerate(used.items()):
            results[label] = risk_stats(paths[:, :, index], vector, covariance, profile)
    flat = np.zeros((count, days))
    for label, vector in vectors.items():
        if vector is None:
            results[label] = {'missing_held_history': sorted(states[label]['weights'].keys() - set(names))}
        elif not vector.any():
            results[label] = risk_stats(flat, vector, covariance, profile)
    return results


def positions_after_fills(inputs, trace, opportunities):
    """Recover marked quantities without using a later close in signal decisions."""
    marks, events = inputs[:2]
    positions = defaultdict(D)
    fills_by_day = defaultdict(list)
    for fill in trace[2]:
        fills_by_day[fill[0]].append(fill)
    for day, nav, position_count, _ in trace[3]:
        for key, event in events.get(day, {}).items():
            if positions[key]:
                positions[key] *= D(str(event.split_ratio))
        for _, key, qty, _, _ in fills_by_day[day]:
            positions[key] += qty
        held = {key: qty for key, qty in positions.items() if qty}
        assert len(held) == position_count
        if day in opportunities:
            closing = marks.loc[pd.Timestamp(day), replay.joint.MARK]
            weights = {key: float(qty * D(str(closing[key])) / nav) for key, qty in held.items()}
            yield day, {'weights': weights, 'positions': {key: str(qty) for key, qty in sorted(held.items())},
                        'nav_usd': str(nav)}


def ledger_case(method, inputs, settings, design_at, validation_seed, grid, config, profile):
    decisions = {}
    references = {day: {key: D(str(value)) for key, value in frame.set_index('security_id').close_nominal_candidate_usd.items()}
                  for day, frame in inputs[2].items()}
    band = D(settings['limit_band'])

    def order(snapshot, signal, nav, cash, policy, plan, fee, *, round_limits):
        assert round_limits and policy == method
        day = signal.signal_date.iloc[0].date()
        held = {key: qty for key, qty in snapshot.positions.items() if qty}
        prices = {**references[day], **{key: snapshot.marks[key].value for key in held}}
        weights, orders, audit = choose_orders(design_at(day), profile, config, method, held, prices,
                                                 nav, cash, fee, band, grid, validation_seed(day))
        decisions[day] = weights, audit
        return orders

    def recalc(case, plan, signal, held, closing, nav, cash, fund_ids, fee):
        day = signal.signal_date.iloc[0].date()
        weights, audit = decisions[day]
        assert abs(D(audit['signal_nav_usd']) - nav) < D('1e-22')
        assert abs(D(audit['settled_cash_on_signal_usd']) - cash) < D('1e-22')
        assert {key: D(qty) for key, qty in audit['signal_positions'].items()} == held
        return replay.independent_orders(weights, {**references[day], **closing}, held, nav, cash, fee, band)

    with patch.object(replay.ENGINE, 'order_batch', order):
        trace = replay.ENGINE.replay(settings, inputs, start=ORIGIN, policy=method,
                                     bps=settings['commission_bps_per_side'])
    with patch.object(replay.VERIFIER, 'recalculate_orders', recalc):
        accounting, reconciled = replay.VERIFIER.reconcile({'name': method}, settings, inputs, trace, {})
    signal_for_execution = {
        pd.Timestamp(inputs[2][day].next_scheduled_session.iloc[0]).date(): day for day in decisions
    }
    for execution, position in positions_after_fills(inputs, trace, signal_for_execution):
        day = signal_for_execution[execution]
        names, history, law, covariance, _, design, _ = design_at(day)
        states = {'achieved': {'weights': position['weights'], 'nav_after_marked_cost': D(position['nav_usd']),
                               'settled_cash_after': next(row['settled_cash_usd'] for row in reconciled
                                                           if row['date'] == execution)}}
        risk = independent_assess(names, history, law, covariance, states, profile, config, validation_seed(day))
        decisions[day][1]['after_trade'] = {
            'execution_session': execution.isoformat(), **position, 'independent_risk': risk['achieved'],
            'fixed_target_passed': all_admissible(risk, profile, config, True),
        }
    return trace, accounting, reconciled, decisions


def summarize_case(run, common):
    trace, accounting, daily, decisions = run
    summary, orders, fills, _ = trace
    return {
        'last_mark': summary['last_completed_session'], 'stop': summary['unknown'],
        'reconciled_marks': len(daily), 'common_marks': len(common),
        'nav_on_common_last_mark_usd': str(next(row['nav_usd'] for row in daily if row['date'] == common[-1])),
        'execution_refusals_full_trace': summary['refusals'], 'fills_on_common_dates': sum(fill[0] in common for fill in fills),
        'fees_on_common_dates_usd': str(sum((fill[-1] for fill in fills if fill[0] in common), D(0))),
        'accounting_full_own_trace': accounting,
        'orders_sha256': ledger_hash(orders), 'fills_sha256': ledger_hash(fills),
        'daily_sha256': ledger_hash(daily),
        'decisions': {day.isoformat(): {**audit, 'target_weight_after_gate': {key: str(value) for key, value in weights.items() if value}}
                      for day, (weights, audit) in decisions.items()},
    }


def through(inputs, settings, end):
    marks, events, signals, clocks, *rest = inputs
    restricted = {day: frame for day, frame in signals.items()
                  if pd.Timestamp(frame.next_scheduled_session.iloc[0]).date() <= end}
    dates = {day: time for day, time in clocks.items() if day <= end}
    return ((marks, events, restricted, dates, *rest),
            {**settings, 'last_session': end.isoformat(), 'last_signal': max(restricted).isoformat()})


def fortive_inputs(inputs):
    terms = load_json(fortive.PLAN)['terms']
    notice = fortive.NOTICE.read_text(encoding='utf-8')
    assert '$0.07 per share of its common stock' in notice and 'March 27, 2020' in notice
    source = pd.read_csv(fortive.CONSENSUS, dtype=str)
    row, = source.loc[source.provider_symbol.eq(terms['ticker']) & source.ex_date.eq(terms['ex_date'])].itertuples()
    assert row.digrin_pay_dates == row.dividendhistory_pay_dates == terms['pay_date']
    support = [row.digrin_source_file, row.dividendhistory_source_file]
    assert [file_info(ROOT / path)['sha256'] for path in support] == [row.digrin_sha256, row.dividendhistory_sha256]
    day, key = date.fromisoformat(terms['ex_date']), terms['security_id']
    marks, events, *rest = inputs
    unresolved = events[day][key]
    assert unresolved.cash_failure and not unresolved.basis_failure and unresolved.split_ratio == 1
    assert not unresolved.cash_usd and pd.isna(unresolved.payable_on)
    assert marks.loc[(pd.Timestamp(day), key), replay.joint.MARK] > 0
    known = unresolved._replace(cash_failure=False, cash_usd=terms['amount_usd'],
                                payable_on=pd.Timestamp(terms['pay_date']),
                                event_evidence=terms['issuer_notice'], event_status='fortive_confirmed_issuer_dividend')
    return ((marks, {**events, day: {**events[day], key: known}}, *rest),
            {**terms, 'support_files': support})


def run():
    protocol = load_json(PROTOCOL)
    plan = load_json(replay.PROTOCOL)
    settings = load_json(ROOT / plan['s04_protocol'])
    config = load_json(ROOT / plan['path_protocol'])
    rule = load_json(ROOT / plan['s06_protocol'])
    end = date.fromisoformat(protocol['last_session'])
    inputs, windows = shared_inputs(settings, rule, end)
    settings = {**settings, 'last_session': str(end), 'last_signal': str(max(inputs[2]))}
    index = {day: i for i, day in enumerate(windows)}

    @lru_cache(maxsize=2)
    def design_at(day):
        return design_for(windows[day], rule, config, protocol['selection_seed'] + index[day])

    def validation_seed(day):
        return protocol['evaluation_seed'] + 100 * index[day]

    def evaluate(profile_name, tape):
        profile = config['profiles'][profile_name]
        runs = {}
        restriction = end
        for method in METHODS:
            candidate, account_config = through(tape, settings, restriction)
            runs[method] = ledger_case(method, candidate, account_config, design_at, validation_seed,
                                       protocol['grid'], config, profile)
            stopped = runs[method][0][0]['unknown']
            if stopped:
                restriction = min(restriction, date.fromisoformat(stopped['day']))
            print(profile_name, method, runs[method][0][0]['last_completed_session'],
                  stopped and stopped['reason'], flush=True)
        shared = sorted(set.intersection(*(set(row['date'] for row in output[2]) for output in runs.values())))
        assert shared == [day for day in tape[3] if day <= shared[-1]]
        return {
            'first_common_mark': shared[0].isoformat(), 'last_common_mark': shared[-1].isoformat(),
            'common_marks': len(shared),
            'first_blocked_session': min((run[0][0]['unknown']['day'] for run in runs.values()
                                          if run[0][0]['unknown']), default=None),
            'methods': {name: summarize_case(run, shared) for name, run in runs.items()},
        }, runs

    result = {}
    with localcontext() as context, threadpool_limits(limits=1):
        context.prec = 40
        for profile_name in protocol['profiles']:
            result[profile_name], original = evaluate(profile_name, inputs)
            if profile_name == protocol['overlay_profile']:
                corrected, evidence = fortive_inputs(inputs)
                alternative, corrected_runs = evaluate(profile_name, corrected)
                day = date.fromisoformat(evidence['ex_date'])
                for method in METHODS:
                    before, after = original[method][0], corrected_runs[method][0]
                    for series in (1, 2, 3):
                        assert [row for row in before[series] if row[0] < day] == [
                            row for row in after[series] if row[0] < day]
                alternative['unchanged_prefix_before_event'] = True
                result['confirmed_ftv_dividend'] = {'profile': profile_name, 'action': evidence, **alternative}
    stock_inputs, stock_code = replay.joint.stage_receipts(inputs[-1])
    return {
        'scope': protocol['purpose'], 'profiles': result,
        'signal_coverage': {day.isoformat(): len(data[0]) for day, data in windows.items()},
        'inputs': [*stock_inputs, *map(file_info, (PROTOCOL, replay.PROTOCOL, ROOT / plan['path_protocol'],
                   ROOT / plan['s06_protocol'], released.BARS, released.WINDOWS, released.ADMISSIONS,
                   released.MANIFEST, replay.s06_scenarios.CALENDAR, fortive.PLAN, fortive.NOTICE,
                   fortive.CONSENSUS, *(ROOT / path for path in evidence['support_files'])))],
        'code': [*stock_code, *[file_info(Path(module.__file__)) for module in (
            replay, replay.path_allocation, replay.risk, replay.s06_paths, replay.s06_scenarios, replay.allocation,
            released)], file_info(Path(__file__))],
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--output', type=Path, default=OUT)
    args = parser.parse_args()
    payload = json.dumps(run(), ensure_ascii=False, indent=2, allow_nan=False) + '\n'
    if args.check:
        assert args.output.read_text() == payload, args.output
        print('PASS: wide risk gate report reproduced')
    else:
        args.output.write_text(payload)


if __name__ == '__main__':
    main()
