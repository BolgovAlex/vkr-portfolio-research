"""Сверить одно модельное исполнение зафиксированных пакетов P5 и P15."""

from argparse import ArgumentParser
from datetime import date
from decimal import Decimal as D, localcontext
from hashlib import sha256
from inspect import getfile
import json
from pathlib import Path
from unittest.mock import patch

import numpy as np
from threadpoolctl import threadpool_limits

from research.algorithm_growth.conditional_execution.holding_allocation_budget_execution import run as p8
from research.algorithm_growth.conditional_execution.holding_allocation_cash_prefix import run as p4


HERE = Path(__file__).resolve().parent
PROTOCOL_SHA256 = '54f4f245db7aa8f4f8cbd7a1927569a5729249aa0ffa17b9cac2ff2d7a8bd2aa'
ARMS = ('p5', 'p15')


def checked_json(path, expected):
    return json.loads(p8.checked_bytes(path, expected))


def canonical_hash(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def frozen_batches(protocol):
    case = protocol['case']
    plans = {tag: checked_json(folder / 'protocol.json', protocol[f'{tag}_protocol_sha256'])
             for tag, folder in (('p4', p4.HERE), ('p8', p8.HERE),
                                 ('p15', HERE.parent / 'holding_allocation_group_budget_cash_trial'))}
    p5_dir = HERE.parent / 'holding_allocation_lot_budget'
    p14_dir = HERE.parent / 'holding_allocation_group_budget_cash_feasibility'
    p15_dir = HERE.parent / 'holding_allocation_group_budget_cash_trial'
    records = {tag: checked_json(folder / 'result.json', protocol[f'{tag}_result_sha256'])
               for tag, folder in (('p4', p4.HERE), ('p5', p5_dir), ('p8', p8.HERE), ('p14', p14_dir), ('p15', p15_dir))}
    selection = checked_json(p15_dir / 'selection.json', protocol['p15_selection_sha256'])
    for tag, module in (('p4', p4), ('p8', p8)):
        p8.checked_bytes(Path(getfile(module)), protocol[f'{tag}_runner_sha256'])
    assert all(records[tag]['protocol_sha256'] == protocol[f'{tag}_protocol_sha256'] for tag in plans)
    accepted = records['p15']
    assert accepted['selection_sha256'] == protocol['p15_selection_sha256'] and accepted['evaluation']['passes_all_masks']
    assert selection['status'] == accepted['selection_status'] == 'distinct_package'
    assert selection['protocol_sha256'] == protocol['p15_protocol_sha256']
    assert selection['chosen']['strictly_admissible'] and selection['chosen']['mixes'] == case['p15_mix_fractions']
    assert records['p5']['status'] == 'admitted' and records['p8']['status'] == 'complete'
    assert records['p8']['p5_result_sha256'] == plans['p15']['p5_result_sha256'] == protocol['p5_result_sha256']
    assert records['p14']['p5_result_sha256'] == protocol['p5_result_sha256']
    assert plans['p15']['p14_result_sha256'] == protocol['p14_result_sha256']
    assert records['p5']['signal'] == plans['p15']['signal'] == case['signal']
    assert records['p5']['execution'] == plans['p15']['execution_reference'] == case['execution']
    assert records['p8']['access'] == case['access'] and records['p8']['market_regime'] == case['regime']
    assert records['p8']['execution'] == case['last_mark'] == case['execution']
    assert plans['p15']['nav_and_settled_cash_usd'] == case['starting_nav_and_settled_cash_usd']
    assert records['p5']['money']['fee_bps'] == plans['p15']['fee_bps'] == case['fee_bps']

    source = records['p5']['rounding']['orders']
    names = [row['security_id'] for row in source]
    marks = {row['security_id']: D(row['signal_mark_usd']) for row in source}
    limits = {row['security_id']: D(row['limit_usd']) for row in source}
    native = {row['security_id']: row['native_lots'] for row in source}
    assert len(set(names)) == len(names) == 63
    assert {row['security_id']: (D(row['signal_mark_usd']), D(row['limit_usd']), row['native_lots'])
            for row in records['p4']['first_admission']['names']} == {key: (marks[key], limits[key], native[key]) for key in names}
    largest = max(marks[row['security_id']] * row['budget_lots'] for row in source)
    assert largest == D(case['name_cap_usd']) == D(records['p14']['maximum_marked_name_usd'])
    caps = {key: min(native[key], int(largest // marks[key])) for key in names}
    assert caps == {row['security_id']: row['global_cap'] for group in records['p14']['groups'].values() for row in group['orders']}
    groups = {tag: [row['security_id'] for row in group['orders']] for tag, group in records['p14']['groups'].items()}
    assert sorted(key for group in groups.values() for key in group) == sorted(names)
    lots = {'p5': {row['security_id']: row['budget_lots'] for row in source if row['budget_lots']},
            'p15': selection['positive_lots']}
    assert canonical_hash(lots['p15']) == selection['positive_lots_sha256']
    fee = D(case['fee_bps']) / 10000
    receipts = {}
    for arm in ARMS:
        positive = lots[arm]
        assert canonical_hash(positive) == protocol[f'{arm}_lots_sha256'] and len(positive) == case[f'{arm}_order_count']
        assert positive.keys() <= set(names) and all(type(q) is int and 0 < q <= caps[key] for key, q in positive.items())
        group_totals = {tag: sum((positive.get(key, 0) * marks[key] for key in group), D(0)) for tag, group in groups.items()}
        assert group_totals == {key: D(value) for key, value in case['group_budgets_usd'].items()}
        marked = sum(group_totals.values())
        orders = [(key, D(positive[key]), limits[key]) for key in sorted(positive)]
        reserve = sum(q * limit * (1 + fee) for _, q, limit in orders)
        assert marked == D(case['marked_budget_usd']) and reserve == D(case['reserved_usd'])
        receipts[arm] = {'orders': orders, 'signal_marked_usd': marked, 'group_marked_usd': group_totals,
                         'limit_cash_reserve_usd': reserve, 'positive_lots_sha256': protocol[f'{arm}_lots_sha256']}
    assert receipts['p5']['orders'] != receipts['p15']['orders']
    assert p8.plain(receipts['p5']['orders']) == records['p8']['source_batches']['budget']['orders']
    return records, plans, receipts, marks


def decompose(books, summary, signal):
    order_maps = {arm: {row['security_id']: row for row in book['execution'][str(signal)]['orders']} for arm, book in books.items()}
    fill_maps = {arm: {key: (q, price, fee) for _, key, q, price, fee in book['fills']} for arm, book in books.items()}
    changes, missing_prices = [], []
    gross_delta = fee_delta = D(0)
    for key in sorted(order_maps['p5'].keys() | order_maps['p15'].keys()):
        old, new = (order_maps[arm].get(key) for arm in ARMS)
        old_fill, new_fill = (fill_maps[arm].get(key, (D(0), D(0), D(0))) for arm in ARMS)
        if old and new:
            for field in ('modeled_close_usd', 'limit_usd', 'native_trade_access', 'source_halt'):
                assert old[field] == new[field]
        if any(row and row['modeled_close_usd'] is None for row in (old, new)):
            missing_prices.append(key)
        q0, price0, fee0 = old_fill
        q1, price1, fee1 = new_fill
        delta_gross = q1 * price1 - q0 * price0
        delta_fee = fee1 - fee0
        gross_delta += delta_gross
        fee_delta += delta_fee
        if old != new or old_fill != new_fill:
            changes.append({'security_id': key, 'p5': old, 'p15': new, 'p5_executed_lots': q0,
                            'p15_executed_lots': q1, 'executed_lots_delta': q1 - q0,
                            'gross_delta_usd': delta_gross, 'fee_delta_usd': delta_fee})
    old, new = (summary[arm] for arm in ARMS)
    assert gross_delta == new['gross_execution_usd'] - old['gross_execution_usd']
    assert fee_delta == new['fees_usd'] - old['fees_usd']
    closing_fields = ('settled_cash_usd', 'unsettled_sales_usd', 'dividend_receivables_usd', 'marked_positions_usd')
    components = {field: new['closing'][field] - old['closing'][field] for field in closing_fields}
    dividend_delta = D(books['p15']['accounting']['gross_distributions_usd']) - D(books['p5']['accounting']['gross_distributions_usd'])
    assert components['settled_cash_usd'] == -gross_delta - fee_delta + dividend_delta
    nav_delta = new['closing']['nav_usd'] - old['closing']['nav_usd']
    assert nav_delta == sum(components.values()) and gross_delta == components['marked_positions_usd']
    return {'direction': 'p15_minus_p5', 'different_names': changes, 'source_price_missing_names': missing_prices,
            'gross_buys_delta_usd': gross_delta, 'fees_delta_usd': fee_delta, 'paid_dividends_delta_usd': dividend_delta,
            'nav_components_delta_usd': components, 'nav_delta_usd': nav_delta}


def run():
    protocol = checked_json(HERE / 'protocol.json', PROTOCOL_SHA256)
    case = protocol['case']
    signal, close, end = (date.fromisoformat(case[key]) for key in ('signal', 'execution', 'last_mark'))
    assert signal == p4.FIRST and close == end == p4.EXECUTIONS[signal]
    assert Path.cwd().name == f'vkr-portfolio-research-{protocol["native_source_snapshot"]}'
    initial, fee = D(case['starting_nav_and_settled_cash_usd']), D(case['fee_bps']) / 10000
    gate = p4.GATE
    with localcontext() as money, threadpool_limits(limits=1):
        money.prec = 40
        records, plans, receipts, frozen_marks = frozen_batches(protocol)
        tape, settings, windows, rights, config, rule, grid, profile, selection_seed, evaluation_seed, source = p4.inputs(plans['p4'])
        assert source == records['p4']['source']
        tape, settings = gate.through(tape, settings, end)
        assert list(tape[2]) == [signal] and list(tape[3]) == [signal, close]
        names, history = windows[signal]
        law = gate.replay.blocks(history, rule, recent=False)
        block, horizon = config['block_sessions'], config['sessions_per_year']
        covariance = np.cov(law, rowvar=False, ddof=0) * (horizon / block)
        design_starts = np.random.default_rng(selection_seed[signal]).integers(0, len(law), (config['selection_paths'], horizon // block))
        token = gate.ledger_hash(design_starts.tolist())
        scenario = {'roster_count': len(names), 'selection_sha256': token, 'selection_seed': selection_seed[signal],
                    'evaluation_seed': evaluation_seed[signal], 'law_sha256': sha256(law.astype('<f8', copy=False).tobytes()).hexdigest()}
        assert scenario == records['p4']['scenarios'][str(signal)] == records['p5']['scenario'] == records['p8']['scenario']
        # После сделки штатный учет использует закон и ковариацию, а решения уже зафиксированы
        context = names, history, law, covariance, {}, None, token
        books = {}
        with rights.adapt(), patch.object(gate, 'ORIGIN', signal), patch.object(
                gate, 'independent_assess', p4.DEVELOPMENT.active_independent_assess):
            for arm in ARMS:
                orders = receipts[arm]['orders']

                def choose(current, profile_arg, config_arg, method, held, prices, nav, cash, rate, band, fractions, seed):
                    assert current is context and method == 'equal' and not held and nav == cash == initial and rate == fee
                    assert seed == evaluation_seed[signal] and all(prices[key] == mark for key, mark in frozen_marks.items())
                    encoding = {key: (q + D('.5')) * prices[key] / nav for key, q, _ in orders}
                    assert gate.replay.nominal_orders(encoding, prices, held, nav, cash, rate, band) == orders
                    assert gate.replay.independent_orders(encoding, prices, held, nav, cash, rate, band) == tuple(orders)
                    return encoding, orders, {
                        'status': 'fixed_previously_admitted_batch', 'selection_draws_sha256': token,
                        'signal_positions': {}, 'signal_nav_usd': str(nav), 'settled_cash_on_signal_usd': str(cash),
                        'two_order_generators_match': True,
                    }

                with patch.object(gate, 'choose_orders', choose):
                    account = gate.ledger_case('equal', tape, settings, {signal: context}.__getitem__,
                                               evaluation_seed.__getitem__, grid, config, profile)
                books[arm] = p4.pack_book(account, tape)

        report = {'protocol_sha256': PROTOCOL_SHA256, 'source_p5_result_sha256': protocol['p5_result_sha256'],
                  'source_p15_selection_sha256': protocol['p15_selection_sha256'], 'scenario': scenario,
                  'signal': str(signal), 'execution': str(close), 'books': books, 'source_batches': receipts}
        assert books['p5']['checkpoints'][str(signal)] == books['p15']['checkpoints'][str(signal)]
        stopped = {arm: book['engine']['unknown'] for arm, book in books.items() if book['engine']['unknown'] is not None}
        if stopped:
            return {**report, 'status': 'blocked_model_execution', 'stops': stopped}
        assert all(book['engine']['last_completed_session'] == str(end) and book['accounting']['independent_signal_batches'] == 1
                   and book['accounting']['independent_daily_nav_marks'] == 2 for book in books.values())
        assert p8.plain(books['p5']) == records['p8']['books']['budget']
        summary = {arm: p8.summarize(book, signal, close, initial, receipts[arm]) for arm, book in books.items()}
        assert p8.plain(summary['p5']) == records['p8']['summary']['budget']
        return {**report, 'status': 'complete', 'p5_matches_p8_budget_book': True, 'summary': summary,
                'comparison': decompose(books, summary, signal)}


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
