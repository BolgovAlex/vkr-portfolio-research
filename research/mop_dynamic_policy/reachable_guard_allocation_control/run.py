"""Compare Kelly and equal targets on the same Kelly support before lot sizing."""

import argparse
from contextlib import contextmanager
from fractions import Fraction
from importlib.metadata import version
import json
from math import log
from pathlib import Path
from platform import python_version
from unittest.mock import patch

import numpy as np
from threadpoolctl import threadpool_limits

from research.mop_dynamic_policy.reachable_guard_forecast_pair import run as pair
from tools.stage_close.s03 import file_info, load_json


HERE = Path(__file__).resolve().parent
CAP_NAME = 'equity_5pct'
FORECAST = 'boosted_market'
ACTIVE = 1e-8
TOLERANCE = 1e-10
PINS = {
    HERE / 'PROTOCOL.md': 'f1ecfdab7000833ee65cc65cb6f9bbc0ff984be08f6d04e83498fd9265c5bb18',
    pair.HERE / 'result.json': '6f7975f7aabcdd901bc7142e7e84c2912cf49a516beb5f1428b2721f16acc372',
    pair.HERE / 'run.py': '92c53dac750310754022e2aede38b80cab2b082a75871c508beefff89e743614',
    pair.guard.HERE / 'result.json': 'b5c1fd4351080cd703c69f4b0507a881003734d57658a36c2397c0b395a230b8',
}


def equal_target(solve, method, scenarios, probabilities, options):
    if method != 'kelly':
        raise ValueError('В сравнении должны меняться только целевые веса Келли')
    kelly = solve(method, scenarios, probabilities, **options)
    if not kelly.success:
        raise ValueError(f'Нет решения контрольной задачи Келли: {kelly.status}')
    gross = float(kelly.weights.sum()) / (1 - kelly.fee_fraction)
    support = kelly.weights > ACTIVE
    if not support.any() and gross > ACTIVE:
        raise ValueError('Нельзя распределить ненулевой бюджет на пустой поддержке')
    equal = solve('equal', scenarios, probabilities, **{
        **options, 'max_weight': np.where(support, options['max_weight'], 0),
        'max_risky_weight': min(gross, options['max_risky_weight']),
    })
    if not equal.success:
        raise ValueError(f'Нет решения для равных весов: {equal.status}')
    common_weight = gross / int(support.sum()) if support.any() else 0
    normalized = equal.weights / (1 - equal.fee_fraction)
    discrepancy = abs(float(normalized.sum()) - gross)
    if (not np.allclose(normalized, support * common_weight, atol=TOLERANCE, rtol=0)
            or discrepancy > TOLERANCE
            or (normalized - options['max_weight'] > TOLERANCE).any()):
        raise ValueError(
            f'Равные веса расходятся: Келли={gross:.16g}, равные={normalized.sum():.16g}, '
            f'поддержка={support.sum()}, общий вес актива={common_weight:.16g}, '
            f'максимальная разница={abs(normalized - support * common_weight).max():.16g}')
    return equal, {
        'kelly_postfee_target_risky_weight': gross, 'equal_postfee_target_risky_weight': float(normalized.sum()),
        'positions': int(support.sum()), 'maximum_kelly_weight': float(kelly.weights.max()) / (1 - kelly.fee_fraction),
        'equal_weight_per_name': common_weight, 'target_weight_l1_change': float(abs(kelly.weights / (1 - kelly.fee_fraction) - normalized).sum()),
    }


def replay_equal(args, rights, weights, baseline, cap, limit):
    replay = pair.replay_scoped
    original_retry = pair.certified_retry
    nominal = pair.guard.annual.nominal
    allocations = []

    def scoped(observe, replay_book, branch, study, tape, settings, limit, guarded, **kwargs):
        args = observe, replay_book, branch, study, tape, settings, limit, guarded
        if not guarded:
            return replay(*args, **kwargs)
        calls = []

        @contextmanager
        def adapted_retry():
            with original_retry() as retries:
                certified = nominal.solve_allocation

                def solve(method, scenarios, probabilities, **options):
                    result, receipt = equal_target(certified, method, scenarios, probabilities, options)
                    calls.append(receipt)
                    return result

                with patch.object(nominal, 'solve_allocation', solve):
                    yield retries

        with patch.object(pair, 'certified_retry', adapted_retry):
            result = replay(*args, **kwargs)
        signals = result[0][2]
        count = len(signals)
        if len(calls) != 2 * count or calls[:count] != calls[count:]:
            raise ValueError('Целевые веса расходятся между двумя циклами учета')
        allocations.append(dict(zip(signals, calls[:count], strict=True)))
        return result

    with patch.object(pair, 'replay_scoped', scoped):
        outcome, traces = pair.execute_forecast(args, rights, weights, baseline, FORECAST, cap, limit)
    checks = {}
    for path, full, short in zip(traces, allocations[::2], allocations[1::2], strict=True):
        if len(full) != 12 or not short or any(full[day] != row for day, row in short.items()):
            raise ValueError(f'{path}: веса изменились после отсечения будущих сессий')
        checks[path] = {'targets': full, 'matched_prefix': sorted(short)}
    return outcome, traces, checks


def holdings(book):
    shares = [Fraction(row['marked_positions_usd']) / Fraction(row['nav_usd']) for row in book['daily']]
    return {'mean_close_equity_share': sum(shares) / len(shares), 'maximum_close_equity_share': max(shares)}


def contrast(kelly, equal):
    left, right = ({str(row['date']): Fraction(row['nav_usd']) for row in book['daily']} for book in (kelly, equal))
    if left.keys() != right.keys() or len(left) != 253:
        raise ValueError('У парных книг должны совпадать даты дневных закрытий')
    boundaries, deltas = pair.paired_months(*(dict(book, daily=[
        dict(row, date=str(row['date'])) for row in book['daily']]) for book in (kelly, equal)))
    months = []
    for start, end, delta in zip(boundaries[:-1], boundaries[1:], deltas, strict=True):
        x, y = left[end] / left[start], right[end] / right[start]
        if abs(log(x / y) - delta) > 2e-12:
            raise ValueError('Месячная пара не сверилась с дневными NAV')
        months.append({'start': start, 'end': end, 'kelly': log(x), 'equal': log(y), 'kelly_minus_equal': float(delta)})
    return {
        'months': months, 'log_growth_kelly_minus_equal': float(deltas.sum()),
        'kelly_equity': holdings(kelly), 'equal_equity': holdings(equal),
    }


def calculate():
    annual = pair.guard.annual
    inputs = [file_info(path) for path in PINS]
    for record, expected in zip(inputs, PINS.values(), strict=True):
        if record['sha256'] != expected:
            raise ValueError(f'Изменился замороженный вход {record["path"]}')
    reference = load_json(pair.HERE / 'result.json')
    expected_runtime = reference['setup']['runtime']
    runtime = {'python': python_version(), **{name: version(name) for name in expected_runtime if name != 'python'}}
    if runtime != expected_runtime:
        raise ValueError('Изменилась замороженная среда денежного счета')
    for record in reference['inputs'] + reference['external_dividends']:
        if file_info(annual.ROOT / record['path']) != record:
            raise ValueError(f'Изменился вход предыдущего счета {record["path"]}')
    baseline = load_json(pair.guard.HERE / 'result.json')
    for record in baseline['inputs']:
        if file_info(annual.ROOT / record['path']) != record:
            raise ValueError(f'Изменился вход прежнего моментного ограничения {record["path"]}')
    args, rights, weights = pair.previous.initialize_market(baseline)
    cap, limit = dict(pair.CAPS)[CAP_NAME], pair.guard.equal_step_limit()
    if Fraction(limit) != Fraction(reference['setup']['g']) or cap != Fraction(1, 20):
        raise ValueError('Изменился порог риска или лимит покупок')
    with threadpool_limits(limits=1):
        kelly, left = pair.execute_forecast(args, rights, weights, baseline, FORECAST, cap, limit)
        if annual.encoded(kelly) != annual.encoded(reference['experiments'][CAP_NAME]['forecasts'][FORECAST]):
            raise ValueError('Книги Келли разошлись с принятой квитанцией')
        equal, right, checks = replay_equal(args, rights, weights, baseline, cap, limit)
    paths = {path: contrast(left[path], right[path]) for path in left}
    if sum(len(item['months']) for item in paths.values()) != 48:
        raise ValueError('Нужно 48 месячных пар на четырех полных календарях')
    effect = sum(float(weight) * paths[path]['log_growth_kelly_minus_equal'] for path, weight in weights.items())
    no_extra_breach = all(
        kelly_book['counts'][label] <= equal_book['counts'][label]
        for kelly_book, equal_book in zip(
            [*kelly['market_paths'].values(), kelly['calendar_2021']],
            [*equal['market_paths'].values(), equal['calendar_2021']], strict=True)
        for label in ('holding_limit_breach', 'selected_moment_breach', 'selected_monthly_probability_breach'))
    es = [Fraction(arm['market_tails']['var_es']['99/100']['es_usd']) for arm in (kelly, equal)]
    kelly_dominates = effect > 0 and paths['2021']['log_growth_kelly_minus_equal'] > 0 and no_extra_breach and es[0] <= es[1]
    return {
        'inputs': inputs + [file_info(Path(__file__))], 'setup': reference['setup'],
        'kelly': kelly, 'equal': equal, 'equal_within_state_target_checks': checks, 'pairs': paths,
        'weighted_M04_log_growth_kelly_minus_equal': effect,
        'kelly_positive_M04': effect > 0,
        'kelly_positive_2021': paths['2021']['log_growth_kelly_minus_equal'] > 0,
        'kelly_no_additional_risk_breach': no_extra_breach,
        'kelly_no_increase_in_es99': es[0] <= es[1],
        'kelly_passes_frozen_criterion': kelly_dominates,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--check', action='store_true')
    args = parser.parse_args()
    received = json.dumps(calculate(), indent=2, ensure_ascii=False, sort_keys=True, default=str) + '\n'
    target = HERE / 'result.json'
    if args.write:
        target.write_text(received, encoding='utf-8')
    elif target.read_text(encoding='utf-8') != received:
        parser.exit(1, 'Парные книги весов разошлись с квитанцией\n')
    print('Сравнение весов прошло проверку четырех полных книг и их причинных префиксов')


if __name__ == '__main__':
    main()
