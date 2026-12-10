"""Replay an adaptive 2021 book with pre-signal Closing Cross order ceilings."""

import argparse
from datetime import date
from decimal import Decimal
from fractions import Fraction
from importlib.metadata import version
import json
from pathlib import Path
from platform import python_version
from unittest.mock import patch

from threadpoolctl import threadpool_limits

from research.mop_dynamic_policy.reachable_guard_forecast_blend import run as blend
from tools.stage_close.s03 import file_info, load_json


HERE = Path(__file__).resolve().parent
PAIR = blend.previous
GUARD = PAIR.guard
ANNUAL = GUARD.annual
LAG = HERE.parent / 'auction_lag_capacity_2021/result.json'
PINS = {
    HERE / 'PROTOCOL.md': '61c7870106843984b17f469d82c147a5ed3d83da09dce2eadc18e3f5fef6c368',
    LAG: '9c91e2cd1874d5dcd73d237e400e16c948b3a9d7d033b9510eb2523798c520e8',
    blend.HERE / 'result.json': '74152bd747b431823c04814a6f6a55ac68254bcf4d3d7d0a230143cce170a142',
    Path(blend.__file__): 'b25776fa4b4f69f249b443e260340004a42042bbf78d5feb362171120b2bc7ef',
}
RULES = (('control', None), ('participation_1bp', 1), ('participation_10bp', 10))


def known_volumes(listed, index):
    if listed.keys() != index.keys() or len(index) != 12:
        raise ValueError('Лаговый справочник должен покрывать 12 дат сигнала')
    for session, rows in listed.items():
        lag, execution = index[session]['lag'], index[session]['execution']
        if (not lag < session < execution or not index[session]['signal_at_utc'].startswith(session)
                or any(not isinstance(value, int) or value <= 0 for value in rows.values())
                or len(rows) != index[session]['known_q_positive']):
            raise ValueError(f'{session}: нарушена хронология, положительный объем или состав Q')
    return {date.fromisoformat(day): rows for day, rows in listed.items()}


def cap_orders(orders, volumes, bps):
    kept, audit = [], []
    for key, size, limit in orders:
        amount = int(size)
        if amount != size or not amount:
            raise ValueError('Ожидались ненулевые целые лоты')
        known = volumes.get(key)
        ceiling = None if bps is None or known is None else known * bps // 10_000
        retained = abs(amount) if ceiling is None else min(abs(amount), ceiling)
        if retained:
            kept.append((key, Decimal(retained if amount > 0 else -retained), limit))
        audit.append({'security_id': key, 'candidate_quantity': amount, 'lag_volume': known, 'ceiling_share_count': ceiling,
                      'quantity_after_volume_limit': retained if amount > 0 else -retained, 'limit_usd': limit})
    return tuple(kept), audit


def execute(year, baseline, scenarios, volumes, execution_days, cap, limit, bps):
    nominal = ANNUAL.nominal
    original_scope = PAIR.replay_scoped
    original_targets = nominal.replay_targets
    scopes = []

    def scoped(observe, replay, branch, study, tape, settings, limit, guarded, **options):
        arguments = observe, replay, branch, study, tape, settings, limit, guarded
        if not guarded:
            return original_scope(*arguments, **options)
        scope = {day: volumes[day] for day in tape[2]}
        audit = {}

        def replay_with_volume(inputs, settings, target, *, name, order_fraction=Decimal(1), package_policy=None):
            if package_policy is None or set(inputs[2]) != set(scope):
                raise ValueError('Даты доступных объемов расходятся с заявочным циклом')

            def limited(day, held, marks, nav, cash, fee, orders):
                adjusted, detail = cap_orders(orders, scope[day], bps)
                candidates = {key: (size, price) for key, size, price in adjusted}
                selected, decision = package_policy(day, held, marks, nav, cash, fee, adjusted)
                for key, size, price in selected:
                    if (key not in candidates or size * candidates[key][0] <= 0
                            or abs(size) > abs(candidates[key][0]) or price != candidates[key][1]):
                        raise ValueError('Новый пакет нарушил предварительный лимит объема')
                record = {'input_orders': detail, 'submitted': selected}
                compared = audit.setdefault(str(day), [])
                if compared and compared[0] != record:
                    raise ValueError(f'{day}: объемы расходятся между двумя циклами учета')
                compared.append(record)
                return selected, decision

            return original_targets(inputs, settings, target, name=name, order_fraction=order_fraction,
                                    package_policy=limited)

        with patch.object(nominal, 'replay_targets', replay_with_volume):
            outcome = original_scope(*arguments, **options)
        actual = {str(day): tuple(rows) for day, _, rows in outcome[0][0]['submitted']}
        if len(audit) != len(tape[2]) or any(len(rows) != 2 for rows in audit.values()):
            raise ValueError('Нет двух независимых проверок ограничений')
        for day, rows in audit.items():
            if tuple(rows[0]['submitted']) != actual[day]:
                raise ValueError(f'{day}: проверенные и поданные заявки не совпали')
        scopes.append(({day: rows[0] for day, rows in audit.items()}, len(scope)))
        return outcome

    with (patch.object(year, 'scenario_inputs', return_value=scenarios),
          patch.object(PAIR, 'replay_scoped', scoped)):
        book, trace, physical, retry = PAIR.replay_transfer(
            GUARD.observed_book, baseline, blend.BLEND, cap, limit)
    (full, full_days), (prefix, prefix_days) = scopes
    if (full_days != 12 or prefix_days != 1 or any(full[day] != row for day, row in prefix.items())
            or physical['forecasts'] != prefix_days):
        raise ValueError('Удаление будущих цен и объемов изменило заявки')
    rows = [item for day in full.values() for item in day['input_orders']]
    reduced = [r for r in rows if r['quantity_after_volume_limit'] != r['candidate_quantity']]
    daily = [Fraction(row['marked_positions_usd']) / Fraction(row['nav_usd']) for row in trace['daily']]
    for execution, key, quantity, _, _ in trace['fills']:
        signal = execution_days[execution]
        ceiling = volumes[signal].get(key)
        if bps is not None and ceiling is not None and abs(quantity) > ceiling * bps // 10_000:
            raise ValueError(f'{execution}/{key}: объем исполнения превысил ограничение')
    result = {
        'book': book, 'physical_prefix': physical, 'retries': retry,
        'summary': {'proposed_lines': len(rows), 'known_previous_volume_lines': sum(r['lag_volume'] is not None for r in rows),
                    'candidate_lines_reduced': len(reduced),
                    'candidate_shares_reduced': sum(abs(r['candidate_quantity']) - abs(r['quantity_after_volume_limit'])
                                                    for r in reduced),
                    'mean_equity_share': round(float(sum(daily) / len(daily)), 12),
                    'maximum_equity_share': round(float(max(daily)), 12)},
        'volume_decisions': full,
    }
    return result, trace


def calculate():
    inputs = [file_info(path) for path in PINS]
    for record, digest in zip(inputs, PINS.values(), strict=True):
        if record['sha256'] != digest:
            raise ValueError(f'Изменился замороженный вход {record["path"]}')
    source = load_json(LAG)
    reference = load_json(blend.HERE / 'result.json')
    baseline = load_json(blend.BASE)
    runtime = reference['setup']['runtime']
    if runtime != {'python': python_version(), **{name: version(name) for name in runtime if name != 'python'}}:
        raise ValueError('Изменилась среда годового повтора')
    for record in source['inputs'] + reference['inputs'] + baseline['inputs']:
        if file_info(ANNUAL.ROOT / record['path']) != record:
            raise ValueError(f'Изменился вход {record["path"]}')
    schedule = {
        day: {name: row[name] for name in ('lag', 'execution', 'signal_at_utc')}
        | {'known_q_positive': row['warm_base']['lag'].get('q_positive', 0)}
        for day, row in source['by_signal'].items()
    }
    volumes = known_volumes(source['lag_closing_cross_shares'], schedule)
    execution_days = {date.fromisoformat(row['execution']): date.fromisoformat(day) for day, row in schedule.items()}
    if len(execution_days) != len(volumes):
        raise ValueError('Даты исполнения пересекаются в общей ленте')
    year = GUARD.year_2021
    study, _ = blend.middle_study(
        year.scenario_inputs(), load_json(year.BASE_RANKS)['signals'] | load_json(year.FULL_HISTORY)['signals'])
    cap, limit = dict(PAIR.CAPS)[blend.CAP_NAME], GUARD.equal_step_limit()
    if Fraction(limit) != Fraction(reference['setup']['g']):
        raise ValueError('Изменилась граница риска')
    outcomes, traces = {}, {}
    with threadpool_limits(limits=1):
        for name, bps in RULES:
            outcomes[name], traces[name] = execute(year, baseline, study, volumes, execution_days, cap, limit, bps)
    original = reference['forecasts'][blend.BLEND]['calendar_2021']
    if ANNUAL.encoded(outcomes['control']['book']) != ANNUAL.encoded(original):
        raise ValueError('Исходная книга с усреднением не совпала')
    for name, _ in RULES[1:]:
        data, original = traces[name], traces['control']
        outcomes[name]['pair_vs_control'] = {
            'terminal_nav_delta_usd': Fraction(data['daily'][-1]['nav_usd']) - Fraction(original['daily'][-1]['nav_usd']),
            'matching_trace_fields': [key for key in ANNUAL.FIELDS if data[key] == original[key]],
        }
    ledger = traces['control']['daily']
    calendar = {'origin': str(ledger[0]['date']), 'terminal': str(ledger[-1]['date']),
                'marks': len(ledger), 'transitions': len(ledger) - 1}
    if calendar != {'origin': str(year.FIRST), 'terminal': str(year.LAST), 'marks': 253, 'transitions': 252}:
        raise ValueError('Не совпал зафиксированный календарь 2021')
    setup = {key: reference['setup'][key] for key in ('floor', 'g', 'power', 'runtime', 'steps', 'target')}
    return {'inputs': inputs + [file_info(Path(__file__))], 'setup': setup | {'calendar': calendar}, 'policy': blend.BLEND,
            'cap': cap, 'lag_signal_keys': sum(map(len, volumes.values())), 'arms': outcomes}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    flags = parser.add_mutually_exclusive_group(required=True)
    flags.add_argument('--write', action='store_true')
    flags.add_argument('--check', action='store_true')
    options = parser.parse_args()
    receipt = HERE / 'result.json'
    content = json.dumps(calculate(), ensure_ascii=False, sort_keys=True, indent=2, default=str) + '\n'
    if options.write:
        receipt.write_text(content, encoding='utf-8')
    elif receipt.read_text(encoding='utf-8') != content:
        parser.exit(1, 'Книги предсигнального лимита разошлись с квитанцией\n')
    print('Сверены три полные книги участия в Nasdaq Closing Cross')


if __name__ == '__main__':
    main()
