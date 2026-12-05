"""Сравнить исполнение двух зафиксированных округлений в одном модельном закрытии."""

from argparse import ArgumentParser
from datetime import date
from decimal import Decimal as D, localcontext
from hashlib import sha256
from inspect import getfile
import json
from pathlib import Path
from unittest.mock import patch

from threadpoolctl import threadpool_limits

from research.algorithm_growth.conditional_execution.holding_allocation_cash_prefix import run as prefix


HERE = Path(__file__).resolve().parent
PROTOCOL_SHA256 = 'd6464acbd130049f47cd8999dac3f0419d5a971d7aec3ed33d6575c99836607d'
ARMS = ('floor', 'budget')


def checked_bytes(path, expected):
    data = path.read_bytes()
    if sha256(data).hexdigest() != expected:
        raise ValueError(f'Контрольная сумма отличается: {path}')
    return data


def plain(value):
    return json.loads(json.dumps(value, default=str, allow_nan=False))


def frozen_batches(p4, p5, case):
    assert p4['status'] == 'complete' and p5['status'] == 'admitted'
    assert p4['source']['execution_pairs'][case['signal']] == p5['execution'] == case['execution']
    assert p4['source']['access'] == case['access'] and p4['source']['regime'] == case['regime']
    first = p4['first_admission']
    floor = first['packages']['uniform']
    assert floor['status'] == prefix.PASS and floor['design_pass'] and floor['independent_pass']
    assert all(p5['risk'][name]['passed'] for name in ('design', 'independent'))
    assert floor['signal_positions'] == {} and D(floor['signal_nav_usd']) == D(floor['settled_cash_on_signal_usd'])
    assert floor['signal_nav_usd'] == p5['money']['starting_nav_usd'] == case['starting_nav_and_settled_cash_usd']
    assert floor['settled_cash_on_signal_usd'] == p5['money']['settled_cash_usd'] == case['starting_nav_and_settled_cash_usd']
    assert p5['money']['fee_bps'] == case['fee_bps']

    native = {row['security_id']: (row['native_lots'], D(row['signal_mark_usd']), D(row['limit_usd']))
              for row in first['names']}
    roundings = p5['rounding']['orders']
    assert {row['security_id']: (row['native_lots'], D(row['signal_mark_usd']), D(row['limit_usd']))
            for row in roundings} == native
    packages = {
        'floor': [(key, D(q), D(limit)) for key, q, limit in floor['orders']],
        'budget': [(row['security_id'], D(row['budget_lots']), D(row['limit_usd']))
                   for row in roundings if row['budget_lots']],
    }
    assert packages['floor'] == [(row['security_id'], D(row['floor_lots']), D(row['limit_usd']))
                                for row in roundings if row['floor_lots']]
    assert all(0 <= row['budget_lots'] - row['floor_lots'] <= 1 and row['budget_lots'] <= row['native_lots']
               for row in roundings)
    marks = {key: mark for key, (_, mark, _) in native.items()}
    fee = D(case['fee_bps']) / 10000
    receipts = {}
    for arm, orders in packages.items():
        assert len(orders) == case[f'{arm}_order_count']
        assert all(q > 0 and q == int(q) and limit == native[key][2] for key, q, limit in orders)
        marked = sum(q * marks[key] for key, q, _ in orders)
        reserve = sum(q * limit * (1 + fee) for _, q, limit in orders)
        assert marked == D(case[f'{arm}_signal_marked_usd'])
        assert reserve == D(floor['reserved_usd'] if arm == 'floor' else p5['money']['reserved_usd'])
        receipts[arm] = {'orders': orders, 'signal_marked_usd': marked, 'limit_cash_reserve_usd': reserve,
                         'design_pass': True, 'independent_pass': True}
    assert p5['rounding']['restored_marked_usd'] == case['budget_signal_marked_usd']
    assert receipts['budget']['signal_marked_usd'] - receipts['floor']['signal_marked_usd'] == D(case['added_planned_signal_marked_usd'])
    return receipts, marks


def allocation_row(row):
    if row is None:
        return D(0), D(0), D(0)
    submitted = D(row['lots'])
    filled = submitted if row['status'] == 'filled' else D(0)
    price = D(row['modeled_close_usd']) if row['modeled_close_usd'] is not None else D(0)
    assert submitted > 0 and (not filled or price > 0)
    return submitted, filled, price


def decompose(floor_orders, budget_orders, marks, planned_increment):
    left = {row['security_id']: row for row in floor_orders}
    right = {row['security_id']: row for row in budget_orders}
    assert len(left) == len(floor_orders) and len(right) == len(budget_orders) and left.keys() <= right.keys()
    comparison, exceptions, missing = [], [], []
    for key in sorted(right):
        floor, budget = left.get(key), right[key]
        q_floor, f_floor, p_floor = allocation_row(floor)
        q_budget, f_budget, p_budget = allocation_row(budget)
        assert 0 <= q_budget - q_floor <= 1
        cash_floor, cash_budget = f_floor * p_floor, f_budget * p_budget
        budget_common_filled = min(f_budget, q_floor)
        added_filled = f_budget - budget_common_filled
        added_gross = added_filled * p_budget
        common_gross_change = budget_common_filled * p_budget - cash_floor
        assert cash_budget - cash_floor == added_gross + common_gross_change
        shared_fields = ('limit_usd', 'modeled_close_usd', 'native_trade_access', 'source_halt')
        shared_evidence_matches = all(floor[field] == budget[field] for field in shared_fields) if floor else None
        common_fill_preserved = f_floor == budget_common_filled if floor else None
        row = {
            'security_id': key, 'signal_mark_usd': marks[key], 'floor': floor, 'budget': budget,
            'added_submitted_lots': q_budget - q_floor, 'added_filled_lots': added_filled,
            'floor_filled_lots': f_floor, 'budget_common_filled_lots': budget_common_filled,
            'added_filled_at_signal_marks_usd': added_filled * marks[key],
            'added_filled_gross_usd': added_gross, 'common_filled_gross_change_usd': common_gross_change,
            'gross_change_usd': cash_budget - cash_floor,
            'shared_evidence_matches': shared_evidence_matches, 'common_fill_preserved': common_fill_preserved,
        }
        if floor and (not shared_evidence_matches or not common_fill_preserved):
            exceptions.append(row)
        if budget['modeled_close_usd'] is None or (floor and floor['modeled_close_usd'] is None):
            missing.append(key)
        comparison.append(row)

    gross_change = sum(row['gross_change_usd'] for row in comparison)
    added_gross = sum(row['added_filled_gross_usd'] for row in comparison)
    added_at_signal_marks = sum(row['added_filled_at_signal_marks_usd'] for row in comparison)
    common_change = sum(row['common_filled_gross_change_usd'] for row in comparison)
    assert gross_change == added_gross + common_change
    assert sum(row['added_submitted_lots'] * row['signal_mark_usd'] for row in comparison) == planned_increment > 0
    return {
        'by_name': comparison, 'shared_order_count': len(left), 'shared_order_exceptions': exceptions,
        'nested_execution_confirmed': all(row['common_fill_preserved'] and row['shared_evidence_matches']
                                          for row in comparison if row['floor']),
        'source_price_missing_names': missing, 'added_submitted_lots': sum(row['added_submitted_lots'] for row in comparison),
        'added_filled_lots': sum(row['added_filled_lots'] for row in comparison),
        'added_planned_signal_marked_usd': planned_increment,
        'added_filled_at_signal_marks_usd': added_at_signal_marks,
        'added_filled_gross_usd': added_gross, 'common_filled_gross_change_usd': common_change,
        'gross_change_usd': gross_change,
        'gross_change_over_added_planned_signal_marked': gross_change / planned_increment,
        'added_filled_signal_marked_over_added_planned_signal_marked': added_at_signal_marks / planned_increment,
        'diagnostic_ratio_price_bases': {'numerator': 'modeled_execution_prices', 'denominator': 'signal_marks'},
    }


def summarize(book, signaled, execution, initial, receipt):
    day = book['checkpoints'][str(execution)]
    orders = book['execution'][str(signaled)]['orders']
    fills = book['fills']
    assert all(day == execution and q > 0 for day, _, q, _, _ in fills)
    assert {key: q for _, key, q, _, _ in fills} == {key: D(q) for key, q in day['positions'].items()}
    gross = sum(q * price for _, _, q, price, _ in fills)
    fees = sum(fee for _, _, _, _, fee in fills)
    distributions = D(book['accounting']['gross_distributions_usd'])
    assert gross + fees <= receipt['limit_cash_reserve_usd']
    assert day['settled_cash_usd'] == initial - gross - fees + distributions
    assert day['unsettled_sales_usd'] == 0
    assert day['marked_positions_usd'] == gross
    requested_lots = sum(D(row['lots']) for row in orders)
    filled_lots = sum(q for _, _, q, _, _ in fills)
    return {
        'signal_marked_usd': receipt['signal_marked_usd'], 'limit_cash_reserve_usd': receipt['limit_cash_reserve_usd'],
        'processed_orders': len(orders), 'filled_orders': len(fills), 'refused_orders': len(orders) - len(fills),
        'submitted_lots': requested_lots, 'filled_lots': filled_lots, 'refused_lots': requested_lots - filled_lots,
        'gross_execution_usd': gross, 'fees_usd': fees, 'cash_outflow_usd': gross + fees,
        'closing': day, 'execution_status_counts': book['execution'][str(signaled)]['status_counts'],
    }


def run():
    protocol = json.loads(checked_bytes(HERE / 'protocol.json', PROTOCOL_SHA256))
    case = protocol['case']
    first, execution, end = (date.fromisoformat(case[key]) for key in ('signal', 'execution', 'last_mark'))
    assert first == prefix.FIRST and execution == prefix.EXECUTIONS[first] == end
    assert Path.cwd().name == f'vkr-portfolio-research-{protocol["native_source_snapshot"]}'
    p5_dir = HERE.parent / 'holding_allocation_lot_budget'
    locked_p4 = json.loads(checked_bytes(prefix.HERE / 'result.json', protocol['p4_result_sha256']))
    p4 = json.loads(checked_bytes(prefix.HERE / 'protocol.json', protocol['p4_protocol_sha256']))
    checked_bytes(Path(getfile(prefix)), protocol['p4_runner_sha256'])
    locked_p5 = json.loads(checked_bytes(p5_dir / 'result.json', protocol['p5_result_sha256']))
    checked_bytes(p5_dir / 'protocol.json', protocol['p5_protocol_sha256'])
    assert locked_p5['source_result_sha256'] == protocol['p4_result_sha256']
    assert locked_p4['protocol_sha256'] == protocol['p4_protocol_sha256']
    assert locked_p5['protocol_sha256'] == protocol['p5_protocol_sha256']
    initial, fee = D(case['starting_nav_and_settled_cash_usd']), D(case['fee_bps']) / 10000
    gate = prefix.GATE

    with localcontext() as money, threadpool_limits(limits=1):
        money.prec = 40
        receipts, frozen_marks = frozen_batches(locked_p4, locked_p5, case)
        tape, settings, windows, rights, config, rule, grid, profile, selection_seed, evaluation_seed, evidence = prefix.inputs(p4)
        assert evidence == locked_p4['source']
        tape, settings = gate.through(tape, settings, end)
        assert list(tape[2]) == [first] and list(tape[3]) == [first, execution]
        retries = []
        context = prefix.annual.year.retry_certified_design(windows[first], rule, config, selection_seed[first], retries)
        names, _, law, _, _, _, token = context
        scenario = {'roster_count': len(names), 'selection_sha256': token, 'selection_seed': selection_seed[first],
                    'evaluation_seed': evaluation_seed[first], 'law_sha256': sha256(law.astype('<f8', copy=False).tobytes()).hexdigest()}
        assert scenario == locked_p4['scenarios'][str(first)] == locked_p5['scenario']
        assert set(frozen_marks) <= set(names)
        books = {}
        with rights.adapt(), patch.object(gate, 'ORIGIN', first), patch.object(
                gate, 'independent_assess', prefix.DEVELOPMENT.active_independent_assess):
            for arm in ARMS:
                orders = receipts[arm]['orders']

                def choose(current, profile_arg, config_arg, method, held, prices, nav, cash, rate, band, fractions, seed):
                    assert current is context and method == 'equal' and not held and nav == cash == initial and rate == fee
                    assert seed == evaluation_seed[first]
                    assert all(prices[key] == mark for key, mark in frozen_marks.items())
                    encoding = {key: (q + D('.5')) * prices[key] / nav for key, q, _ in orders}
                    assert gate.replay.nominal_orders(encoding, prices, held, nav, cash, rate, band) == orders
                    assert gate.replay.independent_orders(encoding, prices, held, nav, cash, rate, band) == tuple(orders)
                    return encoding, orders, {
                        'status': 'fixed_previously_admitted_batch', 'selection_draws_sha256': token,
                        'signal_positions': {}, 'signal_nav_usd': str(nav), 'settled_cash_on_signal_usd': str(cash),
                        'two_order_generators_match': True,
                    }

                with patch.object(gate, 'choose_orders', choose):
                    account = gate.ledger_case('equal', tape, settings, {first: context}.__getitem__,
                                               evaluation_seed.__getitem__, grid, config, profile)
                books[arm] = prefix.pack_book(account, tape)

        report = {'protocol_sha256': PROTOCOL_SHA256, 'preflight_protocol_sha256': protocol['preflight_protocol_sha256'],
                  'p4_result_sha256': protocol['p4_result_sha256'],
                  'p5_result_sha256': protocol['p5_result_sha256'], 'scenario': scenario, 'solver_retries': retries,
                  'signal': str(first), 'execution': str(execution), 'market_regime': case['regime'], 'access': case['access'],
                  'source_batches': receipts, 'books': books}
        assert books['floor']['checkpoints'][str(first)] == books['budget']['checkpoints'][str(first)]
        assert not books['floor']['checkpoints'][str(first)]['positions']
        stops = {arm: book['engine']['unknown'] for arm, book in books.items() if book['engine']['unknown'] is not None}
        if stops:
            return {**report, 'status': 'blocked_model_execution', 'stops': stops}
        assert all(book['engine']['last_completed_session'] == str(end) and book['accounting']['independent_signal_batches'] == 1
                   and book['accounting']['independent_daily_nav_marks'] == 2 for book in books.values())
        old_floor = locked_p4['books']['uniform']
        assert plain(books['floor']['daily']) == [row for row in old_floor['daily'] if row['date'] <= str(execution)]
        assert plain(books['floor']['fills']) == [row for row in old_floor['fills'] if row[0] == str(execution)]
        assert plain(books['floor']['execution'][str(first)]) == old_floor['execution'][str(first)]
        summary = {arm: summarize(book, first, execution, initial, receipts[arm]) for arm, book in books.items()}
        comparison = decompose(books['floor']['execution'][str(first)]['orders'], books['budget']['execution'][str(first)]['orders'],
                               frozen_marks, D(case['added_planned_signal_marked_usd']))
        assert comparison['gross_change_usd'] == summary['budget']['gross_execution_usd'] - summary['floor']['gross_execution_usd']
        return {**report, 'status': 'complete', 'floor_matches_accepted_p4_execution': True,
                'summary': summary, 'comparison': comparison}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    path = HERE / 'result.json'
    payload = (json.dumps(run(), ensure_ascii=False, indent=2, allow_nan=False, default=str) + '\n').encode()
    if args.check:
        assert path.read_bytes() == payload
    else:
        path.write_bytes(payload)
    print(sha256(payload).hexdigest())


if __name__ == '__main__':
    main()
