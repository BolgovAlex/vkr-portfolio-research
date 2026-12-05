"""Проверить следующее штатное решение после зафиксированных пакетов P5 и P15."""

from argparse import ArgumentParser
from datetime import date
from decimal import Decimal as D, localcontext
from functools import lru_cache
from hashlib import sha256
from inspect import getfile
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
from threadpoolctl import threadpool_limits

from research.algorithm_growth.conditional_execution.holding_allocation_cash_prefix import run as p4
from research.algorithm_growth.conditional_execution.holding_allocation_group_budget_cash_execution import run as p16
from research.algorithm_growth.conditional_execution.holding_allocation_sale_settlement import run as p6


HERE = Path(__file__).resolve().parent
PROTOCOL_SHA256 = '916d0a53731303fb67c9f3c9b23e25ff7654a413406309ccce93a46b59bb1b29'
ARMS = ('p5', 'p15')
checked_json = p16.checked_json


def verify_first_prefix(book, accepted, first, first_execution):
    assert p16.p8.plain([row for row in book['daily'] if row['date'] <= first_execution]) == accepted['daily']
    assert p16.p8.plain([fill for fill in book['fills'] if fill[0] <= first_execution]) == accepted['fills']
    assert p16.p8.plain(book['execution'][str(first)]) == accepted['execution'][str(first)]
    assert p16.p8.plain(book['decisions'][str(first)]) == accepted['decisions'][str(first)]
    for day in (first, first_execution):
        assert p16.p8.plain(book['checkpoints'][str(day)]) == accepted['checkpoints'][str(day)]


def checkpoint_flows(book, rows, day, initial):
    point = book['checkpoints'][str(day)]
    buys = [(q, price, fee) for stamp, _, q, price, fee in book['fills'] if stamp <= day and q > 0]
    sales = [(-q, price, fee) for stamp, _, q, price, fee in book['fills'] if stamp <= day and q < 0]
    amounts = lambda fills: (sum((q * price for q, price, _ in fills), D(0)), sum((fee for _, _, fee in fills), D(0)))
    bought, buy_fees = amounts(buys)
    sold, sale_fees = amounts(sales)
    cash_days = [value for stamp, value in rows.items() if stamp <= day]
    released = sum(row['sale_proceeds_released_at_open_usd'] for row in cash_days)
    accrued = sum(row['dividends_accrued_usd'] for row in cash_days)
    paid = sum(row['dividends_paid_usd'] for row in cash_days)
    assert initial - bought - buy_fees + released + paid == point['settled_cash_usd']
    assert sold - sale_fees - released == point['unsettled_sales_usd']
    assert accrued - paid == point['dividend_receivables_usd']
    return {'cumulative_gross_buys_usd': bought, 'cumulative_buy_fees_usd': buy_fees,
            'cumulative_gross_sales_usd': sold, 'cumulative_sale_fees_usd': sale_fees,
            'released_net_sale_proceeds_usd': released, 'accrued_dividends_usd': accrued,
            'paid_dividends_usd': paid}


def money_comparison(books, cash_details, days, initial):
    fields = ('settled_cash_usd', 'unsettled_sales_usd', 'dividend_receivables_usd', 'marked_positions_usd')
    comparison = {}
    for day in days:
        old, new = (books[arm]['checkpoints'][str(day)] for arm in ARMS)
        old_flows, new_flows = (checkpoint_flows(books[arm], cash_details[arm][0], day, initial) for arm in ARMS)
        flows = {key: new_flows[key] - value for key, value in old_flows.items()}
        components = {key: new[key] - old[key] for key in fields}
        nav_delta = new['nav_usd'] - old['nav_usd']
        assert nav_delta == sum(components.values())
        assert components['settled_cash_usd'] == (-flows['cumulative_gross_buys_usd'] - flows['cumulative_buy_fees_usd']
                                                 + flows['released_net_sale_proceeds_usd'] + flows['paid_dividends_usd'])
        assert components['unsettled_sales_usd'] == (flows['cumulative_gross_sales_usd'] - flows['cumulative_sale_fees_usd']
                                                     - flows['released_net_sale_proceeds_usd'])
        assert components['dividend_receivables_usd'] == flows['accrued_dividends_usd'] - flows['paid_dividends_usd']
        changed = {key: {'p5': D(old['positions'].get(key, 0)), 'p15': D(new['positions'].get(key, 0))}
                   for key in sorted(old['positions'].keys() | new['positions'].keys())
                   if D(old['positions'].get(key, 0)) != D(new['positions'].get(key, 0))}
        comparison[str(day)] = {'p5_cash_flows': old_flows, 'p15_cash_flows': new_flows,
                               'cash_flow_deltas_usd': flows, 'nav_components_delta_usd': components,
                               'nav_delta_usd': nav_delta, 'changed_positions': changed}
    return comparison


def second_orders(books, signal):
    records = {arm: books[arm]['execution'][str(signal)]['orders'] for arm in ARMS}
    by_arm = {arm: {row['security_id']: row for row in rows} for arm, rows in records.items()}
    changed = []
    for key in sorted(by_arm['p5'].keys() | by_arm['p15'].keys()):
        old, new = (by_arm[arm].get(key) for arm in ARMS)
        if old and new:
            assert all(old[field] == new[field] for field in ('modeled_close_usd', 'native_trade_access', 'source_halt'))
        if old != new:
            changed.append({'security_id': key, 'p5': old, 'p15': new})
    summary = {}
    for arm, rows in records.items():
        buys, sales = ([row for row in rows if row['lots'] > 0], [row for row in rows if row['lots'] < 0])
        summary[arm] = {'buy_orders': len(buys), 'sale_orders': len(sales), 'purchases_filled': sum(row['status'] == 'filled' for row in buys),
                        'sales_filled': sum(row['status'] == 'filled' for row in sales),
                        'buy_lots': sum(row['lots'] for row in buys), 'sale_lots': -sum(row['lots'] for row in sales),
                        'purchased_lots': sum(row['lots'] for row in buys if row['status'] == 'filled'),
                        'sold_lots': -sum(row['lots'] for row in sales if row['status'] == 'filled'),
                        'statuses': books[arm]['execution'][str(signal)]['status_counts']}
    return {'summary': summary, 'different_names': changed}


def run():
    protocol = checked_json(HERE / 'protocol.json', PROTOCOL_SHA256)
    case = protocol['case']
    first, first_execution, second, second_execution, end = (date.fromisoformat(case[key]) for key in
        ('first_signal', 'first_execution', 'second_signal', 'second_execution', 'last_mark'))
    assert (first, second, end) == (p4.FIRST, p4.SECOND, p4.END) and p4.EXECUTIONS == {first: first_execution, second: second_execution}
    assert second_execution == end and Path.cwd().name == f'vkr-portfolio-research-{protocol["native_source_snapshot"]}'
    prior_plan = checked_json(p16.HERE / 'protocol.json', protocol['p16_protocol_sha256'])
    prior = checked_json(p16.HERE / 'result.json', protocol['p16_result_sha256'])
    for tag, module in (('p4_runner', p4), ('p6_accounting_runner', p6), ('p16_runner', p16)):
        p16.p8.checked_bytes(Path(getfile(module)), protocol[f'{tag}_sha256'])
    for tag in ('p4_protocol_sha256', 'p4_runner_sha256', 'p4_result_sha256'):
        assert prior_plan[tag] == protocol[tag]
    assert prior['protocol_sha256'] == protocol['p16_protocol_sha256'] and prior['status'] == 'complete'
    assert prior['p5_matches_p8_budget_book']
    gate = p4.GATE
    initial, fee, cap = D(case['starting_nav_and_settled_cash_usd']), D(case['fee_bps']) / 10000, D(case['target_equity_cap'])

    with localcontext() as money, threadpool_limits(limits=1), TemporaryDirectory() as work:
        money.prec = 40
        records, plans, receipts, frozen_marks = p16.frozen_batches(prior_plan)
        plan = plans['p4']
        assert all(plan[key] == case[key] for key in ('risk_profile', 'regime', 'fee_bps', 'target_equity_cap'))
        assert D(plan['starting_nav_usd']) == initial
        tape, settings, windows, rights, config, rule, grid, profile, selection_seed, evaluation_seed, source = p4.inputs(plan)
        assert source == records['p4']['source'] and source['access'] == case['access']
        assert list(tape[2]) == [first, second] and max(tape[3]) == end
        names, history = windows[first]
        law = gate.replay.blocks(history, rule, recent=False)
        days, block = config['sessions_per_year'], config['block_sessions']
        covariance = np.cov(law, rowvar=False, ddof=0) * (days / block)
        starts = np.random.default_rng(selection_seed[first]).integers(0, len(law), (config['selection_paths'], days // block))
        token = gate.ledger_hash(starts.tolist())
        initial_scenario = {'roster_count': len(names), 'selection_sha256': token, 'selection_seed': selection_seed[first],
                            'evaluation_seed': evaluation_seed[first], 'law_sha256': sha256(law.astype('<f8', copy=False).tobytes()).hexdigest()}
        assert initial_scenario == prior['scenario'] == records['p4']['scenarios'][str(first)]
        initial_context = names, history, law, covariance, {}, None, token
        retries = []
        native_choose = p4.annual.bounded_orders(profile, config, {seed: day for day, seed in evaluation_seed.items()}, cap, grid)

        @lru_cache(maxsize=2)
        def design_at(day):
            if day == first:
                return initial_context
            assert day == second
            roster, histories, accepted, cov, targets, factors, hash_ = p4.annual.year.retry_certified_design(
                windows[day], rule, config, selection_seed[day], retries,
            )
            scenario = {'roster_count': len(roster), 'selection_sha256': hash_, 'selection_seed': selection_seed[day],
                        'evaluation_seed': evaluation_seed[day], 'law_sha256': sha256(accepted.astype('<f8', copy=False).tobytes()).hexdigest()}
            assert scenario == records['p4']['scenarios'][str(day)]
            path = Path(work) / 'second_design.npy'
            np.save(path, factors, allow_pickle=False)
            return roster, histories, accepted, cov, targets, np.load(path, mmap_mode='r', allow_pickle=False), hash_

        books = {}
        with rights.adapt(), patch.object(gate, 'ORIGIN', first), patch.object(
                gate, 'independent_assess', p4.DEVELOPMENT.active_independent_assess):
            for arm in ARMS:
                first_orders = receipts[arm]['orders']
                assert p16.p8.plain(first_orders) == prior['source_batches'][arm]['orders']

                def choose(context, profile_arg, config_arg, method, held, prices, nav, cash, rate, band, fractions, seed):
                    assert method == 'equal' and rate == fee
                    if seed == evaluation_seed[first]:
                        assert context is initial_context and not held and nav == cash == initial
                        assert all(prices[key] == mark for key, mark in frozen_marks.items())
                        encoding = {key: (q + D('.5')) * prices[key] / nav for key, q, _ in first_orders}
                        assert gate.replay.nominal_orders(encoding, prices, held, nav, cash, rate, band) == first_orders
                        assert gate.replay.independent_orders(encoding, prices, held, nav, cash, rate, band) == tuple(first_orders)
                        return encoding, first_orders, {
                            'status': 'fixed_previously_admitted_batch', 'selection_draws_sha256': token,
                            'signal_positions': {}, 'signal_nav_usd': str(nav), 'settled_cash_on_signal_usd': str(cash),
                            'two_order_generators_match': True,
                        }
                    assert seed == evaluation_seed[second]
                    weights, orders, audit = native_choose(context, profile_arg, config_arg, method, held, prices, nav, cash,
                                                           rate, band, fractions, seed)
                    members = set(held) | {key for key, _, _ in orders}
                    return weights, orders, {**audit, 'signal_marks_usd': {key: prices[key] for key in sorted(members)}}

                with patch.object(gate, 'choose_orders', choose):
                    account = gate.ledger_case('equal', tape, settings, design_at, evaluation_seed.__getitem__, grid, config, profile)
                books[arm] = p4.pack_book(account, tape)
                if str(first_execution) in books[arm]['checkpoints']:
                    verify_first_prefix(books[arm], prior['books'][arm], first, first_execution)

        report = {'protocol_sha256': PROTOCOL_SHA256, 'p16_result_sha256': protocol['p16_result_sha256'],
                  'source': source, 'scenarios': records['p4']['scenarios'], 'solver_retries': retries, 'books': books}
        stopped = {arm: book['engine']['unknown'] for arm, book in books.items() if book['engine']['unknown'] is not None}
        if stopped:
            return {**report, 'status': 'blocked_ledger_prefix', 'stops': stopped}
        assert books['p5']['checkpoints'][str(first)] == books['p15']['checkpoints'][str(first)]
        for book in books.values():
            assert book['engine']['last_completed_session'] == str(end) and book['accounting']['independent_signal_batches'] == 2
            assert {day for day, *_ in book['fills']} <= {first_execution, second_execution}
            decision = book['decisions'][str(second)]
            assert sum(decision['native_target_weights'].values()) <= cap
            point = book['checkpoints'][str(second)]
            assert point['nav_usd'] == D(decision['signal_nav_usd']) and point['settled_cash_usd'] == D(decision['settled_cash_on_signal_usd'])
            assert sum(D(q) * decision['signal_marks_usd'][key] for key, q in point['positions'].items()) == point['marked_positions_usd']
        cash_details = {arm: p6.cash_transitions(book, initial) for arm, book in books.items()}
        risk_flags = {arm: {'gate_status': decision['status'], 'after_trade': decision.get('after_trade')}
                      for arm, book in books.items() for decision in (book['decisions'][str(second)],)
                      if decision['status'] != p4.PASS or not decision.get('after_trade', {}).get('fixed_target_passed')}
        return {**report, 'status': 'blocked_native_risk' if risk_flags else 'complete', 'native_risk_flags': risk_flags,
                'p16_first_prefix_verified_through': str(first_execution),
                'comparison_direction': 'p15_minus_p5', 'second_execution_comparison': second_orders(books, second),
                'checkpoint_comparison': money_comparison(books, cash_details, (first_execution, second, end), initial),
                'ending_dividend_claims': {arm: value[1] for arm, value in cash_details.items()}}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    path = HERE / 'result.json'
    body = (json.dumps(run(), ensure_ascii=False, indent=2, allow_nan=False, default=str) + '\n').encode()
    if args.check:
        assert path.read_bytes() == body
    else:
        path.write_bytes(body)
    print(sha256(body).hexdigest())


if __name__ == '__main__':
    main()
