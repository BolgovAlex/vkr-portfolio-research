"""Compare candidate buy fractions on the accepted 2020 and 2021 accounting tapes."""

import argparse
from collections import Counter
from contextlib import nullcontext
from datetime import date
from decimal import Context, Decimal as D, localcontext
from hashlib import sha256
import json
from pathlib import Path
from unittest.mock import patch

from research.mop_dynamic_policy.nominal_backtest import run as nominal
from research.mop_dynamic_policy.order_policy import policy
from research.mop_dynamic_policy.transfer_annual_2021 import run as annual
from research.mop_dynamic_policy.transfer_inputs_2021.gaps import restore
from research.mop_dynamic_policy.transfer_inputs_2021.run import FIRST, LAST, LEDGER_RULE, RULE
from research.mop_dynamic_policy.transfer_inputs_2021.source import source_rights, source_tape
from research.mop_dynamic_policy.transfer_replay_2021.run import certified_retry
from tools.stage_close.s03 import file_info, load_json


HERE = Path(__file__).resolve().parent
RISK_2020 = HERE.parent / 'nominal_backtest/slippage_sensitivity/result.json'
RISK_2021 = annual.HERE / 'result.json'
NAME = 'boosted_risk_10bp'
OLD_CANDIDATES = policy._candidates
STEPS = 8
TRACE_FIELDS = ('accounting', 'daily', 'submitted', 'fills', 'signals', 'summary')


class FractionalRiskPosition(RuntimeError):
    def __init__(self, day, quantities):
        self.day = day
        self.quantities = quantities
        super().__init__(f'{day}: месячная огибающая требует целые количества, дробные позиции {quantities}')


def order_key(orders, index):
    return tuple(sorted(orders, key=lambda row: (index[row.id], row.quantity, row.limit)))


def scaled_orders(orders, eighths):
    result = []
    for order in orders:
        if order.quantity < 0:
            result.append(order)
        else:
            quantity = order.quantity * eighths // STEPS
            if quantity:
                result.append(policy.Order(order.id, quantity, order.limit))
    return tuple(result)


def refined_candidates(orders, index):
    seen = set()
    for name, package in OLD_CANDIDATES(orders, index):
        seen.add(order_key(package, index))
        yield name, package
    for eighths in (1, 2, 3, 5, 6, 7):
        package = scaled_orders(orders, eighths)
        key = order_key(package, index)
        if key not in seen:
            seen.add(key)
            yield f'buys_{eighths}_of_8', package


def describe(package):
    return {'name': package.name, 'orders': package.orders,
            'buy_shares': sum(row.quantity for row in package.orders if row.quantity > 0),
            'submitted_notional_usd': package.submitted_notional, 'passes_risk_limit': package.passes_risk_limit,
            'upper_loss_probability': package.upper_loss_probability, 'expected_log_gross': package.expected_log_gross}


def choice_key(package):
    if package.passes_risk_limit:
        return 0, package.expected_log_gross.copy_negate(), package.submitted_notional, package.name
    return 1, package.upper_loss_probability, package.submitted_notional, package.name


def audit_grid(names, held, cash, fee, base_orders, coarse, refined):
    index = {issue: position for position, issue in enumerate(names)}
    orders = policy._normalize_orders(base_orders, index)
    candidates = dict(refined_candidates(orders, index))
    by_name = {p.name: p for p in refined.packages}
    rejection = dict(refined.rejected)
    if (any(by_name.get(p.name) != p for p in coarse.packages)
            or any(rejection.get(name) != reason for name, reason in coarse.rejected)):
        raise ValueError('Изменились оценки прежних кандидатов на общем состоянии')
    comparison = choice_key(refined.selected), choice_key(coarse.selected)
    if comparison[0] > comparison[1] or refined.risk_breach > coarse.risk_breach:
        raise ValueError('Расширенная сетка ухудшила исходное правило выбора')
    with localcontext(Context(prec=50)):
        for package in refined.packages:
            cash_needed = sum((row.quantity * row.limit * (D(1) + D(str(fee)))
                               for row in package.orders if row.quantity > 0), D(0))
            sold = Counter()
            for row in package.orders:
                if row.quantity < 0:
                    sold[row.id] -= row.quantity
            if cash_needed > D(str(cash)) or any(qty > held[index[issue]] for issue, qty in sold.items()):
                raise ValueError('Пакет нарушил ограничение денег с комиссией или количества в позиции')
    label_for_orders = {order_key(package, index): name for name, package in candidates.items()}
    steps = []
    for eighths in range(STEPS + 1):
        name = label_for_orders[order_key(scaled_orders(orders, eighths), index)]
        p = by_name.get(name)
        steps.append({'eighths': eighths, 'package': name, 'upper_loss_probability': p.upper_loss_probability if p else None,
                      'rejected': rejection.get(name)})
    risks = [row['upper_loss_probability'] for row in steps if row['upper_loss_probability'] is not None]
    if risks != sorted(risks):
        raise ValueError('При росте покупок и фиксированных продажах верхняя вероятность снизилась')
    return {'base_orders': orders, 'coarse_selected': describe(coarse.selected), 'refined_selected': describe(refined.selected),
            'same_state_choice_improved': comparison[0] < comparison[1],
            'same_state_expected_log_gain': (refined.selected.expected_log_gross - coarse.selected.expected_log_gross
                                             if refined.selected.expected_log_gross.is_finite()
                                             and coarse.selected.expected_log_gross.is_finite() else None),
            'fixed_sales_scale_risks': steps, 'refined_rejections': refined.rejected,
            'coarse_evaluated': len(coarse.packages), 'refined_evaluated': len(refined.packages)}


def replay(study, tape, settings, use_refined):
    original_replay = nominal.replay_targets
    chooser = nominal.choose_order_package
    audits = {}

    def intercept(inputs, plan, target, *, name, order_fraction=D(1), package_policy=None):
        if package_policy is None:
            raise ValueError('Нужна принятая политика выбора пакета')

        def package_for_signal(day, positions, prices, nav, cash, fee, orders):
            fractional = {key: value for key, value in positions.items() if value != value.to_integral_value()}
            if fractional:
                raise FractionalRiskPosition(day, fractional)

            def compare(names, returns, probabilities, held, marks, nav, cash, fee, base_orders, **options):
                if options.get('objective_slippage_bps') != 10:
                    raise ValueError('Цена в полезности отличается от заданных 10 б.п.')
                args = names, returns, probabilities, held, marks, nav, cash, fee, base_orders
                coarse = chooser(*args, **options)
                with patch.object(policy, '_candidates', refined_candidates):
                    refined = chooser(*args, **options)
                audit = audit_grid(names, held, cash, fee, base_orders, coarse, refined)
                if audits.setdefault(str(day), audit) != audit:
                    raise ValueError(f'{day}: сравнительные оценки пакетов расходятся в двух проверках счета')
                return refined if use_refined else coarse

            with patch.object(nominal, 'choose_order_package', compare):
                return package_policy(day, positions, prices, nav, cash, fee, orders)

        return original_replay(inputs, plan, target, name=name, order_fraction=order_fraction,
                               package_policy=package_for_signal)

    with patch.object(nominal, 'replay_targets', intercept):
        book = annual.try_one(NAME, 'boosted_risk', study, tape, settings)
    if set(audits) != set(book['signals']):
        raise ValueError('Протокол одинаковых состояний не покрывает решения книги')
    return annual.normalize(book), annual.normalize(audits)


def run_with_prefix(study, tape, settings, use_refined):
    try:
        return replay(study, tape, settings, use_refined)
    except FractionalRiskPosition as blocked:
        prefix_tape, prefix_settings = nominal.gate.through(tape, settings, blocked.day)
        prefix, audits = replay(study, prefix_tape, prefix_settings, use_refined)
        if prefix['status'] != 'complete' or str(blocked.day) in prefix['signals']:
            raise ValueError('Не воспроизведен денежный префикс до несовместимого решения') from blocked
        prefix.pop('summary')
        prefix.update(status='stopped_with_verified_prefix', stop=annual.normalize({
            'day': blocked.day, 'reason': 'fractional_position_in_integer_risk_envelope', 'positions': blocked.quantities}))
        return prefix, audits


def summarize(book, audits):
    accounting = book['accounting']
    risk = [row['package_audit'] for row in book['signals'].values()]
    probabilities = [D(next(item['upper_loss_probability'] for item in row['candidates']
                            if item['name'] == row['selected'])) for row in risk]
    return {'status': book['status'], 'stop': book.get('stop'), 'last_close': book['daily'][-1]['date'],
            'accounting': accounting, 'summary': book.get('summary'),
            'selected_packages': dict(Counter(row['selected'] for row in risk)),
            'highest_selected_monthly_probability': max(probabilities),
            'decisions_over_monthly_limit': sum(row['risk_breach'] for row in risk),
            'trace_sha256': {field: sha256(json.dumps(book[field], sort_keys=True).encode()).hexdigest()
                             for field in TRACE_FIELDS if field in book},
            'common_state_audit': audits}


def compare_calendar(reference, study, tape, settings, rights_context):
    first_signal = min(tape[2])
    first_execution = min(day for day in tape[3] if day > first_signal)
    short_tape, short_settings = nominal.gate.through(tape, settings, first_execution)
    with rights_context, certified_retry() as retries:
        coarse, coarse_audits = run_with_prefix(study, tape, settings, False)
        for field in TRACE_FIELDS:
            if coarse.get(field) != reference[field]:
                raise ValueError(f'{first_signal}: сохраненная книга без расширения расходится по {field}')
        refined, refined_audits = run_with_prefix(study, tape, settings, True)
        short_coarse, _ = replay(study, short_tape, short_settings, False)
        short_refined, _ = replay(study, short_tape, short_settings, True)
    for long_book, short_book in ((coarse, short_coarse), (refined, short_refined)):
        nominal.verify_prefix(long_book, short_book)
        if D(long_book['accounting']['maximum_nav_error_usd']) != 0:
            raise ValueError(f'{first_signal}: независимый денежный учет расходится')
    day = str(first_signal)
    def without_package(book):
        return {key: value for key, value in book['signals'][day].items() if key != 'package_audit'}
    if without_package(short_coarse) != without_package(short_refined) or coarse_audits[day] != refined_audits[day]:
        raise ValueError(f'{day}: первое состояние или цель изменились до выбора пакета')
    last = refined['daily'][-1]['date']
    reference_nav = D(next(row['nav_usd'] for row in coarse['daily'] if row['date'] == last))
    evaluated = D(refined['daily'][-1]['nav_usd'])
    first = {'signal': day, 'execution': str(first_execution), 'verified_short_replay': True,
             'same_signal_state_and_targets': without_package(short_coarse),
             'coarse': {'submitted': short_coarse['submitted'][0], 'fills': short_coarse['fills']},
             'refined': {'submitted': short_refined['submitted'][0], 'fills': short_refined['fills']}}
    return {'coarse': summarize(coarse, coarse_audits), 'refined': summarize(refined, refined_audits),
            'first_decision': first, 'solver_retries': retries,
            'same_last_close': {'date': last, 'full_year': refined['status'] == 'complete',
                                'coarse_nav_usd': reference_nav, 'refined_nav_usd': evaluated,
                                'refined_minus_coarse_nav_usd': evaluated - reference_nav}}


def calculate():
    inputs_20, plan_20, _, _, _ = nominal.common_inputs()
    first = compare_calendar(load_json(RISK_2020)['branch'], nominal.study_scenarios(), inputs_20, plan_20, nullcontext())
    raw, _ = source_tape(FIRST, LAST, load_json(RULE))
    earlier, base_rights, _ = source_rights(raw)
    tape, rights, _ = restore(earlier, base_rights, end=LAST)
    inputs_21, plan_21 = nominal.gate.through(tape, {**load_json(LEDGER_RULE), 'first_session': str(FIRST)}, LAST)
    second = compare_calendar(load_json(RISK_2021)['books'][NAME], annual.scenario_inputs(),
                              inputs_21, plan_21, rights.adapt())
    paths = (RISK_2020, RISK_2021, HERE / 'PROTOCOL.md', Path(__file__), Path(policy.__file__),
             Path(nominal.__file__), Path(annual.__file__), annual.FORECAST, annual.BASE_RANKS, annual.FULL_HISTORY)
    return {'inputs': [file_info(path) for path in paths], '2020': first, '2021': second}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--check', action='store_true')
    action.add_argument('--output', type=Path)
    args = parser.parse_args()
    payload = json.dumps(calculate(), ensure_ascii=False, indent=2, sort_keys=True, default=str) + '\n'
    if args.check:
        if payload != (HERE / 'result.json').read_text(encoding='utf-8'):
            parser.exit(1, 'Сетка покупок и денежные повторы расходятся с result.json\n')
        print('Сетка покупок, одинаковые состояния и учет двух календарей совпали с квитанцией')
    else:
        args.output.write_text(payload, encoding='utf-8')


if __name__ == '__main__':
    main()
