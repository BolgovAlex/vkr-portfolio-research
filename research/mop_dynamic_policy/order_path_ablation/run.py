"""Replace each actually shortened order package once on the frozen account."""

import argparse
from contextlib import nullcontext
from datetime import date
import json
from pathlib import Path
from unittest.mock import patch

from research.mop_dynamic_policy.nominal_backtest import run as nominal
from research.mop_dynamic_policy.order_policy.policy import ALPHA
from research.mop_dynamic_policy.transfer_annual_2021.run import normalize, scenario_inputs, try_one
from research.mop_dynamic_policy.transfer_inputs_2021.gaps import restore
from research.mop_dynamic_policy.transfer_inputs_2021.run import FIRST, LAST, LEDGER_RULE, RULE
from research.mop_dynamic_policy.transfer_inputs_2021.source import source_rights, source_tape
from research.mop_dynamic_policy.transfer_replay_2021.run import certified_retry
from tools.stage_close.s03 import file_info, load_json


HERE = Path(__file__).resolve().parent
MOP = HERE.parent
RISK_2020 = MOP / 'nominal_backtest/slippage_sensitivity/result.json'
RISK_2021 = MOP / 'transfer_annual_2021/result.json'
D = nominal.D


def normalized_orders(orders):
    return [(key, int(amount), D(limit)) for key, amount, limit in orders]


def summarize_fills(book, day):
    fills = [(key, int(qty), D(price), D(fee)) for stamp, key, qty, price, fee in book['fills'] if stamp == day]
    return {
        'fills': len(fills),
        'buy_notional_usd': sum(D(qty) * price for _, qty, price, _ in fills if qty > 0),
        'sale_notional_usd': sum(D(-qty) * price for _, qty, price, _ in fills if qty < 0),
        'commission_usd': sum(fee for _, _, _, fee in fills),
    }


def replace_once(day):
    original = nominal.replay_targets

    def intercept(inputs, settings, target_policy, *, name, order_fraction=D(1), package_policy=None):
        if package_policy is None:
            raise ValueError('Для контрфакта нужен исходный механизм выбора пакета')

        def one_time(signal, held, prices, nav, cash, fee, orders):
            selected, audit = package_policy(signal, held, prices, nav, cash, fee, orders)
            if signal == day:
                return tuple(orders), {**audit, 'forced_standard_package': True}
            return selected, audit

        return original(inputs, settings, target_policy, name=name, order_fraction=order_fraction,
                        package_policy=one_time)

    return patch.object(nominal, 'replay_targets', intercept)


def compare_year(receipt, study, inputs, settings, context):
    signal_order = list(receipt['signals'])
    terminal = receipt['daily'][-1]['date']
    base_daily = {row['date']: row for row in receipt['daily']}
    base_submitted = {day: normalized_orders(orders) for day, _, orders in receipt['submitted']}
    costs = {}
    with context, certified_retry() as retries:
        for index, signal in enumerate(signal_order):
            state = receipt['signals'][signal]
            audit = state['package_audit']
            if audit['selected'] == 'base':
                continue
            selected_day = date.fromisoformat(signal)
            next_boundary = signal_order[index + 1] if index + 1 < len(signal_order) else terminal
            covered, plan = nominal.gate.through(inputs, settings, date.fromisoformat(next_boundary))
            session = next(day.isoformat() for day in inputs[3] if day > selected_day)
            start = len(retries)
            with replace_once(selected_day):
                book = normalize(try_one('boosted_risk_10bp', 'boosted_risk', study, covered, plan))
            for attempt in retries[start:]:
                attempt['replacement_signal'] = signal
            historical_orders = [row for row in receipt['submitted'] if row[0] < signal]
            historical_fills = [row for row in receipt['fills'] if row[0] <= signal]
            original_marks = [row for row in receipt['daily'] if row['date'] <= signal]
            if ([row for row in book['submitted'] if row[0] < signal] != historical_orders
                    or [row for row in book['fills'] if row[0] <= signal] != historical_fills
                    or [row for row in book['daily'] if row['date'] <= signal] != original_marks):
                raise ValueError(f'До выбранной заявки состояние изменилось {signal}')
            previous, alternate = [dict(row) for row in (state, book['signals'][signal])]
            previous.pop('package_audit')
            forced = alternate.pop('package_audit').get('forced_standard_package')
            submitted = next(normalized_orders(orders) for day, _, orders in book['submitted'] if day == signal)
            if (previous != alternate or not forced or submitted != normalized_orders(state['full_local_orders'])
                    or submitted == base_submitted[signal]):
                raise ValueError(f'На выбранной дате заменился не только пакет {signal}')
            candidates = {row['name']: row for row in audit['candidates']}
            base_risk = D(candidates['base']['upper_loss_probability'])
            selected_risk = D(candidates[audit['selected']]['upper_loss_probability'])
            replacement = {
                'scheduled_execution': session, 'next_boundary': next_boundary, 'original_package': audit['selected'],
                'modeled_full_package_upper_risk': base_risk, 'modeled_selected_upper_risk': selected_risk,
                'full_package_passes_limit': base_risk <= ALPHA, 'selected_package_passes_limit': selected_risk <= ALPHA,
                'original_fills': summarize_fills(receipt, session), 'standard_fills': summarize_fills(book, session),
                'status': book['status'], 'common_prefix_through_signal': True,
            }
            if book['status'] == 'complete':
                replacement['full_minus_selected_next_nav_usd'] = D(book['daily'][-1]['nav_usd']) - D(
                    base_daily[next_boundary]['nav_usd'])
            else:
                replacement['missing_evidence'] = book['stop']
            costs[signal] = replacement
    return {'replacements': costs, 'solver_retries': retries}


def run():
    early_inputs, early_settings, _, _, _ = nominal.common_inputs()
    old_risk = load_json(RISK_2020)['branch']
    later_tape, _ = source_tape(FIRST, LAST, load_json(RULE))
    base, base_rights, _ = source_rights(later_tape)
    prepared, rights, _ = restore(base, base_rights, end=LAST)
    later_inputs, later_settings = nominal.gate.through(
        prepared, {**load_json(LEDGER_RULE), 'first_session': str(FIRST)}, LAST)
    later_risk = load_json(RISK_2021)['books']['boosted_risk_10bp']
    return {
        'inputs': [file_info(path) for path in (RISK_2020, RISK_2021, HERE / 'PROTOCOL.md', Path(__file__))],
        '2020': compare_year(old_risk, nominal.study_scenarios(), early_inputs, early_settings, nullcontext()),
        '2021': compare_year(later_risk, scenario_inputs(), later_inputs, later_settings, rights.adapt()),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    check = parser.parse_args().check
    content = json.dumps(run(), ensure_ascii=False, indent=2, default=str) + '\n'
    if not check:
        print(content, end='')
    elif content != (HERE / 'result.json').read_text(encoding='utf-8'):
        parser.exit(1, 'Одноразовые замены пакета разошлись с квитанцией\n')
    else:
        print('Одноразовые замены пакета совпали')


if __name__ == '__main__':
    main()
