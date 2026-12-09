"""Повтор трех книг на каждой из трех условных годовых траекторий М04."""

import argparse
from collections import Counter
from datetime import date
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path
from platform import python_version
import sys
from unittest.mock import patch

import pandas as pd
from threadpoolctl import threadpool_limits

from research.algorithm_growth.annual_joint_caps import price_model
from research.algorithm_growth.annual_joint_caps.assess import tail
from research.mop_dynamic_policy.nominal_backtest import run as nominal
from tools.s09 import m04_annual_pair_2020 as m04, m04_annual_pair_hp_carry as hp
from tools.stage_close.s03 import ROOT, file_info, load_json


HERE = Path(__file__).resolve().parent
END = date(2020, 12, 30)
BRANCHES = ('historical_standard', 'boosted_standard', 'boosted_risk')
PRICE_VARIANT = 'boosted_risk_10bp'
HP_MARKET_SHA256 = 'ebed81714b39e4cec9604e38d9bc43236e4f62e5df0bc816ecb3e2d358839714'
FIELDS = ('signals', 'submitted', 'fills', 'daily')
INITIAL = Fraction(100_000)
THRESHOLDS = (10_000, 25_000)
LEVELS = (Fraction(95, 100), Fraction(99, 100))


def encoded(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, default=str)


def trace_receipt(book):
    return {field: sha256(encoded(book[field]).encode()).hexdigest() for field in FIELDS}


def dated_fields(book, end):
    return {
        'signals': {key: value for key, value in book['signals'].items() if key <= str(end)},
        'submitted': [row for row in book['submitted'] if str(row[0]) <= str(end)],
        'fills': [row for row in book['fills'] if str(row[0]) <= str(end)],
        'daily': [row for row in book['daily'] if str(row['date']) <= str(end)],
    }


def first_differences(reference, paired):
    differences = {}
    for field in FIELDS:
        left, right = reference[field], paired[field]
        if isinstance(left, dict):
            left, right = list(left.items()), list(right.items())
        for before, after in zip(left, right):
            if encoded(before) != encoded(after):
                differences[field] = str(before['date'] if field == 'daily' else before[0])
                break
        else:
            if len(left) != len(right):
                differences[field] = {'first_count': len(left), 'second_count': len(right)}
    return differences


def trim(tape, settings, end):
    partial, setup = nominal.gate.through(tape, settings, end)
    stamps = partial[0].index.get_level_values('date')
    return (partial[0].loc[stamps <= pd.Timestamp(end)], *partial[1:]), setup


def transformed(tape, settings, windows, benchmark, rule, factor, calibration, end):
    partial, setup = trim(tape, settings, end)
    windows = {day: windows[day] for day in partial[2]}
    dates = list(partial[3])
    factor = {**factor, 'levels': factor['levels'][:len(dates)]}
    markets, _, receipt = price_model.replace_market(
        partial, windows, dates, benchmark.loc[:pd.Timestamp(end)], factor,
        rule['historical_sessions'], 5, calibration['access_return_threshold'],
    )
    result = markets['published']
    if result[1] is not partial[1] or result[3:] != partial[3:]:
        raise ValueError('При замене цены изменились события, календарь или доступ')
    applied = {key: receipt[key] for key in ('native_terminal_gross', 'modeled_terminal_gross', 'scale_terminal', 'scale_range')}
    return result, setup, applied | {'access': 'published', 'preserved_trade_keys': len(result[7])}


def use_economic_units(locked):
    choose = nominal.choose_order_package

    def value_locked(names, returns, probabilities, held, marks, nav, cash, fee, orders, **options):
        if any(key in locked for key, _, _ in orders):
            raise ValueError('В заявку попало заблокированное экономическое право')
        # В месячной оценке недоступная к продаже доля задается одной позицией по ее полной стоимости.
        values = [price * qty if key in locked and qty else price
                  for key, qty, price in zip(names, held, marks, strict=True)]
        units = [Decimal(1) if key in locked and qty else qty for key, qty in zip(names, held, strict=True)]
        return choose(names, returns, probabilities, units, values, nav, cash, fee, orders, **options)

    return patch.object(nominal, 'choose_order_package', value_locked)


def replay(branch, study, tape, settings):
    recorded = {}
    replay_targets = nominal.replay_targets

    def record(*args, **kwargs):
        trace, accounting, daily, signals = result = replay_targets(*args, **kwargs)
        status, submitted, fills, _ = trace
        recorded.update(status=status, accounting=accounting, daily=daily, submitted=submitted, fills=fills,
                        signals={str(day): state for day, state in signals.items()})
        return result

    try:
        spec = nominal.BRANCHES['boosted_risk' if branch == PRICE_VARIANT else branch]
        options = {'objective_slippage_bps': 10} if branch == PRICE_VARIANT else {}
        with patch.object(nominal, 'replay_targets', record):
            full = nominal.run_branch(branch, spec, study, tape, settings, **options)
    except RuntimeError as error:
        stop = recorded.get('status', {}).get('unknown')
        if stop is None:
            raise
        if Fraction(recorded['accounting']['maximum_nav_error_usd']):
            raise ValueError('Неполная книга расходится с независимым учетом') from error
        book = recorded
    else:
        stop = None
        book = full
    book['execution_refusals'] = recorded['status']['refusals']
    if stop:
        return book, stop
    if [row['date'] for row in book['daily']] != list(tape[3]):
        raise ValueError(f'{branch}: календарь книги отличается от входа')
    if Fraction(book['accounting']['maximum_nav_error_usd']):
        raise ValueError(f'{branch}: ненулевая ошибка независимой отметки')
    if Fraction(book['daily'][0]['nav_usd']) != INITIAL:
        raise ValueError(f'{branch}: изменилась начальная отметка')
    return book, None


def compact(book, stop):
    marks = book['daily']
    audit = [row['package_audit'] for row in book['signals'].values() if 'package_audit' in row]
    output = {
        'status': 'incomplete' if stop else 'complete',
        'missing_input': stop,
        'sessions': len(marks),
        'last_reconciled_date': str(marks[-1]['date']),
        'decisions': len(book['signals']),
        'summary': None if stop else book['summary'],
        'accounting': book['accounting'],
        'execution_refusals': book['execution_refusals'],
        'package_choices': dict(Counter(row['selected'] for row in audit)),
        'signals_with_monthly_risk_breach': sum(row['risk_breach'] for row in audit),
        'sessions_with_locked_economic_rights': sum('locked_economic_units' in row for row in marks),
        'terminal_loss_usd': None if stop else str(INITIAL - Fraction(marks[-1]['nav_usd'])),
        'ledger_sha256': trace_receipt(book),
    }
    return output


def nominal_control(study):
    plan = load_json(nominal.s09.PROTOCOL)
    settings = load_json(ROOT / plan['s04_protocol'])
    rule = load_json(ROOT / plan['s06_protocol'])
    tape, _ = nominal.gate.shared_inputs(settings, rule, nominal.END)
    tape, settings = trim(tape, settings, END)
    published = load_json(nominal.HERE / 'result.json')['branches']
    observed = {}
    for branch in BRANCHES:
        book, stop = replay(branch, study, tape, settings)
        difference = first_differences(dated_fields(published[branch], END), book)
        if stop or difference:
            raise ValueError(f'Номинальный контроль {branch}: {stop}, {difference}')
        observed[branch] = book
    return observed


def zero_control(study, tape, settings, windows, benchmark, rule, calibration, observed):
    close = benchmark.loc[pd.DatetimeIndex(tape[3])]
    factor = {'levels': (close / close.iloc[0]).tolist()}
    same, setup, receipt = transformed(tape, settings, windows, benchmark, rule, factor, calibration, END)
    if receipt['scale_range'] != [1, 1]:
        raise ValueError('Нулевая замена меняет цены')
    rows = {}
    for branch in BRANCHES:
        original, original_stop = replay(branch, study, tape, settings)
        replaced, stop = replay(branch, study, same, setup)
        if stop != original_stop or first_differences(original, replaced):
            raise ValueError(f'Нулевая замена меняет книгу {branch}')
        rows[branch] = compact(replaced, stop) | {
            'matches_direct_own_price_replay': True,
            'first_difference_from_nominal_control': first_differences(observed[branch], replaced),
        }
    return rows


def conditional_books(study, tape, settings, windows, benchmark, rule, calibration, branches):
    raw, supplement, checks = {}, {}, {}
    for factor in calibration['regimes']:
        regime = str(factor['id'])
        full, setup, receipt = transformed(tape, settings, windows, benchmark, rule, factor, calibration, END)
        short, short_setup, _ = transformed(tape, settings, windows, benchmark, rule, factor, calibration, nominal.PREFIX)
        checks[regime] = receipt
        raw[regime], supplement[regime] = {}, {}
        for branch in branches:
            book, stop = replay(branch, study, full, setup)
            prefix, prefix_stop = replay(branch, study, short, short_setup)
            if prefix_stop:
                raise ValueError(f'Прерван причинный префикс {regime}/{branch}: {prefix_stop}')
            nominal.verify_prefix(book, prefix)
            raw[regime][branch] = compact(book, stop) | {
                'causal_prefix': {'through': str(nominal.PREFIX), 'ledger_sha256': trace_receipt(prefix)},
            }
            supplement[regime][branch] = raw[regime][branch]
            print(f'{regime}/{branch}: {stop or book["summary"]["terminal_nav_usd"]}', file=sys.stderr, flush=True)
    return raw, supplement, checks


def add_hp_carry(study, tape, settings, windows, benchmark, rule, calibration, raw, supplement):
    plan_path, quotes_path = hp.STUDY / 'protocol.json', hp.STUDY / 'market_input.json'
    plan = load_json(plan_path)
    affected = {}
    for regime, branches in raw.items():
        affected[regime] = [branch for branch, row in branches.items() if row['missing_input']
                            and row['missing_input']['key'] == plan['security_id']
                            and row['missing_input']['day'] == plan['first_added_date']
                            and row['missing_input'].get('affected_positions') == [plan['security_id']]]
    if not any(affected.values()):
        return []
    quote = m04.locked(quotes_path, HP_MARKET_SHA256)
    variants = hp.add_inputs(plan, tape, load_json(quote), list(tape[3]))
    cutoff = max(day for day in tape[3] if str(day) < plan['first_added_date'])
    for factor in calibration['regimes']:
        regime = str(factor['id'])
        if not affected[regime]:
            continue
        baseline, base_setup, _ = transformed(tape, settings, windows, benchmark, rule, factor, calibration, cutoff)
        amended, amended_setup, _ = transformed(variants['price_and_dividend'], settings, windows, benchmark, rule,
                                                factor, calibration, END)
        for branch in affected[regime]:
            prefix, stop = replay(branch, study, baseline, base_setup)
            if stop:
                raise ValueError(f'Прерван префикс HP {regime}/{branch}: {stop}')
            book, stop = replay(branch, study, amended, amended_setup)
            nominal.verify_prefix(book, prefix)
            supplement[regime][branch] = compact(book, stop) | {
                'hp_prefix_through': str(cutoff), 'hp_prefix_sha256': trace_receipt(prefix),
                'causal_prefix': raw[regime][branch]['causal_prefix'],
            }
    return [plan_path, quotes_path, Path(hp.__file__)]


def tails(books, weights):
    if sum(weights.values()) != 1:
        raise ValueError('Годовые вероятности не дают в сумме 1')
    rows = {}
    for branch in next(iter(books.values())):
        known = [(Fraction(regime[branch]['terminal_loss_usd']), weights[key])
                 for key, regime in books.items() if regime[branch]['status'] == 'complete']
        unknown = 1 - sum(weight for _, weight in known)
        output = {'unknown_mass': str(unknown), 'exceedance': {}, 'var_es': None}
        for threshold in THRESHOLDS:
            lower = sum(weight for loss, weight in known if loss > threshold)
            output['exceedance'][str(threshold)] = {'lower': str(lower), 'upper': str(lower + unknown)}
        if not unknown:
            output['var_es'] = {}
            for level in LEVELS:
                var, es = tail(known, level)
                output['var_es'][str(level)] = {'var_usd': str(var), 'es_usd': str(es)}
        rows[branch] = output
    return rows


def run():
    plan_path = m04.STUDY / 'protocol.json'
    plan = load_json(plan_path)
    model_path = m04.locked(Path(price_model.__file__), plan['price_model_sha256'])
    cal_path = m04.locked(m04.MARKET / 'calibration.json', plan['calibration_sha256'])
    calibration = load_json(cal_path)
    weights = {str(factor['id']): Fraction(factor['weight']) for factor in calibration['regimes']}
    if {key: str(value) for key, value in weights.items()} != plan['market_weights']:
        raise ValueError('Изменились веса траекторий М04')
    external, _, settings, rule, _, _, tape, windows, rights, _, benchmark, _, dates, _ = m04.load_study(plan)
    study = nominal.study_scenarios()
    if list(study) != list(tape[2]) or any(set(spec[0]) - set(tape[2][day].security_id) for day, spec in study.items()):
        raise ValueError('Сценариям номинального счета нужна общая поддержка по датам и бумагам')
    if dates[-1] != END or any(len(factor['levels']) != len(dates) for factor in calibration['regimes']):
        raise ValueError('Изменился горизонт годовой траектории')
    with threadpool_limits(limits=1):
        observed = nominal_control(study)
        with rights.adapt(), use_economic_units(rights.locked_ids):
            native = zero_control(study, tape, settings, windows, benchmark, rule, calibration, observed)
            raw, supplement, transforms = conditional_books(study, tape, settings, windows, benchmark, rule, calibration, BRANCHES)
            hp_files = add_hp_carry(study, tape, settings, windows, benchmark, rule, calibration, raw, supplement)
            price_books, price_carry, _ = conditional_books(
                study, tape, settings, windows, benchmark, rule, calibration, (PRICE_VARIANT,),
            )
            price_hp_files = add_hp_carry(
                study, tape, settings, windows, benchmark, rule, calibration, price_books, price_carry,
            )
    raw_evidence = ROOT / 'data/release_v1/dividends/raw'
    files = (plan_path, model_path, cal_path, Path(nominal.__file__), nominal.FORECAST, nominal.RANKS,
             nominal.HERE / 'result.json', Path(m04.__file__), *external.values(), *tape[-1], *hp_files,
             *price_hp_files, *(raw_evidence / f'{provider}_{ticker}.html'
                                for ticker in ('DD', 'FTV', 'PVH', 'RJF', 'ROL', 'ZBH')
                                for provider in (('digrin',) if ticker == 'PVH' else ('digrin', 'dividendhistory'))))
    return {
        'protocol': file_info(HERE / 'PROTOCOL.md'), 'code': file_info(Path(__file__)),
        'inputs': nominal.frozen_receipts(files),
        'runtime': {'python': python_version(), **{name: version(name) for name in ('numpy', 'pandas', 'pyarrow', 'scipy', 'threadpoolctl')}},
        'calendar': {'origin': str(dates[0]), 'terminal': str(dates[-1]), 'marks': len(dates), 'transitions': len(dates) - 1},
        'market_weights': {key: str(value) for key, value in weights.items()},
        'market_transform': transforms,
        'nominal_prefix': {branch: compact(book, None) for branch, book in observed.items()},
        'zero_price_replacement': native,
        'books': raw, 'tails': tails(raw, weights),
        'hp_mark_and_cash_variant': {'books': supplement, 'tails': tails(supplement, weights)} if hp_files else None,
        'price_objective_10bp': {
            'protocol': file_info(HERE / 'PRICE_OBJECTIVE_10BP.md'),
            'books': price_books, 'tails': tails(price_books, weights),
            'hp_mark_and_cash_variant': {'books': price_carry, 'tails': tails(price_carry, weights)} if price_hp_files else None,
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--check', action='store_true')
    action.add_argument('--output', type=Path)
    args = parser.parse_args()
    result = json.loads(encoded(run()))
    if args.check:
        if result != load_json(HERE / 'result.json'):
            parser.exit(1, 'Независимый годовой повтор расходится с result.json\n')
        print('Годовые книги, контроль и хвостовые метрики совпали')
    else:
        args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
