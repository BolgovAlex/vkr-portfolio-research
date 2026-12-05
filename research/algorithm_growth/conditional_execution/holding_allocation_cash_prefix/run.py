"""Провести два фиксированных первых пакета через штатный денежный префикс М05."""

from argparse import ArgumentParser
from collections import Counter
from datetime import date
from decimal import Decimal as D, localcontext
from fractions import Fraction
from functools import lru_cache
from hashlib import sha256
from inspect import getfile
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

import replay as annual
from research.algorithm_growth.conditional_execution.holding_allocation_growth_floor.constrained import allocate


HERE = Path(__file__).resolve().parent
PROTOCOL_SHA256 = '9ef97a875affb0e7883e1488f0c136853446705a0b6bb15a745d786fad4e9bf1'
GATE, DEVELOPMENT = annual.GATE, annual.DEVELOPMENT
FIRST, SECOND, END = date(2020, 12, 31), date(2021, 1, 29), date(2021, 2, 1)
EXECUTIONS = {FIRST: date(2021, 1, 4), SECOND: END}
ARMS = ('uniform', 'growth_floor')
PASS = 'passed_design_and_independent_checks'


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def inputs(protocol):
    plan = annual.paired.load_json(annual.HERE / 'protocol.json')
    assert (FIRST.isoformat(), protocol['regime'], protocol['risk_profile']) == (plan['origin'], 1, 'conservative')
    end_of_native = date.fromisoformat(plan['terminal'])
    settings, config, rule, seeds = annual.STRESS.annual.execution_settings(annual.paired.load_json(annual.STRESS.PROTOCOL))
    assert D(settings['initial_capital_usd']) == D(protocol['starting_nav_usd'])
    assert D(str(settings['commission_bps_per_side'])) == D(protocol['fee_bps'])
    assert (config['selection_paths'], config['evaluation_paths'], config['sessions_per_year']) == (768, 4096, 252)
    profile = config['profiles'][protocol['risk_profile']]
    assert Fraction(str(profile['var_confidence'])) == Fraction(plan['profiles'][protocol['risk_profile']]['confidence'])
    assert D(str(profile['annual_loss_limit'])) * D(protocol['starting_nav_usd']) == D(plan['profiles'][protocol['risk_profile']]['loss_limit_usd'])

    price_plan = annual.price_model.load_plan()
    benchmark, benchmark_hash = annual.price_model.benchmark(price_plan)
    calibration = annual.price_model.calibration(price_plan, benchmark, benchmark_hash)
    calibration_path = annual.HERE / 'calibration.json'
    assert digest(calibration_path) == plan['market_calibration_sha256']
    assert calibration == annual.paired.load_json(calibration_path)

    # Принятая подготовка прав проверяет события всего 2021 года до обрезки ленты
    source, windows, rights, source_module = annual.native_inputs(FIRST, end_of_native, rule)
    dates = annual.STRESS.annual.exchange_dates(FIRST, plan['sessions'], 0)
    assert dates[-1] == end_of_native and list(source[3]) == list(dates) and set(source[2]) == set(windows)
    regime = calibration['regimes'][protocol['regime']]
    markets, models, _ = annual.price_model.replace_market(
        source, windows, dates, benchmark, regime, rule['historical_sessions'],
        price_plan['access_rolling_sessions'], calibration['access_return_threshold'],
    )
    tape, settings = GATE.through(markets[annual.price_model.ACCESS[0]], {**settings, 'first_session': str(FIRST)}, END)
    assert {signal: pd.Timestamp(frame.next_scheduled_session.iloc[0]).date() for signal, frame in tape[2].items()} == EXECUTIONS
    assert list(tape[3]) == [day for day in dates if day <= END] and annual.price_model.ACCESS[0] == 'published'
    ordinal = {day: index for index, day in enumerate(windows)}
    selection_seed = {day: seeds['selection_seed'] + ordinal[day] for day in EXECUTIONS}
    evaluation_seed = {day: seeds['evaluation_seed'] + 100 * ordinal[day] for day in EXECUTIONS}
    evidence = {
        'native_annual_protocol_sha256': digest(annual.HERE / 'protocol.json'),
        'market_calibration_sha256': digest(calibration_path), 'benchmark_sha256': benchmark_hash,
        'native_replay_sha256': digest(Path(getfile(annual))), 'nominal_year_sha256': digest(Path(getfile(source_module))),
        'ledger_gate_sha256': digest(Path(getfile(GATE))), 'development_sha256': digest(Path(getfile(DEVELOPMENT))),
        'regime': protocol['regime'], 'access': 'base', 'prefix_modeled_market_gross': regime['levels'][len(tape[3]) - 1],
        'execution_pairs': {str(day): str(execution) for day, execution in EXECUTIONS.items()},
        'calendar': [str(day) for day in tape[3]], 'risk_profile': profile,
        'design_paths': config['selection_paths'], 'independent_paths': config['evaluation_paths'],
        'target_cap': protocol['target_equity_cap'],
    }
    return tape, settings, {day: models[day] for day in EXECUTIONS}, rights, config, rule, seeds['grid'], profile, selection_seed, evaluation_seed, evidence


def first_packets(context, profile, config, prices, nav, cash, fee, band, grid, seed, choose):
    names, history, law, covariance, _, factors, selection_hash = context
    weights, orders, native = choose(context, profile, config, 'equal', {}, prices, nav, cash, fee, band, grid, seed)
    report = {'native': native, 'native_orders': orders, 'native_target_weight_sum': sum(weights.values()),
              'native_marked_usd': sum(q * prices[key] for key, q, _ in orders), 'scenario_names': len(names)}
    if native['status'] != PASS or not orders:
        return {}, {'status': 'blocked_no_admissible_native_equal_batch', **report}
    assert all(q > 0 and q == int(q) for _, q, _ in orders)
    assert tuple(orders) == GATE.replay.independent_orders(weights, prices, {}, nav, cash, fee, band)
    assert orders == GATE.replay.nominal_orders(weights, prices, {}, nav, cash, fee, band)

    roster = [key for key, _, _ in orders]
    unsupported = sorted(set(roster) - set(names))
    if unsupported:
        return {}, {'status': 'blocked_missing_scenario_coverage', 'unsupported_names': unsupported, **report}
    original = [int(q) for _, q, _ in orders]
    marks = [prices[key] for key in roster]
    limits = [limit for _, _, limit in orders]
    costs = [limit * (1 + fee) - mark for limit, mark in zip(limits, marks, strict=True)]
    assert min(costs) >= 0 and sum(q * limit * (1 + fee) for q, limit in zip(original, limits, strict=True)) <= cash
    uniform = [3 * q // 4 for q in original]
    budget = sum(q * mark for q, mark in zip(uniform, marks, strict=True))
    report.update(marked_budget_usd=budget, native_quantity_counts=dict(sorted(Counter(original).items())))
    if budget <= 0:
        return {}, {'status': 'blocked_empty_scaled_uniform_batch', **report}

    columns = [names.index(key) for key in roster]
    net_returns = factors[:, -1, columns] - [float(cost / mark) for cost, mark in zip(costs, marks, strict=True)]
    try:
        fit = allocate(np.atleast_2d(np.cov(law[:, columns], rowvar=False, ddof=1)),
                       net_returns, nav, roster, marks, original, uniform)
    except (RuntimeError, ValueError) as error:
        return {}, {'status': 'blocked_growth_floor_uncertified', 'reason': str(error), **report}
    assert Fraction(fit['target_marked_notional']) == Fraction(budget)
    rounded = fit['rounding']
    selected, = [row for row in rounded['candidates'] if row['mix_fraction'] == rounded['selected_mix_fraction']]
    assert selected['lots'] == fit['lots'] and selected['feasible'] and selected['design_growth_gap'] >= 0
    report['growth_floor_optimization'] = fit
    report['names'] = [{'security_id': key, 'native_lots': q, 'maximum_lots': fit['lot_caps'][key],
                        'signal_mark_usd': mark, 'limit_usd': limit, 'transition_cost_per_lot_usd': cost}
                       for key, q, mark, limit, cost in zip(roster, original, marks, limits, costs, strict=True)]

    admitted, package_reports = {}, {}
    report['packages'] = package_reports
    for arm, lots in zip(ARMS, (uniform, fit['lots']), strict=True):
        batch = [(key, D(q), limit) for key, q, limit in zip(roster, lots, limits, strict=True) if q]
        marked = sum(q * prices[key] for key, q, _ in batch)
        reserve = sum(q * limit * (1 + fee) for _, q, limit in batch)
        assert 0 <= budget - marked <= budget * D('0.001') and reserve <= cash
        assert all(0 <= q <= fit['lot_caps'][key] for key, q in zip(roster, lots, strict=True))
        # Середина целого лота кодирует заявки для двух штатных генераторов
        encoding = {key: (q + D('0.5')) * prices[key] / nav for key, q, _ in batch}
        assert GATE.replay.nominal_orders(encoding, prices, {}, nav, cash, fee, band) == batch
        assert GATE.replay.independent_orders(encoding, prices, {}, nav, cash, fee, band) == tuple(batch)
        states = GATE.projected({}, prices, nav, cash, batch, fee)
        design = GATE.assess(factors, names, covariance, states, profile)
        independent = GATE.independent_assess(names, history, law, covariance, states, profile, config, seed)
        design_pass = GATE.all_admissible(design, profile, config, False)
        independent_pass = GATE.all_admissible(independent, profile, config, True)
        audit = {
            'status': PASS if design_pass and independent_pass else 'fixed_batch_failed_risk_admission',
            'selection_draws_sha256': selection_hash, 'signal_positions': {}, 'signal_nav_usd': str(nav),
            'settled_cash_on_signal_usd': str(cash), 'design_states': design, 'independent_states': independent,
            'design_pass': design_pass, 'independent_pass': independent_pass,
        }
        package_reports[arm] = {**audit, 'orders': batch, 'marked_usd': marked, 'reserved_usd': reserve,
                                'signal_share_of_nav': marked / nav, 'two_order_generators_match': True}
        if design_pass and independent_pass:
            admitted[arm] = (encoding, batch, audit)
    status = 'admitted'
    if len(admitted) != len(ARMS):
        status = 'blocked_fixed_batch_risk_admission'
    elif admitted[ARMS[0]][1] == admitted[ARMS[1]][1]:
        status = 'blocked_no_distinct_growth_floor_batch'
    return admitted, {'status': status, **report}


def execution_records(tape, trace, daily):
    marks, events, _, _, _, _, halts, trading, *_ = tape
    filled = {(fill[0], fill[1]): fill for fill in trace[2]}
    completed = {row['date'] for row in daily}
    records, refusals = {}, Counter()
    for signal, _, orders in trace[1]:
        day = EXECUTIONS[signal]
        source = marks.loc[pd.Timestamp(day)][GATE.replay.joint.MARK].dropna()
        rows = []
        for key, q, limit in orders:
            quote = D(str(source[key])) if key in source else None
            trade = filled.get((day, key))
            event = events.get(day, {}).get(key)
            if day not in completed:
                status = 'execution_not_reached'
            elif trade is not None:
                assert trade[2] == q and trade[3] == quote
                status = 'filled'
            elif (day, key) in halts:
                status = 'source_halt_at_close'
            elif (day, key) not in trading:
                status = 'no_independent_positive_volume_on_session'
            elif quote is None or (event is not None and (event.basis_failure or event.cash_failure or event.split_ratio != 1)):
                status = 'unknown_price_or_event'
            elif (q > 0 and quote > limit) or (q < 0 and quote < limit):
                status = 'outside_presubmitted_limit'
            else:
                status = 'insufficient_settled_cash'
            if status not in ('filled', 'execution_not_reached'):
                refusals[status] += 1
            rows.append({'security_id': key, 'lots': q, 'limit_usd': limit, 'modeled_close_usd': quote,
                         'native_trade_access': (day, key) in trading, 'source_halt': (day, key) in halts,
                         'fee_usd': trade[4] if trade is not None else None, 'status': status})
        records[str(signal)] = {'scheduled_close': str(day), 'orders': rows,
                                'status_counts': dict(sorted(Counter(row['status'] for row in rows).items()))}
    assert dict(refusals) == trace[0]['refusals']
    return records


def pack_book(account, tape):
    trace, accounting, daily, decisions = account
    assert D(accounting['maximum_nav_error_usd']) == 0
    dates = [row['date'] for row in daily]
    assert dates == list(tape[3])[:len(dates)]
    positions = dict(GATE.positions_after_fills(tape, trace, set(dates)))
    decisions_out = {}
    for signal, (weights, audit) in decisions.items():
        assert {key: D(q) for key, q in audit['signal_positions'].items()} == {
            key: D(q) for key, q in positions[signal]['positions'].items()}
        decisions_out[str(signal)] = dict(audit)
        if signal == FIRST:
            decisions_out[str(signal)]['order_encoding'] = 'half_lot_above_integer_used_only_to_rebuild_orders'
        else:
            decisions_out[str(signal)]['native_target_weights'] = {key: value for key, value in weights.items() if value}

    checkpoints, rights, sales = {}, [], {}
    previous = {}
    for row in daily:
        day = row['date']
        held = positions[day]['positions']
        assert len(held) == row['position_count']
        assert sum(row[field] for field in ('settled_cash_usd', 'unsettled_sales_usd',
                   'dividend_receivables_usd', 'marked_positions_usd')) == row['nav_usd']
        for key, event in sorted(tape[1].get(day, {}).items()):
            if key in previous:
                assert not event.basis_failure and not event.cash_failure
                rights.append({'date': day, 'security_id': key, 'event_type': event.event_type,
                               'status': event.event_status, 'opening_lots': previous[key],
                               'cash_per_share_usd': str(event.cash_usd) if event.cash_usd else '0',
                               'payable_on': event.payable_on.date() if event.cash_usd else None,
                               'split_ratio': str(event.split_ratio)})
        if day in (FIRST, EXECUTIONS[FIRST], SECOND, END):
            checkpoints[str(day)] = {**row, 'positions': held}
        previous = held
    for day, key, lots, price, fee in trace[2]:
        if lots < 0:
            release = tape[4][day]
            sales.setdefault(str(release), []).append({'execution_day': day, 'security_id': key,
                                                        'net_sale_receivable_usd': -lots * price - fee})
    still_unsettled = sum((row['net_sale_receivable_usd'] for release, rows in sales.items()
                            if release > str(dates[-1]) for row in rows), D(0))
    assert still_unsettled == daily[-1]['unsettled_sales_usd']
    assert sum((abs(q) * price for _, _, q, price, _ in trace[2]), D(0)) == D(accounting['traded_notional_usd'])
    assert sum((fee for _, _, _, _, fee in trace[2]), D(0)) == D(accounting['fees_usd'])
    return {'engine': trace[0], 'accounting': accounting, 'daily': daily, 'checkpoints': checkpoints,
            'decisions': decisions_out, 'execution': execution_records(tape, trace, daily), 'fills': trace[2],
            'dated_rights': rights, 'sale_proceeds_by_release': sales}


def run():
    protocol_path = HERE / 'protocol.json'
    assert digest(protocol_path) == PROTOCOL_SHA256
    protocol = json.loads(protocol_path.read_bytes())
    prerequisite = HERE.parent / 'holding_allocation_growth_precision/result.json'
    assert digest(prerequisite) == protocol['prerequisite_result_sha256']
    assert json.loads(prerequisite.read_bytes())['conditional_precision_supports_short_cash_test'] is True
    initial, fee, cap = D(protocol['starting_nav_usd']), D(protocol['fee_bps']) / 10000, D(protocol['target_equity_cap'])
    with localcontext() as money, threadpool_limits(limits=1), TemporaryDirectory() as work:
        money.prec = 40
        tape, settings, windows, rights, config, rule, grid, profile, selection_seed, evaluation_seed, evidence = inputs(protocol)
        band = D(settings['limit_band'])
        retries, scenarios = [], {}

        @lru_cache(maxsize=2)
        def design_at(day):
            names, history, law, covariance, targets, factors, selection_hash = annual.year.retry_certified_design(
                windows[day], rule, config, selection_seed[day], retries,
            )
            path = Path(work) / f'{day}.npy'
            np.save(path, factors, allow_pickle=False)
            scenarios[str(day)] = {'roster_count': len(names), 'selection_sha256': selection_hash,
                                   'selection_seed': selection_seed[day], 'evaluation_seed': evaluation_seed[day],
                                   'law_sha256': sha256(law.astype('<f8', copy=False).tobytes()).hexdigest()}
            return names, history, law, covariance, targets, np.load(path, mmap_mode='r', allow_pickle=False), selection_hash

        native_choose = annual.bounded_orders(profile, config, {seed: day for day, seed in evaluation_seed.items()}, cap, grid)
        prices = {key: D(str(value)) for key, value in tape[2][FIRST].set_index('security_id').close_nominal_candidate_usd.items()}
        report = {'protocol_sha256': PROTOCOL_SHA256, 'prerequisite_result_sha256': protocol['prerequisite_result_sha256'],
                  'source': evidence, 'scenarios': scenarios, 'solver_retries': retries}
        with rights.adapt(), patch.object(GATE, 'ORIGIN', FIRST), patch.object(
                GATE, 'independent_assess', DEVELOPMENT.active_independent_assess):
            first, receipt = first_packets(design_at(FIRST), profile, config, prices, initial, initial,
                                           fee, band, grid, evaluation_seed[FIRST], native_choose)
            report['first_admission'] = receipt
            if receipt['status'] != 'admitted':
                return {**report, 'status': receipt['status']}

            books = {}
            for arm in ARMS:
                def choose(context, profile_arg, config_arg, method, held, marks, nav, cash, rate, order_band, fractions, seed):
                    assert method == 'equal' and rate == fee and order_band == band
                    if seed == evaluation_seed[FIRST]:
                        assert not held and nav == cash == initial and marks == prices
                        weights, orders, audit = first[arm]
                        return weights, orders, dict(audit)
                    assert seed == evaluation_seed[SECOND]
                    weights, orders, audit = native_choose(context, profile_arg, config_arg, method, held, marks,
                                                           nav, cash, rate, order_band, fractions, seed)
                    members = set(held) | {key for key, _, _ in orders}
                    return weights, orders, {**audit, 'signal_marks_usd': {key: marks[key] for key in sorted(members)}}

                with patch.object(GATE, 'choose_orders', choose):
                    account = GATE.ledger_case('equal', tape, settings, design_at, evaluation_seed.__getitem__,
                                               grid, config, profile)
                books[arm] = pack_book(account, tape)

        left, right = (books[name] for name in ARMS)
        assert left['checkpoints'][str(FIRST)] == right['checkpoints'][str(FIRST)]
        for name, book in books.items():
            assert book['decisions'][str(FIRST)]['signal_nav_usd'] == str(initial)
            assert book['decisions'][str(FIRST)]['signal_positions'] == {}
            assert book['decisions'][str(FIRST)]['settled_cash_on_signal_usd'] == str(initial)
            assert book['accounting']['independent_signal_batches'] == len(book['decisions'])
            if str(SECOND) in book['decisions']:
                decision = book['decisions'][str(SECOND)]
                assert sum(decision['native_target_weights'].values()) <= cap
                second = book['checkpoints'][str(SECOND)]
                assert {key: D(q) for key, q in second['positions'].items()} == {
                    key: D(q) for key, q in decision['signal_positions'].items()}
                assert second['nav_usd'] == D(decision['signal_nav_usd'])
                assert second['settled_cash_usd'] == D(decision['settled_cash_on_signal_usd'])
                assert sum(D(q) * decision['signal_marks_usd'][key] for key, q in second['positions'].items()) == second['marked_positions_usd']

        comparison = {'equal_opening_states': True, 'distinct_first_orders': True}
        if all(str(SECOND) in book['decisions'] for book in books.values()):
            comparison['distinct_positions_before_second_signal'] = (
                left['checkpoints'][str(SECOND)]['positions'] != right['checkpoints'][str(SECOND)]['positions'])
            comparison['distinct_second_orders'] = (
                [(r['security_id'], r['lots'], r['limit_usd']) for r in left['execution'][str(SECOND)]['orders']]
                != [(r['security_id'], r['lots'], r['limit_usd']) for r in right['execution'][str(SECOND)]['orders']])
        stopped = {arm: book['engine']['unknown'] for arm, book in books.items() if book['engine']['unknown'] is not None}
        complete = not stopped and all(book['engine']['last_completed_session'] == str(END)
                                       and len(book['decisions']) == len(EXECUTIONS) for book in books.values())
        return {**report, 'status': 'complete' if complete else 'blocked_ledger_prefix',
                'books': books, 'comparison': comparison, 'stops': stopped}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    path = HERE / 'result.json'
    payload = (json.dumps(run(), indent=2, ensure_ascii=False, allow_nan=False, default=str) + '\n').encode()
    if args.check:
        assert path.read_bytes() == payload
    else:
        path.write_bytes(payload)
    print(sha256(payload).hexdigest())


if __name__ == '__main__':
    main()
