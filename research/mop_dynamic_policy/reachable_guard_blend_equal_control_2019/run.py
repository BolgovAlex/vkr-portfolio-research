"""Compare individual Kelly weights with equal weights on the active Kelly support in 2019."""

import argparse
from contextlib import contextmanager
from fractions import Fraction
import json
from math import log
from pathlib import Path
from unittest.mock import patch

import pandas as pd
from threadpoolctl import threadpool_limits

from research.mop_dynamic_policy.reachable_guard_allocation_control import run as control
from research.mop_dynamic_policy.reachable_guard_forecast_2019 import run as transfer
from tools.stage_close.s03 import file_info, load_json


HERE = Path(__file__).resolve().parent
PAIR, ENGINE, BLEND, YEAR = transfer.pair, transfer.ENGINE, transfer.blend, transfer.year
REFERENCE = transfer.HERE / 'result.json'
TOLERANCE = 1e-12
PINS = {
    HERE / 'PROTOCOL.md': '4babcbd4dceb6530b54680eccf56876c2bc05523dbb1410429f4155ca512be9d',
    REFERENCE: 'f764985c76957e0406b4a769da18130f728819cbfd507e72a09ca5dd80d2e7fc',
    Path(transfer.__file__): '607ed42153ebf33aadc08a4869d48eed2d03777d10ee262835e9fd468a7b855f',
    Path(control.__file__): 'c151fadb477618f1d0bd7b46a56996092502dbaf399ad7dfda4308c83696624d',
}


@contextmanager
def record_equal_targets():
    run_checked = transfer.run_checked
    original_retry = PAIR.certified_retry
    original_state = ENGINE.nominal.state_scenarios
    allocations = []

    def checked(study, tape, setup, cap, limit, forecast):
        last_state = None
        calls = []

        def retain_support(law, name, held):
            nonlocal last_state
            codes, probabilities, scenarios, limits = original_state(law, name, held)
            last_state = (codes, name, probabilities, scenarios)
            return codes, probabilities, scenarios, limits

        @contextmanager
        def adapted_retry():
            with original_retry() as retries:
                certified = ENGINE.nominal.solve_allocation

                def solve(method, scenarios, probabilities, **options):
                    if (last_state is None or last_state[1] != forecast
                            or probabilities is not last_state[2] or scenarios is not last_state[3]):
                        raise ValueError('В решатель передан другой прогноз или порядок выпусков')
                    target, receipt = control.equal_target(certified, method, scenarios, probabilities, options)
                    active = [key for key, weight in zip(last_state[0], target.weights, strict=True) if weight > 0]
                    if len(active) != receipt['positions']:
                        raise ValueError('Изменилась мощность набора с положительным весом Келли')
                    calls.append(receipt | {'positive_weight_issues': active})
                    return target

                with patch.object(ENGINE.nominal, 'solve_allocation', solve):
                    yield retries

        with (patch.object(PAIR, 'certified_retry', adapted_retry),
              patch.object(ENGINE.nominal, 'state_scenarios', retain_support)):
            returned = run_checked(study, tape, setup, cap, limit, forecast)
        decision_dates = list(returned[2])
        count = len(decision_dates)
        if len(calls) != 2 * count or calls[:count] != calls[count:]:
            raise ValueError('Равные цели разошлись в двух циклах учета')
        allocations.append(dict(zip(decision_dates, calls[:count], strict=True)))
        return returned

    with patch.object(transfer, 'run_checked', checked):
        yield allocations


def compare(kelly_arm, kelly_book, equal_arm, equal_book):
    incomplete = {
        name: arm['stop'] for name, arm in (('kelly', kelly_arm), ('equal', equal_arm))
        if arm['book']['status'] != 'complete'
    }
    if incomplete:
        equal_dates = {str(row['date']) for row in equal_book['daily']}
        common = [str(row['date']) for row in kelly_book['daily'] if str(row['date']) in equal_dates]
        return {
            'state': 'blocked_at_missing_price_or_right',
            'annual_criterion_evaluated': False,
            'common_verified_closes': len(common),
            'last_common_verified_close': common[-1] if common else None,
            'both_physical_prefixes': {'kelly': kelly_arm['causal_prefix'], 'equal': equal_arm['causal_prefix']},
            'missing_inputs_by_arm': incomplete,
        }
    paired = control.contrast(kelly_book, equal_book)
    months = paired['months']
    growth = paired['log_growth_kelly_minus_equal']
    end_log = []
    for book in (kelly_book, equal_book):
        terminal, initial = (Fraction(book['daily'][at]['nav_usd']) for at in (-1, 0))
        end_log.append(log(terminal / initial))
    if len(months) != 12 or abs(growth - (end_log[0] - end_log[1])) > TOLERANCE:
        raise ValueError('Парные месяцы не воспроизводят чистый логарифмический рост')
    risk_delta = {field: kelly_arm['counts'][field] - equal_arm['counts'][field] for field in BLEND.RISK_FIELDS}
    return paired | {
        'state': 'complete',
        'annual_criterion_evaluated': True,
        'annual_net_log_growth': {'kelly': end_log[0], 'equal': end_log[1]},
        'kelly_minus_equal_risk_breaches': risk_delta,
        'kelly_passes_frozen_criterion': growth > TOLERANCE and all(value <= 0 for value in risk_delta.values()),
    }


def accepted_kelly(actual, expected):
    if actual['book']['status'] != 'complete':
        short = actual['causal_prefix']
        if short['stop'] is None and short != expected['causal_prefix']:
            raise ValueError('Завершенный короткий префикс Келли расходится с принятой квитанцией')
        return False
    if ENGINE.encoded(actual) != ENGINE.encoded(expected):
        raise ValueError('Плечо Келли и его хеши не совпали с принятой книгой')
    return True


def missing_mark(tape, session, issue):
    marks = tape[0].copy()
    key = pd.Timestamp(session), issue
    if pd.isna(marks.at[key, YEAR.MARK]):
        raise ValueError('Для отрицательной проверки нужна исходная цена закрытия')
    marks.at[key, YEAR.MARK] = float('nan')
    marks.at[key, 'quote_status'] = 'test_missing_held_close'
    return marks, *tape[1:]


def check_blocked_arms(study, tape, cap, limit, kelly, equal, accepted):
    if any(arm['book']['status'] != 'complete' for arm in (kelly, equal)):
        raise ValueError('Для отрицательных проверок нужны две полные контрольные книги')
    session, results = '2019-08-29', {}
    for variant, issue in (('kelly', 'CUSIP.H1467J104'), ('equal', 'CUSIP.G5960L103')):
        changed = missing_mark(tape, session, issue)
        left, left_book = transfer.arm(study, changed, cap, limit, BLEND.BLEND)
        with record_equal_targets():
            right, right_book = transfer.arm(study, changed, cap, limit, BLEND.BLEND)
        if accepted_kelly(left, accepted) != (variant == 'equal'):
            raise ValueError('Изменился исход отрицательного контроля Келли')
        if variant == 'kelly' and ENGINE.encoded(right) != ENGINE.encoded(equal):
            raise ValueError('Пропуск в Келли изменил принятую книгу равных весов')
        comparison = compare(left, left_book, right, right_book)
        missing = comparison['missing_inputs_by_arm']
        stop = missing[variant]['engine_stop']
        if (comparison['annual_criterion_evaluated'] or set(missing) != {variant}
                or comparison['common_verified_closes'] != 167
                or comparison['last_common_verified_close'] != '2019-08-28'
                or (stop['day'], stop['key'], stop['reason']) != (session, issue, 'test_missing_held_close')):
            raise ValueError(f'Не сохранился проверенный префикс остановки {variant}')
        results[variant] = comparison
    return results


def calculate(*, check_stops=False):
    direct = []
    for path, pin in PINS.items():
        entry = file_info(path)
        if entry['sha256'] != pin:
            raise ValueError(f'Изменился замороженный вход {path}')
        direct.append(entry)
    reference = load_json(REFERENCE)
    inputs, runtime = transfer.checked_inputs()
    transfer.joint.verify_items(reference['inputs'])
    if runtime != reference['setup']['runtime']:
        raise ValueError('Изменилась среда определения весов')
    cap = dict(PAIR.CAPS)[BLEND.CAP_NAME]
    limit = PAIR.guard.equal_step_limit()
    if cap != Fraction(1, 20) or Fraction(limit) != Fraction(reference['setup']['moment_limit']):
        raise ValueError('Разошлись принятые ограничения покупок и риска')
    study, support = BLEND.middle_study(YEAR.study(), load_json(YEAR.RANKS)['signals'])
    if support != reference['common_support']:
        raise ValueError('Разошлись поддержка и ранги замороженного прогноза')
    tapes, proof, _, _ = transfer.composed_tapes()
    if ENGINE.encoded(proof) != ENGINE.encoded(reference['composed_inputs']):
        raise ValueError('Изменилась принятая совместная лента')
    tape = tapes['joint_2019']
    with (threadpool_limits(limits=1),
          patch.object(PAIR.guard.policy, '_candidates', PAIR.guard.grid.refined_candidates)):
        kelly_arm, kelly_book = transfer.arm(study, tape, cap, limit, BLEND.BLEND)
        accepted = reference['layers']['joint_2019']['books'][BLEND.BLEND]
        matched = accepted_kelly(kelly_arm, accepted)
        with record_equal_targets() as allocations:
            equal_arm, equal_book = transfer.arm(study, tape, cap, limit, BLEND.BLEND)
        if check_stops:
            return check_blocked_arms(study, tape, cap, limit, kelly_arm, equal_arm, accepted)
    full_targets, prefix_targets = allocations
    if any(full_targets[day] != row for day, row in prefix_targets.items()):
        raise ValueError('Цели равных весов изменились при физической отсечке входов')
    if kelly_arm['causal_prefix']['scope'] != equal_arm['causal_prefix']['scope']:
        raise ValueError('Два плеча используют разные физические префиксы')
    return {
        'inputs': direct + inputs + [file_info(Path(__file__))],
        'setup': reference['setup'],
        'forecast': BLEND.BLEND,
        'joint_tape': proof,
        'common_support': support,
        'kelly_matches_published_receipt': matched,
        'arms': {'kelly': kelly_arm, 'equal': equal_arm},
        'equal_target_witnesses': full_targets,
        'matched_prefix_target_dates': sorted(prefix_targets),
        'comparison': compare(kelly_arm, kelly_book, equal_arm, equal_book),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--check-stops', action='store_true')
    flags = parser.parse_args()
    if flags.check_stops:
        checks = calculate(check_stops=True)
        print(json.dumps(checks, ensure_ascii=False, indent=2, default=str))
        return
    content = json.dumps(calculate(), ensure_ascii=False, indent=2, sort_keys=True, default=str, allow_nan=False) + '\n'
    output = HERE / 'result.json'
    if flags.write:
        output.write_text(content, encoding='utf-8')
    elif output.read_text(encoding='utf-8') != content:
        parser.exit(1, 'Контроль весов 2019 разошелся с квитанцией\n')
    print('Парные книги весов 2019 воспроизвелись')


if __name__ == '__main__':
    main()
