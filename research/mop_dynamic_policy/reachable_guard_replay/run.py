"""Replay buying limits against the accepted conditional negative-moment policy."""

import argparse
from fractions import Fraction
from importlib.metadata import version
from itertools import product
import json
from pathlib import Path
from platform import python_version
from unittest.mock import patch

from threadpoolctl import threadpool_limits

from research.mop_dynamic_policy.moment_guard_replay import run as guard
from tools.stage_close.s03 import file_info, load_json


HERE = Path(__file__).resolve().parent
BASELINE = guard.HERE / 'result.json'
BASELINE_SHA = 'b5c1fd4351080cd703c69f4b0507a881003734d57658a36c2397c0b395a230b8'
OBSTRUCTION = HERE.parent / 'zero_fill_obstruction' / 'result.json'
OBSTRUCTION_SHA = 'a136ccbcdf584f702bb97eb3bc202ec981d5593a6da4ae5cd22d7822a27413b1'
PROTOCOL_SHA = '13c51bd7e719fa16cffabe20a18dde3c801ed99af0852318f1f167592e6058c4'
CAPS = (('control', None), ('equity_5pct', Fraction('0.05')), ('equity_2_5pct', Fraction('0.025')))
VARIANT = guard.VARIANT


def contribution(quantity, mark, limit, fee, cap):
    nav_change = quantity * (mark - limit) - abs(quantity) * limit * fee
    return quantity * mark - cap * nav_change


def cap_purchases(orders, marks, equity, nav, fee, cap):
    """Preserve sells and scale only integer buy quantities under the mark budget."""
    if not 0 < cap < 1 or not 0 <= fee <= 1 or not 0 <= equity <= nav or nav <= 0:
        raise ValueError('Неверные доля, NAV, стоимость акций или комиссия')
    orders = tuple((key, Fraction(quantity), limit) for key, quantity, limit in orders)
    if any(quantity.denominator != 1 or not quantity or min(marks[key], limit) <= 0
           for key, quantity, limit in orders):
        raise ValueError('Заявки должны содержать ненулевые целые количества и положительные цены')
    used = sum(contribution(quantity, marks[key], Fraction(limit), fee, cap)
               for key, quantity, limit in orders if quantity > 0)
    budget = max(0, cap * nav - equity)
    scale = min(1, budget / used) if used else 1
    trimmed = []
    for key, quantity, limit in orders:
        lots = int(quantity * scale) if quantity > 0 else int(quantity)
        if lots:
            trimmed.append((key, lots, limit))
    kept = sum(contribution(quantity, marks[key], Fraction(limit), fee, cap)
               for key, quantity, limit in trimmed if quantity > 0)
    if kept > budget or tuple(row for row in trimmed if row[1] < 0) != tuple(row for row in orders if row[1] < 0):
        raise ValueError('Сокращение нарушило бюджет покупок или затронуло продажи')
    evidence = {
        'pretrade_equity_share': equity / nav,
        'pretrade_over_cap': equity > cap * nav,
        'pretrade_budget_usd': budget,
        'original_purchase_usage_usd': used,
        'retained_purchase_usage_usd': kept,
        'purchase_quantities_reduced': kept < used,
    }
    return tuple(trimmed), evidence


def prove_fill_endpoints():
    cap, fee = Fraction('0.05'), Fraction('0.01')
    marks = {'a': Fraction(4), 'b': Fraction(10)}
    orders = (('a', 3, Fraction(5)), ('b', -2, Fraction(9)))
    trimmed, _ = cap_purchases(orders, marks, Fraction(40), Fraction(1000), fee, cap)
    if trimmed != (('a', 2, Fraction(5)), ('b', -2, Fraction(9))):
        raise ValueError('Проверка округления до лота не прошла')
    scenario_values = []
    for buy_qty, sell_qty, buy_price, sell_price in product(range(3), range(3), (4, 5), (9, 10)):
        valuation = Fraction(40 + 4 * buy_qty - 10 * sell_qty)
        nav = 1000 + buy_qty * (4 - buy_price * (1 + fee)) + sell_qty * (sell_price * (1 - fee) - 10)
        scenario_values.append(valuation - cap * nav)
    expected = Fraction(40) - cap * 1000 + contribution(2, marks['a'], Fraction(5), fee, cap)
    if max(scenario_values) != expected or expected > 0:
        raise ValueError('Перебор масок и цен не совпал с худшим отмеченным состоянием')
    over, _ = cap_purchases(orders, marks, Fraction(60), Fraction(1000), fee, cap)
    unbound, _ = cap_purchases(orders, marks, Fraction(40), Fraction(1000), fee, Fraction('0.1'))
    if over != (orders[1],) or unbound != orders:
        raise ValueError('Сокращение должно сохранить продажи и оставить свободный бюджет без изменений')
    return {'tested_fills': len(scenario_values), 'maximum_equity_minus_cap_times_nav': expected,
            'base_lots': 3, 'retained_lots': 2}


def replay_with_cap(observe, cap, replay, branch, study, tape, settings, limit, guarded):
    if not guarded:
        return observe(replay, branch, study, tape, settings, limit, guarded)
    choose_package = guard.annual.nominal.choose_order_package
    diagnostics = []

    def choose(names, returns, probabilities, held, marks, nav, cash, fee, orders, **options):
        marks_by_asset = {name: Fraction(mark) for name, mark in zip(names, marks, strict=True)}
        equity = sum(Fraction(qty) * marks_by_asset[name] for name, qty in zip(names, held, strict=True))
        trimmed, evidence = cap_purchases(orders, marks_by_asset, equity, Fraction(nav), Fraction(fee), cap)
        decision = choose_package(names, returns, probabilities, held, marks, nav, cash, fee, trimmed, **options)
        for package in decision.packages:
            usage = sum(contribution(row.quantity, marks_by_asset[row.id], Fraction(row.limit), Fraction(fee), cap)
                        for row in package.orders if row.quantity > 0)
            if usage > evidence['retained_purchase_usage_usd']:
                raise ValueError('Кандидат сетки превысил разрешенный объем покупок')
        diagnostics.append(evidence)
        return decision

    with patch.object(guard.annual.nominal, 'choose_order_package', choose):
        book, stop, signals = observe(replay, branch, study, tape, settings, limit, guarded)
    count = len(signals)
    if len(diagnostics) != 2 * count or diagnostics[:count] != diagnostics[count:]:
        raise ValueError('Расходится отсечка покупок в двух независимых денежных циклах')
    for row, evidence in zip(signals.values(), diagnostics[:count], strict=True):
        row['marked_purchase_cap'] = evidence
    return book, stop, signals


def summarize(book, signals, limit):
    if (book['status'] != 'complete' or (book['sessions'], book['decisions']) != (253, guard.STEPS)
            or Fraction(book['accounting']['maximum_nav_error_usd'])):
        raise ValueError('Ожидалась полная книга с нулевой ошибкой независимого NAV')
    by_date = {}
    for day, item in signals.items():
        hold = item['candidate_scores']['hold']
        hold_month_limit = Fraction(hold['upper_monthly_loss_probability']) <= Fraction(guard.policy.ALPHA)
        by_date[day] = {
            'holding_moment': hold['K_t'],
            'holding_limit_breach': Fraction(hold['K_t']) > Fraction(limit) or not hold_month_limit,
            'selected_moment': item['K_t'],
            'selected_moment_breach': item['moment_breach'],
            'selected_monthly_probability_breach': item['monthly_probability_breach'],
            'selected_package': item['selected_package'],
        }
        if 'marked_purchase_cap' in item:
            by_date[day].update(item['marked_purchase_cap'])
    totals = {key: sum(bool(row.get(key)) for row in by_date.values())
              for key in ('holding_limit_breach', 'selected_moment_breach', 'selected_monthly_probability_breach')}
    if any('marked_purchase_cap' in item for item in signals.values()):
        totals.update({key: sum(row[key] for row in by_date.values())
                       for key in ('pretrade_over_cap', 'purchase_quantities_reduced')})
    return {'book': book, 'counts': totals, 'signals': by_date}


def initialize_market(control):
    annual = guard.annual
    plan = load_json(annual.m04.STUDY / 'protocol.json')
    calibration_path = annual.m04.MARKET / 'calibration.json'
    calibration = load_json(annual.m04.locked(calibration_path, plan['calibration_sha256']))
    weights = {str(row['id']): Fraction(row['weight']) for row in calibration['regimes']}
    if {key: str(value) for key, value in weights.items()} != control['setup']['market_weights']:
        raise ValueError('Изменились массы путей М04')
    _, _, settings, rule, _, _, tape, windows, rights, _, benchmark, _, dates, _ = annual.m04.load_study(plan)
    study = annual.nominal.study_scenarios()
    calendar = {'origin': str(dates[0]), 'terminal': str(dates[-1]), 'marks': len(dates), 'transitions': len(dates) - 1}
    if calendar != control['setup']['calendar'] or list(study) != list(tape[2]) or len(study) != guard.STEPS:
        raise ValueError('Горизонт и сигналы должны совпадать с принятым повтором')
    return (study, tape, settings, windows, benchmark, rule, calibration, (VARIANT,)), rights, weights


def calculate():
    pinned = ((BASELINE, BASELINE_SHA), (OBSTRUCTION, OBSTRUCTION_SHA), (HERE / 'PROTOCOL.md', PROTOCOL_SHA))
    inputs = []
    for path, expected in pinned:
        meta = file_info(path)
        if meta['sha256'] != expected:
            raise ValueError(f'Изменился замороженный вход {path}')
        inputs.append(meta)
    control = load_json(BASELINE)
    obstruction = load_json(OBSTRUCTION)
    annual = guard.annual
    runtime = {'python': python_version(), **{name: version(name) for name in control['setup']['runtime'] if name != 'python'}}
    if runtime != control['setup']['runtime']:
        raise ValueError('Изменилась среда контрольного прогона')
    for record in control['inputs']:
        if file_info(annual.ROOT / record['path']) != record:
            raise ValueError(f'Изменился вход контрольного прогона, {record["path"]}')
    args, rights, weights = initialize_market(control)
    limit = guard.equal_step_limit()
    if Fraction(limit) != Fraction(control['setup']['g']):
        raise ValueError('Изменился моментный порог')
    test = prove_fill_endpoints()
    arms = {}
    observe = guard.observed_book
    with threadpool_limits(limits=1):
        for label, cap in CAPS:
            def observed(*args):
                return observe(*args) if cap is None else replay_with_cap(observe, cap, *args)

            with patch.object(guard, 'observed_book', observed):
                with rights.adapt(), annual.use_economic_units(rights.locked_ids):
                    books, transform, moments = guard.annual_books(args, limit, True, list(weights))
                transfer = guard.calendar_2021(limit)
            tails = annual.tails(books, weights)[VARIANT]
            if annual.encoded(transform) != annual.encoded(control['market_transform']) or transfer['status'] != 'complete':
                raise ValueError('Расходятся рыночные преобразования М04 или не завершен 2021')
            if annual.encoded(transfer['books']['base']) != annual.encoded(control['calendar_2021']['books']['base']):
                raise ValueError('Базовая сетка календаря 2021 отличается от контрольной')
            if cap is None and (
                annual.encoded(books) != annual.encoded(control['guard']['books'])
                or annual.encoded(moments) != annual.encoded(control['guard']['moments'])
                or tails != control['guard']['tails']
                or annual.encoded(transfer) != annual.encoded(control['calendar_2021'])
            ):
                raise ValueError('Контрольный моментный повтор не совпал с принятой квитанцией')
            transfer_book = transfer['books']['guard']
            year_2021 = summarize(transfer_book['book'], transfer_book['moment_signals'], limit)
            year_2021['causal_prefix'] = transfer_book['causal_prefix']
            arms[label] = {
                'cap': cap,
                'market_paths': {path: summarize(row[VARIANT], moments[path]['signals'], limit) for path, row in books.items()},
                'market_tails': tails,
                'calendar_2021': year_2021,
            }
    base_states = {**arms['control']['market_paths'], '2021': arms['control']['calendar_2021']}
    for name, row in base_states.items():
        expected = obstruction['by_calendar'][name]['no_feasible_package']
        if row['counts']['holding_limit_breach'] != expected:
            raise ValueError(f'{name}: контрольное число нарушений удержания расходится')
    return {
        'inputs': inputs + [file_info(Path(__file__))],
        'external_dividends': control['external_dividends'],
        'setup': control['setup'],
        'synthetic_fill_check': test,
        'control_matches_saved': True,
        'arms': arms,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--write', action='store_true')
    action.add_argument('--check', action='store_true')
    args = parser.parse_args()
    content = json.dumps(calculate(), ensure_ascii=False, sort_keys=True, default=str, indent=2) + '\n'
    receipt = HERE / 'result.json'
    if args.write:
        receipt.write_text(content, encoding='utf-8')
    elif receipt.read_text(encoding='utf-8') != content:
        parser.exit(1, 'Повтор ограничения покупок расходится с квитанцией\n')
    print('Повтор контроля и двух пределов покупок прошел')


if __name__ == '__main__':
    main()
