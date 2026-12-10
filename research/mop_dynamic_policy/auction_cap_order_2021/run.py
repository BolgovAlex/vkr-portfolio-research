"""Compare placement order of the equity and lagged-volume order ceilings."""

import argparse
from collections import defaultdict
from fractions import Fraction
import json
from pathlib import Path
from unittest.mock import patch

from research.mop_dynamic_policy.auction_lag_policy_2021 import run as stage
from tools.stage_close.s03 import file_info, load_json


HERE = Path(__file__).resolve().parent
LIMIT_BPS = 1
CONTROL, FORWARD = stage.RULES[:2]
REVERSED = 'equity_then_volume_1bp'
PINNED = {
    HERE / 'PROTOCOL.md': 'eb2ecd04761b3eeb6608aa66d2f22b4efe2bf65a807d8b7aa8350a551ad1025d',
    stage.HERE / 'result.json': 'befaf33fcea394cb6317f170183323267d0ac6732c28a835b1e15406b1bdd004',
    Path(stage.__file__): 'dfd10770b8a47a5da90de1451ae4137b387737f648a2766c447eacef99bbc31d',
}
CAP_MODULE = stage.PAIR.previous
ENGINE = stage.ANNUAL


def signed_orders(orders):
    mapped = {key: (int(quantity), limit) for key, quantity, limit in orders}
    if len(mapped) != len(orders) or any(int(quantity) != quantity for _, quantity, _ in orders):
        raise ValueError('Ожидались уникальные ключи и целые количества')
    return mapped


def quantities_and_limits(orders, after_5pct, after_participation, report, volumes):
    opening, sizing = signed_orders(orders), signed_orders(after_5pct)
    audit = {row['security_id']: row for row in report}
    caps = signed_orders(after_participation)
    rows = []
    for key, (quantity, limit) in opening.items():
        intermediate, price = sizing.get(key, (0, limit))
        end, limit_final = caps.get(key, (0, limit))
        volume = volumes.get(key)
        ceiling = None if volume is None else volume * LIMIT_BPS // 10_000
        expected = intermediate if ceiling is None else min(abs(intermediate), ceiling) * (-1 if intermediate < 0 else 1)
        if (quantity * intermediate < 0 or abs(intermediate) > abs(quantity)
                or (quantity < 0 and intermediate != quantity)
                or price != limit or limit_final != limit or expected != end
                or (intermediate and (audit[key]['lag_volume'] != volume
                                      or int(audit[key]['quantity_after_volume_limit']) != end))):
            raise ValueError(f'Неверный знак, количество или лимит после отсечек {key}')
        rows.append({'security_id': key, 'quantity_before_limits': quantity, 'quantity_after_equity': intermediate,
                     'lag_volume': volume, 'ceiling_share_count': ceiling, 'quantity_after_volume_limit': end,
                     'limit_usd': limit})
    return rows


def execute_reversed(execute, year, baseline, scenarios, volumes, execution_days, cap, limit):
    nominal = ENGINE.nominal
    unwrapped = nominal.replay_targets
    equity_cap = CAP_MODULE.cap_purchases
    volume_cap = stage.cap_orders
    cycles = defaultdict(list)
    active = []

    def late(orders, marks, equity, nav, fee, cap):
        if len(active) != 1:
            raise ValueError('Нет даты текущего выбора пакета')
        scope, entries = active[0]
        if entries:
            raise ValueError('Ограничения вычислены дважды для одного выбора пакета')
        after_equity, detail = equity_cap(orders, marks, equity, nav, fee, cap)
        retained, lines = volume_cap(after_equity, scope, LIMIT_BPS)
        used = sum(CAP_MODULE.contribution(Fraction(size), marks[key], Fraction(price), fee, cap)
                   for key, size, price in retained if size > 0)
        if used > detail['retained_purchase_usage_usd'] or used > detail['pretrade_budget_usd']:
            raise ValueError('Превышен расход бюджета после второй отсечки')
        entries.append({'orders': quantities_and_limits(orders, after_equity, retained, lines, scope),
                        'pretrade_budget_usd': detail['pretrade_budget_usd'],
                        'purchase_usage_after_equity_usd': detail['retained_purchase_usage_usd'],
                        'purchase_usage_after_both_usd': used})
        evidence = detail | {'retained_purchase_usage_usd': used,
                             'purchase_quantities_reduced': used < detail['original_purchase_usage_usd']}
        return retained, evidence

    def instrument(inputs, settings, target, *, name, order_fraction, package_policy):
        scoped_volumes = {day: volumes[day] for day in inputs[2]}

        def audit(day, held, marks, nav, cash, fee, orders):
            entries = []
            active.append((scoped_volumes[day], entries))
            try:
                selected, outcome = package_policy(day, held, marks, nav, cash, fee, orders)
            finally:
                active.pop()
            if entries:
                entry, = entries
                after = {row['security_id']: (row['quantity_after_volume_limit'], row['limit_usd'])
                         for row in entry['orders']}
                for key, quantity, price in selected:
                    if (key not in after or quantity * after[key][0] <= 0
                            or abs(quantity) > abs(after[key][0]) or price != after[key][1]):
                        raise ValueError(f'{day}/{key}: выбранный пакет выходит за предел количества')
                cycles[len(inputs[3]), str(day)].append(entry | {'submitted': selected})
            return selected, outcome

        return unwrapped(inputs, settings, target, name=name, order_fraction=order_fraction,
                         package_policy=audit if package_policy is not None else None)

    def no_early_cap(orders, available, bps):
        return volume_cap(orders, available, None)

    with (patch.object(nominal, 'replay_targets', instrument),
          patch.object(stage, 'cap_orders', no_early_cap),
          patch.object(CAP_MODULE, 'cap_purchases', late)):
        base, trace = execute(year, baseline, scenarios, volumes, execution_days, cap, limit, LIMIT_BPS)
    decisions, prefix = {}, {}
    for (length, day), records in sorted(cycles.items()):
        if len(records) != 2 or records[0] != records[1]:
            raise ValueError(f'{day}: расходится проверка двух денежных циклов')
        destination = decisions if length == 253 else prefix
        destination[day] = records[0]
    actual = {str(day): tuple(rows) for day, _, rows in trace['submitted']}
    if (set(decisions) != set(actual) or len(prefix) != 1 or not set(prefix) <= set(decisions)
            or any(prefix[day] != decisions[day] for day in prefix)
            or any(tuple(row['submitted']) != actual[day] for day, row in decisions.items())):
        raise ValueError('Разошлись заявки и физический префикс')
    rows = [row for item in decisions.values() for row in item['orders']]
    bound = [row for row in rows if row['quantity_after_equity'] != row['quantity_after_volume_limit']]
    quote = {**base['summary'],
             'candidate_lines_reduced': len(bound),
             'candidate_shares_reduced': sum(abs(x['quantity_after_equity']) - abs(x['quantity_after_volume_limit'])
                                             for x in bound),
             'known_volume_lines_with_quantity_after_equity': sum(
                 row['lag_volume'] is not None and bool(row['quantity_after_equity']) for row in rows),
             'known_volume_buy_lines_pre_equity': sum(
                 row['lag_volume'] is not None and row['quantity_before_limits'] > 0 for row in rows),
             'known_volume_buy_lines_above_ceiling_pre_equity': sum(
                 row['ceiling_share_count'] is not None and row['quantity_before_limits'] > row['ceiling_share_count']
                 for row in rows),
             'known_volume_sell_lines_reduced': sum(row['quantity_after_equity'] < 0 for row in bound)}
    return base | {'summary': quote, 'volume_decisions': decisions, 'prefix_volume_decisions': prefix}, trace


def comparisons(first, second):
    growth, growth_before = (Fraction(book['daily'][-1]['nav_usd']) for book in (second, first))
    return {'terminal_nav_delta_usd': growth - growth_before,
            'matching_trace_fields': [field for field in ENGINE.FIELDS if first[field] == second[field]],
            'first_differences': ENGINE.first_differences(first, second)}


def risk_evidence(arm, trace, moment_limit):
    alpha = Fraction(stage.GUARD.policy.ALPHA)
    rows = {}
    for day, row in trace['signals'].items():
        evaluated = row['package_audit']
        published = arm['book']['signals'][day]
        candidates = {item['name']: item for item in evaluated['candidates']}
        held_p = Fraction(candidates['hold']['upper_loss_probability'])
        selected_p = Fraction(candidates[evaluated['selected']]['upper_loss_probability'])
        held_moment = Fraction(published['holding_moment'])
        selected_moment = Fraction(published['selected_moment'])
        if (published['selected_package'] != evaluated['selected']
                or published['selected_monthly_probability_breach'] != (selected_p > alpha)
                or published['selected_moment_breach'] != (selected_moment > moment_limit)
                or published['holding_limit_breach'] != (held_p > alpha or held_moment > moment_limit)):
            raise ValueError(f'{day}: цифры риска расходятся с проверкой пакета')
        rows[day] = {'selected_package': evaluated['selected'], 'holding_probability': held_p,
                     'selected_probability': selected_p, 'holding_moment': held_moment,
                     'selected_moment': selected_moment}
    return rows


def calculate():
    paths = [file_info(path) for path in PINNED]
    if any(row['sha256'] != digest for row, digest in zip(paths, PINNED.values(), strict=True)):
        raise ValueError('Изменился протокол, код или принятая квитанция')
    reference = load_json(stage.HERE / 'result.json')
    original = stage.execute
    traces, late_book = {}, {}

    def compare_execute(year, baseline, scenarios, volumes, execution_days, cap, limit, bps):
        arm, trace = original(year, baseline, scenarios, volumes, execution_days, cap, limit, bps)
        traces[CONTROL[0] if bps is None else FORWARD[0]] = trace
        if bps == LIMIT_BPS:
            late_book[REVERSED], traces[REVERSED] = execute_reversed(
                original, year, baseline, scenarios, volumes, execution_days, cap, limit)
        return arm, trace

    with patch.object(stage, 'RULES', (CONTROL, FORWARD)), patch.object(stage, 'execute', compare_execute):
        repeat = stage.calculate()
    for name, _ in (CONTROL, FORWARD):
        if ENGINE.encoded(repeat['arms'][name]) != ENGINE.encoded(reference['arms'][name]):
            raise ValueError(f'Изменилась принятая книга {name}')
    arms = repeat['arms'] | late_book
    for name, row in arms.items():
        book = row['book']['book']
        if (book['sessions'] != 253 or book['decisions'] != 12
                or Fraction(book['accounting']['maximum_nav_error_usd']) or row['physical_prefix']['forecasts'] != 1):
            raise ValueError(f'Разошлись календарь, денежная сверка или префикс {name}')
    return {'inputs': paths + [file_info(Path(CAP_MODULE.__file__)), file_info(Path(__file__))],
            'setup': repeat['setup'], 'equity_cap': repeat['cap'], 'volume_bps': LIMIT_BPS,
            'arms': arms, 'risk_by_signal': {
                name: risk_evidence(row, traces[name], Fraction(repeat['setup']['g'])) for name, row in arms.items()},
            'reverse_vs_control': comparisons(traces[CONTROL[0]], traces[REVERSED]),
            'reverse_vs_forward': comparisons(traces[FORWARD[0]], traces[REVERSED])}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    options = parser.parse_args()
    result = json.dumps(calculate(), ensure_ascii=False, indent=2, default=str, allow_nan=False) + '\n'
    if options.check:
        if result != (HERE / 'result.json').read_text(encoding='utf-8'):
            parser.exit(1, 'Квитанция двух порядков ограничений расходится\n')
        print('Повторились три книги, точные лоты, порядок отсечек и денежная сверка')
    else:
        print(result, end='')


if __name__ == '__main__':
    main()
