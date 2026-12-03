"""Извлечь фактические сигнальные состояния из опубликованных веток М05."""

from argparse import ArgumentParser
from datetime import date
from decimal import Decimal as D
import gzip
from hashlib import sha256
import json
from pathlib import Path
from unittest.mock import patch

import numpy as np

import replay
from tools.s09.growth_preflight_policies import draw_sets


POLICY = 'conservative/markowitz/20'
BRANCHES = ('base', 'pair_12', 'pair_13')
PRIMARY = date(2021, 8, 31)
REFUSAL = '2021-08-02'
NEXT_EXECUTION = '2021-09-01'
REGIME = 1


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def save_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False, default=str) + '\n')


def sha_array(values):
    return sha256(values.tobytes(order='C')).hexdigest()


def whole_lots(value):
    number = D(value)
    assert number == int(number)
    return int(number)


def model_sales(book, day):
    sales = {}
    for stamp, key, amount, *_ in book['fills']:
        if stamp == day and D(amount) < 0:
            sales[key] = sales.get(key, D(0)) - D(amount)
    return sales


def refusal_records(case, day):
    submitted_day = '2021-07-30'
    orders = dict(case['orders'])[submitted_day]
    before = case['signals'][submitted_day]
    after = case['signals'][day]
    executed_sales = model_sales(case, REFUSAL)
    output = []
    for key, qty, limit in orders:
        submitted = -D(qty)
        if submitted <= 0:
            continue
        executed = executed_sales.get(key, D(0))
        refused = submitted - executed
        assert refused >= 0
        if not refused:
            continue
        earlier_units = D(before['holdings'].get(key, '0'))
        held = D(after['holdings'].get(key, '0'))
        sold_since = sum(-D(amount) for stamp, issue, amount, *_ in case['fills']
                         if REFUSAL < stamp <= day and key == issue and D(amount) < 0)
        retained = min(held, max(D(0), refused - sold_since))
        weight = D(after['target_weights'].get(key, '0'))
        target = int(D(after['nav']) * weight / D(after['marks'][key])) if weight else 0
        targeted_sale = sum(-D(current_qty) for issue, current_qty, _ in after['orders']
                            if issue == key and D(current_qty) < 0)
        assert targeted_sale == max(D(0), held - target)
        exceeds = min(retained, max(D(0), held - target))
        output.append({'security_id': key, 'submitted_on': submitted_day, 'execution_on': REFUSAL,
                       'submitted_sale': whole_lots(submitted), 'submitted_limit': limit,
                       'executed_sale': whole_lots(executed), 'refused_sale': whole_lots(refused),
                       'held_before_refusal': whole_lots(earlier_units),
                       'sold_after_refusal': whole_lots(sold_since), 'held_on_signal': whole_lots(held),
                       'target_quantity_on_signal': target, 'current_sale_quantity': whole_lots(targeted_sale),
                       'retained_from_refused_sale': whole_lots(retained),
                       'excess_from_refused_sale': whole_lots(exceeds)})
    return output


def run(protocol_path, out):
    pilot = json.loads(protocol_path.read_bytes())
    assert pilot['source_replay_revision'] == 'a9fb83d17089554d701ec3c3ab2f560dc4c4a904'
    assert pilot['book']['primary_signal'] == str(PRIMARY)
    branch_index = replay.HERE.parents[2] / pilot['inputs']['annual_branch_index']
    assert digest(branch_index) == pilot['sha256'][pilot['inputs']['annual_branch_index']]
    reference = json.loads(gzip.decompress(branch_index.read_bytes()))[REGIME]
    assert reference['mode'] == REGIME
    ref_rows = reference['results'][POLICY]
    settings, config, rule, seeds = replay.STRESS.annual.execution_settings(replay.paired.load_json(replay.STRESS.PROTOCOL))
    assert config['selection_paths'] == 768 and config['evaluation_paths'] == 4096
    fee = pilot['inputs']['fee_per_side_bps']
    assert D(str(settings['commission_bps_per_side'])) == D(fee)
    assert digest(replay.HERE / 'protocol.json') == reference['protocol_sha256']
    out.mkdir(parents=True, exist_ok=True)
    old_spec = replay.study_spec
    old_choose = replay.bounded_orders
    old_summarize = replay.summarize
    branch_order = iter(BRANCHES)
    books, draws = {}, {}
    current_book = None

    def study_spec(*args):
        p, token = old_spec(*args)
        return {**p, 'profiles': {'conservative': p['profiles']['conservative']},
                'methods': ['markowitz'], 'ceiling_percent': [20],
                'access': {k: p['access'][k] for k in BRANCHES}}, token

    def bounded(profile, config, sessions, cap, grid):
        choose_native = old_choose(profile, config, sessions, cap, grid)

        def choose(context, profile_arg, config_arg, method, held, prices, nav, cash, rate, band, grid, seed):
            nonlocal current_book
            weights, orders, audit = choose_native(context, profile_arg, config_arg, method, held, prices, nav,
                                                   cash, rate, band, grid, seed)
            signal = sessions[seed]
            if signal == min(sessions.values()):
                arm = next(branch_order)
                current_book = books[arm] = {'signals': {}}
            if signal < date(2021, 7, 30):
                return weights, orders, audit
            assert D(str(rate)) * 10000 == D(fee)
            roster, history, law, _, _, factors, draw_digest = context
            members = held.keys() | {order[0] for order in orders}
            names = tuple(key for key in roster if key in members)
            missing_names = sorted(members - set(names))
            active_targets = {key: str(value) for key, value in weights.items() if value}
            row = {'names': [*names, *missing_names],
                   'holdings': {key: whole_lots(qty) for key, qty in sorted(held.items())},
                   'marks': {key: prices[key] for key in sorted(members | active_targets.keys())},
                   'orders': [(key, whole_lots(qty), limit) for key, qty, limit in orders], 'nav': nav, 'settled_cash': cash, 'fee_bps': fee,
                   'target_weights': active_targets,
                   'raw_allocation_sha256': sha_array(context[4][method]),
                   'raw_allocation_roster_count': len(roster),
                   'stock_allocation_fraction_before_gate': audit['raw_equity_fraction'],
                   'submitted_fraction': audit['submitted_fraction'],
                   'gate_status': audit['status'], 'buy_orders': sum(qty > 0 for _, qty, _ in orders),
                   'selection_draws_sha256': draw_digest, 'missing_names': missing_names}
            current_book['signals'][str(signal)] = row
            if signal >= PRIMARY and (signal == PRIMARY or row['buy_orders']):
                index = (seed - seeds['evaluation_seed']) // 100
                columns = [roster.index(key) for key in names]
                design, evaluation, start_digest = draw_sets(law[:, columns], config, seeds, index)
                assert start_digest == draw_digest == audit['selection_draws_sha256']
                delta = float(np.max(np.abs(design - factors[:, -1, columns]), initial=0.))
                np.testing.assert_allclose(design, factors[:, -1, columns], rtol=4e-12, atol=1e-12)
                support = {'law_sha256': sha_array(law), 'history_sha256': sha_array(history),
                           'design_array_sha256': sha_array(design), 'evaluation_array_sha256': sha_array(evaluation),
                           'design_seed': seeds['selection_seed'] + index, 'evaluation_seed': seed,
                           'design_max_absolute_error_vs_gate': delta}
                key = arm_for_book(current_book, books), str(signal)
                draws[key] = (design, evaluation, support)
            return weights, orders, audit
        return choose

    def summarize(account, chronology, initial, cap, denied, execution):
        row, trace = old_summarize(account, chronology, initial, cap, denied, execution)
        arm = arm_for_book(current_book, books)
        assert row == ref_rows[arm], (arm, row, ref_rows[arm])
        current_book.update({'receipt': row, 'fills': trace['fills_common'], 'orders': trace['orders_common'],
                             'dates': execution, 'daily': {r['date']: r for r in trace['daily_common']},
                             'masked_sales': {stamp: [order for t, orders in trace['orders_common']
                                                      if execution[t] == stamp for order in orders
                                                      if (stamp, order[0]) in denied and D(order[1]) < 0]
                                              for stamp in sorted(set(execution.values()))}})
        return row, trace

    with patch.object(replay, 'study_spec', study_spec), patch.object(replay, 'bounded_orders', bounded), \
            patch.object(replay, 'summarize', summarize):
        replay.run(REGIME, out / 'regime-1.json')

    save_json(out / 'snapshot_full.json', books)
    books = json.loads((out / 'snapshot_full.json').read_bytes())
    base, outage, control = map(books.__getitem__, BRANCHES)
    assert base['orders'][7] == outage['orders'][7] == control['orders'][7]
    assert base['orders'][7][0] == '2021-07-30'
    assert outage['masked_sales'][REFUSAL] == control['masked_sales'][REFUSAL]
    assert len(outage['masked_sales'][REFUSAL]) == 10
    blocked_keys = {key for key, *_ in outage['masked_sales'][REFUSAL]}
    base_sales = model_sales(base, REFUSAL)
    assert not model_sales(outage, REFUSAL).keys() & blocked_keys
    assert not model_sales(control, REFUSAL).keys() & blocked_keys
    causal_sales = {key: whole_lots(base_sales[key]) for key in sorted(blocked_keys & base_sales.keys())}
    assert len(causal_sales) == 9
    assert prefix_hash(base, REFUSAL) == prefix_hash(outage, REFUSAL)
    assert prefix_hash(outage, NEXT_EXECUTION) == prefix_hash(control, NEXT_EXECUTION)
    states = [book['signals'][str(PRIMARY)] for book in (base, outage, control)]
    assert states[1] == states[2]
    assert len({state['raw_allocation_sha256'] for state in states}) == 1
    assert len({state['selection_draws_sha256'] for state in states}) == 1
    assert all(state['missing_names'] == ['CUSIP.67066G104'] for state in states)

    alternative = None
    scan = []
    for day in sorted(outage['signals']):
        if day < str(PRIMARY):
            continue
        matches = refusal_records(outage, day)
        triggered = [row['security_id'] for row in matches if row['excess_from_refused_sale'] > 0]
        base_excess = [row['security_id'] for row in refusal_records(base, day) if row['excess_from_refused_sale'] > 0]
        buys = outage['signals'][day]['buy_orders']
        scan.append({'signal': day, 'base_buy_order_count': base['signals'][day]['buy_orders'],
                     'pair_12_buy_order_count': buys, 'pair_12_known_unsold_excess_issues': triggered,
                     'base_known_unsold_excess_issues': base_excess,
                     'base_status': base['signals'][day]['gate_status'],
                     'pair_12_status': outage['signals'][day]['gate_status'],
                     'base_missing_return_support': base['signals'][day]['missing_names'],
                     'pair_12_missing_return_support': outage['signals'][day]['missing_names']})
        if day > str(PRIMARY) and triggered and buys and alternative is None:
            alternative = day

    cases = []
    paths = {}
    source_state_fields = ('names', 'holdings', 'marks', 'orders', 'nav', 'settled_cash', 'fee_bps')
    for day in (str(PRIMARY), alternative):
        if day is None:
            continue
        for arm in (BRANCHES if day == str(PRIMARY) else BRANCHES[:2]):
            case_id = arm if day == str(PRIMARY) else f'{arm}_{day.replace("-", "")}'
            book = books[arm]
            state = book['signals'][day]
            matches = refusal_records(book, day)
            design, independent, support = draws[(arm, day)]
            paths[f'{case_id}_design'] = design
            paths[f'{case_id}_evaluation'] = independent
            daily = book['daily'][day]
            held_value = sum(D(qty) * D(state['marks'][key]) for key, qty in state['holdings'].items())
            assert held_value == D(daily['marked_positions_usd'])
            assert D(state['settled_cash']) == D(daily['settled_cash_usd'])
            assert held_value + sum(D(daily[key]) for key in ('settled_cash_usd', 'unsettled_sales_usd',
                                                            'dividend_receivables_usd')) == D(state['nav'])
            cases.append({'id': case_id, 'branch': arm, 'signal': day,
                          **{k: state[k] for k in source_state_fields},
                          'known_unsold_excess': any(row['excess_from_refused_sale'] > 0 for row in matches),
                          'known_refusals': matches, 'scheduled_execution': book['dates'][day],
                          'missing_return_support': state['missing_names'],
                          'raw_allocation_sha256': state['raw_allocation_sha256'],
                          'raw_allocation_roster_count': state['raw_allocation_roster_count'],
                          'masked_closes': reference['masks'][arm]['dates'],
                          'masked_sales_on_2021_08_02': book['masked_sales'][REFUSAL],
                          'incremental_sales_prevented_by_mask_on_2021_08_02': causal_sales if arm != 'base' else {},
                          'model_fills_by_session': {stamp: [fill for fill in book['fills'] if fill[0] == stamp]
                                                     for stamp in (REFUSAL, book['dates'][day])},
                          'book_marks_by_session': {stamp: book['daily'][stamp]
                                                    for stamp in (REFUSAL, day, book['dates'][day])},
                          'buy_orders': state['buy_orders'], 'gate_status': state['gate_status'],
                          'stock_allocation_fraction_before_gate': state['stock_allocation_fraction_before_gate'],
                          'submitted_fraction': state['submitted_fraction'],
                          'gate_selection_draws_sha256': state['selection_draws_sha256'],
                          'settled_cash_plus_other_assets': daily, 'source_trace_sha256': book['receipt']['trace_sha256'],
                          'paths': support})
    assert all(case['known_unsold_excess'] for case in cases if case['signal'] == str(PRIMARY))
    assert len(cases[0]['known_refusals']) == 2
    assert len(cases[1]['known_refusals']) == len(cases[2]['known_refusals']) == 11
    data_path = out / 'supported_terminal_returns.npz'
    np.savez_compressed(data_path, **paths)
    save_json(out / 'bound_inputs.json', {'protocol_sha256': digest(protocol_path), 'paths_sha256': digest(data_path),
                                  'source_index_sha256': digest(branch_index), 'regime': REGIME, 'policy': POLICY,
                                  'missing_return_treatment': 'Нижняя физическая граница доходности акции, отдельный стресс',
                                  'source_replay_revision': pilot['source_replay_revision'],
                                  'source_runtime_sha256': reference['source_sha256'],
                                  'causal_pairs': [['pair_12', 'pair_13']],
                                  'prefix_sha256': {'base_pair_12_before_2021_08_02': prefix_hash(base, REFUSAL),
                                                    'pair_12_pair_13_before_2021_09_01': prefix_hash(outage, NEXT_EXECUTION)},
                                  'alternative_scan': scan, 'alternative_signal': alternative, 'cases': cases})


def arm_for_book(current, books):
    return next(arm for arm, book in books.items() if book is current)


def prefix_hash(book, boundary):
    return replay.digest({key: [row for row in book[key] if row[0] < boundary] for key in ('orders', 'fills')}
                         | {'daily': [row for day, row in book['daily'].items() if day < boundary]})


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--protocol', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    run(args.protocol, args.out)
