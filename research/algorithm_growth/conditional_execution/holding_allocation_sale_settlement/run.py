"""Проверить переход выручки от продажи в расчетные деньги на принятой ленте."""

from argparse import ArgumentParser
from collections import defaultdict
import csv
from datetime import date
from decimal import Decimal as D, localcontext
from functools import lru_cache
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
from threadpoolctl import threadpool_limits

from research.algorithm_growth.conditional_execution.holding_allocation_cash_prefix import run as prefix


HERE = Path(__file__).resolve().parent
PROTOCOL_SHA256 = '21239459b8d1763878fa4836da3d5145a05a653a8e2a39e19139a5f1f92ebddd'


def checked_bytes(path, expected):
    data = path.read_bytes()
    if sha256(data).hexdigest() != expected:
        raise ValueError(f'Контрольная сумма отличается: {path}')
    return data


def plain(value):
    return json.loads(json.dumps(value, default=str, allow_nan=False))


def cash_transitions(book, initial):
    """Сверить движения независимо по исполнениям, срокам и правам."""
    proceeds_by_trade = defaultdict(D)
    proceeds_by_release = defaultdict(D)
    for release, sales in book['sale_proceeds_by_release'].items():
        for sale in sales:
            proceeds_by_trade[sale['execution_day']] += sale['net_sale_receivable_usd']
            proceeds_by_release[date.fromisoformat(release)] += sale['net_sale_receivable_usd']
    purchase_by_trade = defaultdict(D)
    net_sales_by_trade = defaultdict(D)
    for day, _, quantity, price, fee in book['fills']:
        if quantity > 0:
            purchase_by_trade[day] += quantity * price + fee
        else:
            net_sales_by_trade[day] += -quantity * price - fee
    assert dict(net_sales_by_trade) == dict(proceeds_by_trade)

    entitlements_by_day = defaultdict(list)
    for item in book['dated_rights']:
        if item['payable_on'] is not None:
            amount = D(item['opening_lots']) * D(item['cash_per_share_usd'])
            entitlements_by_day[item['date']].append((item['security_id'], item['payable_on'], amount))

    rows, claims = {}, {}
    cash, pending, dividend_receivables = initial, D(0), D(0)
    for row in book['daily']:
        day = row['date']
        pre_release_cash, pre_release_pending = cash, pending
        released_sales = proceeds_by_release[day]
        purchases, new_sales = purchase_by_trade[day], net_sales_by_trade[day]
        today_claims = entitlements_by_day[day]
        for key, pay_date, amount in today_claims:
            claims[key, day] = pay_date, amount
        due = [key for key, (pay_date, _) in claims.items() if pay_date <= day]
        paid = sum((claims.pop(key)[1] for key in due), D(0))
        accrued = sum((amount for _, _, amount in today_claims), D(0))
        cash += released_sales - purchases + paid
        pending += new_sales - released_sales
        dividend_receivables += accrued - paid
        assert cash == row['settled_cash_usd'] and pending == row['unsettled_sales_usd']
        assert dividend_receivables == row['dividend_receivables_usd'] == sum(amount for _, amount in claims.values())
        assert cash + pending + dividend_receivables + row['marked_positions_usd'] == row['nav_usd']
        rows[day] = {
            'prior_settled_cash_usd': pre_release_cash, 'prior_unsettled_sales_usd': pre_release_pending,
            'new_sale_receivable_usd': new_sales, 'sale_proceeds_released_at_open_usd': released_sales,
            'settled_cash_at_open_after_release_usd': pre_release_cash + released_sales,
            'buy_cash_outflow_usd': purchases, 'dividends_accrued_usd': accrued, 'dividends_paid_usd': paid,
            'settled_cash_at_close_usd': cash, 'unsettled_sales_at_close_usd': pending,
            'dividend_receivables_at_close_usd': dividend_receivables,
            'marked_positions_at_close_usd': row['marked_positions_usd'], 'nav_at_close_usd': row['nav_usd'],
        }
    return rows, [{'security_id': key, 'ex_date': ex, 'payable_on': pay, 'receivable_usd': amount}
                  for (key, ex), (pay, amount) in sorted(claims.items())]


def verify_release(rows, sale_day, settlement_day, release_day, proceeds):
    prior = rows[sale_day]
    assert prior['new_sale_receivable_usd'] == proceeds > 0
    assert prior['unsettled_sales_at_close_usd'] == proceeds
    assert prior['settled_cash_at_close_usd'] == prior['prior_settled_cash_usd'] + prior['dividends_paid_usd']
    for day, row in rows.items():
        if sale_day < day <= settlement_day:
            assert row['unsettled_sales_at_close_usd'] == proceeds
            assert row['sale_proceeds_released_at_open_usd'] == 0
    release = rows[release_day]
    assert release['prior_unsettled_sales_usd'] == release['sale_proceeds_released_at_open_usd'] == proceeds
    assert release['unsettled_sales_at_close_usd'] == 0
    assert release['settled_cash_at_close_usd'] == release['prior_settled_cash_usd'] + proceeds + release['dividends_paid_usd']
    assert (release['settled_cash_at_open_after_release_usd'] ==
            release['prior_settled_cash_usd'] + release['prior_unsettled_sales_usd'])


def verify_first_prefix(book, locked, first_signal, sale_signal):
    assert plain([row for row in book['daily'] if row['date'] <= sale_signal]) == [
        row for row in locked['daily'] if row['date'] <= str(sale_signal)]
    assert plain([row for row in book['fills'] if row[0] <= sale_signal]) == [
        row for row in locked['fills'] if row[0] <= str(sale_signal)]
    assert plain(book['execution'][str(first_signal)]) == locked['execution'][str(first_signal)]
    assert plain(book['decisions'][str(first_signal)]) == locked['decisions'][str(first_signal)]
    for day in map(str, (first_signal, prefix.EXECUTIONS[first_signal], sale_signal)):
        assert plain(book['checkpoints'][day]) == locked['checkpoints'][day]


def run():
    protocol = json.loads(checked_bytes(HERE / 'protocol.json', PROTOCOL_SHA256))
    case = protocol['case']
    first, first_execution, signal, sale, settlement, release, end = (
        date.fromisoformat(case[key]) for key in ('first_signal', 'first_execution', 'sale_signal', 'sale_execution',
                                                 'candidate_settlement', 'first_open_with_proceeds', 'last_mark'))
    assert (first, signal, sale, first_execution) == (prefix.FIRST, prefix.SECOND, prefix.END, prefix.EXECUTIONS[prefix.FIRST])
    assert first < first_execution < signal < sale < settlement < release == end
    assert Path.cwd().name == f'vkr-portfolio-research-{protocol["native_source_snapshot"]}'
    locked_p4 = json.loads(checked_bytes(prefix.HERE / 'result.json', protocol['p4_result_sha256']))
    p4 = json.loads(checked_bytes(prefix.HERE / 'protocol.json', protocol['p4_protocol_sha256']))
    checked_bytes(Path(prefix.__file__), protocol['p4_runner_sha256'])
    gate = prefix.GATE
    trade_dates = Path.cwd() / 'research/stages/s04/next/trade_dates.csv'
    assert trade_dates.resolve() == gate.replay.ENGINE.RELEASES.resolve()
    calendar = csv.DictReader(StringIO(checked_bytes(trade_dates, protocol['calendar_sha256']).decode()))
    sale_row, = [row for row in calendar if row['trade_date'] == str(sale)]
    assert sale_row['candidate_settlement_date'] == str(settlement)
    assert sale_row['candidate_first_open_with_proceeds'] == str(release)
    assert locked_p4['status'] == 'complete' and locked_p4['protocol_sha256'] == protocol['p4_protocol_sha256']
    assert locked_p4['source']['access'] == case['access'] and p4['regime'] == case['regime'] == 1
    initial = D(case['starting_nav_and_settled_cash_usd'])
    fee = D(case['fee_bps']) / 10000
    assert initial == D(p4['starting_nav_usd']) and case['fee_bps'] == p4['fee_bps']
    locked_book = locked_p4['books'][case['first_package']]
    first_receipt = locked_p4['first_admission']['packages'][case['first_package']]
    assert first_receipt['status'] == prefix.PASS
    first_orders = [(key, D(quantity), D(limit)) for key, quantity, limit in first_receipt['orders']]
    assert first_orders and all(quantity > 0 for _, quantity, _ in first_orders)
    order_marks = {row['security_id']: D(row['signal_mark_usd']) for row in locked_p4['first_admission']['names']}
    first_audit = {key: value for key, value in locked_book['decisions'][str(first)].items()
                   if key not in ('after_trade', 'order_encoding')}

    with localcontext() as money, threadpool_limits(limits=1), TemporaryDirectory() as work:
        money.prec = 40
        with patch.object(prefix, 'END', end):
            tape, settings, windows, rights, config, rule, grid, profile, design_seeds, test_seeds, evidence = prefix.inputs(p4)
        native_source = locked_p4['source']
        assert evidence['calendar'][:len(native_source['calendar'])] == native_source['calendar']
        changed = {'calendar', 'prefix_modeled_market_gross'}
        assert {k: v for k, v in evidence.items() if k not in changed} == {
            k: v for k, v in native_source.items() if k not in changed}
        assert set(tape[2]) == {first, signal} and max(tape[3]) == end and tape[4][sale] == release
        assert settlement in tape[3] and release in tape[3]
        retries = []

        @lru_cache(maxsize=2)
        def design_at(day):
            names, history, law, covariance, targets, factors, selection_hash = prefix.annual.year.retry_certified_design(
                windows[day], rule, config, design_seeds[day], retries,
            )
            scenario = {'roster_count': len(names), 'selection_sha256': selection_hash, 'selection_seed': design_seeds[day],
                        'evaluation_seed': test_seeds[day], 'law_sha256': sha256(law.astype('<f8', copy=False).tobytes()).hexdigest()}
            assert scenario == locked_p4['scenarios'][str(day)]
            path = Path(work) / f'{day}.npy'
            np.save(path, factors, allow_pickle=False)
            return names, history, law, covariance, targets, np.load(path, mmap_mode='r', allow_pickle=False), selection_hash

        def choose(context, profile_arg, config_arg, method, held, prices, nav, cash, rate, band, fractions, seed):
            assert rate == fee and method == 'equal'
            if seed == test_seeds[first]:
                assert nav == cash == initial and not held
                assert all(prices[key] == order_marks[key] for key, _, _ in first_orders)
                encoding = {key: (quantity + D('.5')) * prices[key] / nav for key, quantity, _ in first_orders}
                orders = gate.replay.nominal_orders(encoding, prices, held, nav, cash, rate, band)
                assert orders == first_orders
                assert tuple(orders) == gate.replay.independent_orders(encoding, prices, held, nav, cash, rate, band)
                return encoding, orders, dict(first_audit)

            assert seed == test_seeds[signal]
            zero = {key: D(0) for key in held}
            orders = gate.replay.nominal_orders(zero, prices, held, nav, cash, rate, band)
            assert tuple(orders) == gate.replay.independent_orders(zero, prices, held, nav, cash, rate, band)
            if orders:
                assert {key: -q for key, q, _ in orders} == held and all(q < 0 for _, q, _ in orders)
            return zero, orders, {
                'status': 'technical_zero_target', 'target_zero_for': sorted(held), 'selection_draws_sha256': context[-1],
                'signal_positions': {key: str(q) for key, q in sorted(held.items())}, 'signal_nav_usd': str(nav),
                'settled_cash_on_signal_usd': str(cash), 'two_order_generators_match': True,
            }

        with rights.adapt(), patch.object(gate, 'ORIGIN', first), patch.object(gate, 'choose_orders', choose), patch.object(
                gate, 'independent_assess', prefix.DEVELOPMENT.active_independent_assess):
            account = gate.ledger_case('equal', tape, settings, design_at, test_seeds.__getitem__, grid, config, profile)
            book = prefix.pack_book(account, tape)
            days = {row['date'] for row in book['daily']}
            positions = dict(gate.positions_after_fills(tape, account[0], days))

        result = {'protocol_sha256': PROTOCOL_SHA256, 'p4_result_sha256': protocol['p4_result_sha256'],
                  'calendar_sha256': protocol['calendar_sha256'], 'sale_release_calendar': sale_row,
                  'source': evidence, 'solver_retries': retries, 'book': book, 'purchase_after_sale_tested': False}
        if signal in days:
            verify_first_prefix(book, locked_book, first, signal)
            result['first_prefix_matches_p4_through'] = str(signal)
        if book['engine']['last_completed_session'] != str(end):
            return {**result, 'status': 'blocked_ledger_prefix', 'stop': book['engine']['unknown']}
        assert set(book['decisions']) == {str(first), str(signal)} and book['accounting']['independent_signal_batches'] == 2
        assert all(day in (first_execution, sale) for day, *_ in book['fills'])

        rows, future_claims = cash_transitions(book, initial)
        assert sum((claim['receivable_usd'] for claim in future_claims), D(0)) == D(book['accounting']['ending_receivables_usd'])
        result['settlement_checkpoints'] = {str(day): {**row, 'positions_at_close': positions[day]['positions']}
                                           for day, row in rows.items() if day >= signal}
        result['ending_dividend_claims'] = future_claims
        sales = [(day, key, qty, price, cost) for day, key, qty, price, cost in book['fills'] if qty < 0]
        sale_orders = book['execution'][str(signal)]['orders']
        if not sale_orders:
            return {**result, 'status': 'blocked_no_native_sale_orders', 'zero_target_positions': book['decisions'][str(signal)]['target_zero_for']}
        if not sales:
            return {**result, 'status': 'blocked_no_sale_execution', 'sale_order_statuses': book['execution'][str(signal)]['status_counts']}
        assert all(day == sale for day, *_ in sales) and all(D(row['lots']) < 0 for row in sale_orders)
        assert book['sale_proceeds_by_release'].keys() == {str(release)}
        gross = sum(-qty * price for _, _, qty, price, _ in sales)
        commission = sum(cost for _, _, _, _, cost in sales)
        proceeds = gross - commission
        verify_release(rows, sale, settlement, release, proceeds)
        return {**result, 'status': 'complete', 'sale_orders': len(sale_orders), 'sale_fills': len(sales),
                'gross_sale_usd': gross, 'sale_commission_usd': commission, 'net_sale_proceeds_usd': proceeds,
                'settlement_checks': {'unsettled_through_candidate_settlement': True,
                                      'released_at_model_open_on_schedule': True,
                                      'single_booking_of_net_proceeds': True, 'daily_nav_components_reconciled': True}}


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
