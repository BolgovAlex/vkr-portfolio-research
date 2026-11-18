"""Independently reconcile orders, capital and the common S07 comparison."""

import argparse
from collections import defaultdict
import csv
from datetime import date
from decimal import localcontext

from integration.ledger_adapter import B, D, LedgerAdapter
from tools.s07.allocation import solve_allocation
from tools.s07.execution import current_weights, decide_gate, executable_batch, marks
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


PATH_KEY = ('origin', 'path', 'method', 'rule', 'fee_bps')


def tagged(row, names=PATH_KEY):
    return tuple(row[field] for field in names)


def read(path):
    with path.open(encoding='utf-8', newline='') as source:
        return list(csv.DictReader(source))


def equal_decimal(left, right):
    assert abs(D(left) - D(right)) < D('1e-19'), (left, right)


def reconcile(out, config):
    decisions = read(out / 'decisions.csv')
    fills = defaultdict(list)
    positions = defaultdict(list)
    for trade in read(out / 'trades.csv'):
        fills[tagged(trade, PATH_KEY + ('step',))].append(trade)
    for position in read(out / 'positions.csv'):
        positions[tagged(position, PATH_KEY + ('step',))].append(position)
    states = {}
    with localcontext() as context:
        context.prec = 65
        expected_path_by_step = {}
        for row in decisions:
            path = tagged(row)
            step = row['step']
            step_key = path + (step,)
            path_step = (row['origin'], row['path'], step)
            names = positions[step_key]
            current_path = [(item['security_id'], item['open'], item['close']) for item in names]
            reference_path = (row['sampled_block'], current_path)
            assert expected_path_by_step.setdefault(path_step, reference_path) == reference_path
            old_qty, cash, last_prices = states.get(path, ({}, D(config['cash_start']), {}))
            open_prices = {item['security_id']: D(item['open']) for item in names}
            close_prices = {item['security_id']: D(item['close']) for item in names}
            assert int(step) == 1 or open_prices == last_prices
            assert all(D(item['before_qty']) == old_qty.get(item['security_id'], D(0)) for item in names)
            equal_decimal(cash, row['open_cash'])
            nav = cash + sum((quantity * open_prices[key] for key, quantity in old_qty.items()), D(0))
            equal_decimal(nav, row['open_nav'])
            orders = fills.get(step_key, [])
            fee = D(row['fee_bps']) / D(10000)
            curr_qty, costs, turnover = old_qty.copy(), D(0), D(0)
            bought = False
            assert (row['gate'] == 'risk_override') == (row['preexisting_breach'] == 'True')
            if row['gate'].endswith('hold') or row['gate'] == 'no_delta':
                assert not orders
            for sequence, trade in enumerate(orders):
                key, delta, price = trade['security_id'], D(trade['qty']), D(trade['open'])
                assert price == open_prices[key] and int(trade['sequence']) == sequence
                assert not bought or delta > 0
                bought |= delta > 0
                commission = abs(delta) * price * fee
                equal_decimal(commission, trade['fee'])
                cash_delta = -delta * price - commission
                equal_decimal(cash_delta, trade['cash_delta'])
                cash += cash_delta
                costs += commission
                turnover += abs(delta) * price
                curr_qty[key] = curr_qty.get(key, D(0)) + delta
                assert cash >= 0 and curr_qty[key] >= 0
                equal_decimal(nav - costs, trade['nav_after_trade'])
            equal_decimal(costs, row['fees'])
            equal_decimal(turnover, row['turnover_dollars'])
            equal_decimal(cash, row['close_cash'])
            equal_decimal(cash + sum((units * close_prices[key] for key, units in curr_qty.items()), D(0)), row['close_nav'])
            weights = []
            for item in names:
                key = item['security_id']
                units = curr_qty.get(key, D(0))
                assert units == D(item['expected_qty'])
                weight = units * open_prices[key] / (nav - costs)
                assert abs(weight - D(item['achieved_weight_postfee'])) < D('1e-12')
                weights.append(weight)
            assert max(weights) <= D(str(config['equity_cap'])) + D('2e-9')
            assert sum(weights) <= D(row['max_risky_cap']) + D('2e-9')
            states[path] = curr_qty, cash, close_prices

        path_results = read(out / 'paths.csv')
        assert len(path_results) == len(states)
        for row in path_results:
            path = tagged(row)
            quantities, cash, last = states[path]
            terminal = cash + sum((qty * last[key] for key, qty in quantities.items()), D(0))
            equal_decimal(terminal, row['terminal_nav'])
            total_cost = D(0)
            for trade in fills.get(path + ('liquidation',), []):
                key, qty, price = trade['security_id'], D(trade['qty']), D(trade['open'])
                assert qty == -quantities.pop(key) and qty < 0 and price == last[key]
                fee = -qty * price * D(row['fee_bps']) / D(10000)
                equal_decimal(fee, trade['fee'])
                total_cost += fee
                cash += -qty * price - fee
            assert all(not qty for qty in quantities.values())
            equal_decimal(cash, row['liquidated_nav'])
            assert abs(total_cost - D(row['liquidation_fees'])) < D('1e-12')
    return {'independent_nav_steps': len(decisions), 'portfolio_paths': len(states),
            'shared_scenario_steps': len(expected_path_by_step), 'reconciled_fills': sum(map(len, fills.values())),
            'desired_and_achieved_positions': sum(map(len, positions.values()))}


def control_fixtures():
    fair = solve_allocation('kelly', [[1.], [-1.]], [.6, .4], max_weight=1, min_gross=1e-8)
    assert fair.success and abs(fair.weights[0] - .2) < 2e-6
    reports = {'kelly_binary_weight': float(fair.weights[0])}
    for method, expected in [('kelly', .0459723), ('markowitz', .0153213)]:
        solution = solve_allocation(method, [[.3], [-.29]], [.5, .5], fee_rate=.001)
        assert solution.success and abs(solution.weights[0] - expected) < 2e-6
        reports[f'{method}_s01_purchase_fee_weight'] = float(solution.weights[0])
    duplicate = solve_allocation('markowitz', [[.1, .1], [-.05, -.05]], [.5, .5], max_weight=.3,
                                 max_risky_weight=.4, current_weights=[.05, .2], fee_rate=.001)
    assert duplicate.success and duplicate.optimality_gap < 1e-7 and duplicate.weights.sum() <= .400000001
    invalid = solve_allocation('kelly', [[-1.]], [1.], max_risky_weight=0, current_weights=[1.], fee_rate=.5, min_gross=.8)
    assert not invalid.success and invalid.status == 'infeasible'
    reports['singular_covariance_and_explicit_infeasibility'] = True

    day = date(2030, 1, 2)
    sample = B.Evidence(B.EvidenceStatus.SYNTHETIC, 'S07 split control fixture')
    keys = ('A', 'B')
    whole = LedgerAdapter([B.Instrument(key, key) for key in keys], cash='1000')
    opening = marks(keys, (D(33), D(73)), day, B.Phase.OPEN)
    whole.mark(day, opening)
    rounded = executable_batch(whole.snapshot(), keys, [.23, .24], .001, .25, .8, whole=True)
    assert rounded.quantities == (D(6), D(3))
    equal_decimal(rounded.fees, '0.417')
    for key, qty, fee in rounded.orders:
        whole.trade(day, key, qty, opening[key], fee_rate=fee)
    equal_decimal(whole.snapshot().nav, '999.583')
    equal_decimal(whole.snapshot().active_cash, '582.583')
    reports['whole_share_control'] = {'quantities': [6, 3], 'fee': '0.417', 'cash': '582.583'}

    def after_split(close):
        previous_close = B.Moment(date(2030, 1, 1), B.Phase.CLOSE)
        ledger = LedgerAdapter([B.Instrument('A', 'A')], cash='500', positions={'A': '5'},
                               marks=marks(('A',), (D(100),), previous_close.day, previous_close.phase), as_of=previous_close)
        event = B.Split(event_id='split_2_for_1', when=B.Moment(day, B.Phase.BEFORE_OPEN), evidence=sample,
                        instrument_id='A', ratio=D(2), trading_effective_date=day)
        recorded = {}

        def decide(snapshot):
            assert snapshot.positions['A'] == 10
            before = current_weights(snapshot, ('A',))
            batch = executable_batch(snapshot, ('A',), [.25], .001, .4, .4, whole=True)
            reason, _ = decide_gate('utility', 1.0, before, batch, initial=False, breach=True, utility=-.1)
            assert reason == 'risk_override' and batch.orders == (('A', D(-5), D('.001')),)
            equal_decimal(batch.fees, '.25')
            recorded['orders'] = batch.orders
            return batch.orders

        state = ledger.run_day(day, marks(('A',), (D(50),), day, B.Phase.OPEN), decide,
                               marks(('A',), (D(close),), day, B.Phase.CLOSE), events_before=(event,))
        return state, recorded['orders']

    first, orders = after_split(50)
    second, other_orders = after_split(51)
    equal_decimal(first.nav, '999.75')
    equal_decimal(second.nav, '1004.75')
    assert orders == other_orders
    reports['split_before_trade_and_future_mark_control'] = {'sale': 5, 'sale_fee': '0.25', 'override': True}
    return reports


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run')
    out = ROOT / 'runs/s07' / parser.parse_args().run
    receipt = load_json(out / 'run.json')
    assert receipt['status'] == 'complete'
    for item in receipt['outputs']:
        assert file_info(ROOT / item['path']) == item
    broad = defaultdict(list)
    for row in read(out / 'broad.csv'):
        assert float(row['min_gross']) > 0 and 0 <= float(row['sum_equity_postfee']) <= .800000002
        assert 0 <= float(row['max_equity_postfee']) <= .100000002
        assert row['status'] == 'ok'
        if row['method'] in ('kelly', 'markowitz'):
            assert float(row['optimality_gap']) < 1e-7
        broad[row['origin']].append(row)
    assert all(len(rows) == 4 and len({row['scenario_sha256'] for row in rows}) == 1 for rows in broad.values())
    audit = {'status': 'passed', 'run': file_info(out / 'run.json'), 'broad_origins': len(broad),
             **reconcile(out, receipt['configuration']), 'manual_controls': control_fixtures(),
             'reserved_outcomes_read': False, 'code': file_info(ROOT / 'tools/s07/verify.py')}
    save_json(out / 'verification.json', audit)
    print(audit)


if __name__ == '__main__':
    main()
