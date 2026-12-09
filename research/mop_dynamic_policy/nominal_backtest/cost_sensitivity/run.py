"""Чувствительность трех номинальных книг 2020 года к ставке издержек."""

import argparse
from collections import Counter
from decimal import Decimal, localcontext
from hashlib import sha256
import json
from pathlib import Path
import sys

from threadpoolctl import threadpool_limits

from research.mop_dynamic_policy.nominal_backtest import run as nominal
from tools.stage_close.s03 import ROOT, file_info, load_json


HERE = Path(__file__).resolve().parent
RATES = (3, 13, 33)
START_CAPITAL = Decimal(100_000)
RISK = 'boosted_risk_10bp'
BASELINE = ('historical_standard', 'boosted_standard', RISK)
CONTRASTS = {
    'forecast': ('boosted_standard', 'historical_standard'),
    'risk_policy': (RISK, 'boosted_standard'),
    'combined': (RISK, 'historical_standard'),
}
TRACE_FIELDS = ('signals', 'submitted', 'fills', 'daily')
TAKES = {
    nominal.HERE / 'result.json': '99873c97ceb3b88ba49b83c26ba9443a7ad805855af1d8bc84bc813a41ec0e9d',
    nominal.HERE / 'slippage_sensitivity/result.json': '3be95916ea29b9d03cdd0ca01e98904caa4c141be57b1c8d3a27449986fa933c',
}


def encoded(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, default=str)


def trace_receipt(book):
    return {key: sha256(encoded(book[key]).encode()).hexdigest() for key in TRACE_FIELDS}


def references():
    takes = []
    for path, digest in TAKES.items():
        if file_info(path)['sha256'] != digest:
            raise ValueError(f'Изменилась принятая книга, {path.name}, {path.parent.name}')
        takes.append(load_json(path))
    standard, risk = takes
    if risk['slippage_bps'] != 10 or risk['reference_take'] != file_info(nominal.HERE / 'result.json'):
        raise ValueError('Ценовой вариант относится к другой базовой книге')
    for item in standard['inputs']:
        if item != file_info(ROOT / item['path']):
            raise ValueError(f'Отличается вход принятого расчета, {item["path"]}')
    return {name: standard['branches'][name] for name in BASELINE[:2]} | {RISK: risk['branch']}


def validate(book, inputs, rate):
    fee_rate = Decimal(rate) / 10_000
    accounting, summary = book['accounting'], book['summary']
    if list(book['signals']) != list(map(str, inputs[2])) or [row['date'] for row in book['daily']] != list(inputs[3]):
        raise ValueError('Нарушена общая лента сигналов или отметок')
    if (accounting['independent_daily_nav_marks'] != len(inputs[3])
            or accounting['independent_signal_batches'] != len(inputs[2])
            or accounting['independent_fills'] != len(book['fills'])
            or Decimal(accounting['maximum_nav_error_usd']) != 0):
        raise ValueError('Расхождение независимого денежного счета')
    if book['daily'][0]['nav_usd'] != START_CAPITAL:
        raise ValueError('Изменился начальный капитал')
    with localcontext() as money:
        money.prec = 40
        fees = Decimal(0)
        turnover = Decimal(0)
        for day, key, quantity, price, fee in book['fills']:
            notional = abs(quantity) * price
            if fee != notional * fee_rate:
                raise ValueError(f'Неверная комиссия, {day}, {key}')
            fees += fee
            turnover += notional
        if fees != summary['commissions_usd'] or fees != Decimal(accounting['fees_usd']):
            raise ValueError('Суммарная комиссия расходится с фактическими сделками')
        if turnover != Decimal(accounting['traded_notional_usd']):
            raise ValueError('Оборот расходится с фактическими сделками')
        for row in book['daily']:
            values = [row[key] for key in ('settled_cash_usd', 'unsettled_sales_usd',
                                          'dividend_receivables_usd', 'marked_positions_usd')]
            if sum(values) != row['nav_usd'] or values[0] < 0:
                raise ValueError(f'Нарушен баланс ежедневной отметки, {row["date"]}')


def book_for(name, study, inputs, settings):
    source = 'boosted_risk' if name == RISK else name
    options = {'objective_slippage_bps': 10} if name == RISK else {}
    return nominal.run_branch(source, nominal.BRANCHES[source], study, inputs, settings, **options)


def compact(book, prefix):
    summary, accounting = book['summary'], book['accounting']
    audits = [row['package_audit'] for row in book['signals'].values() if 'package_audit' in row]
    return {
        'summary': summary,
        'net_gain_usd': summary['terminal_nav_usd'] - START_CAPITAL,
        'net_return': accounting['net_return'],
        'absolute_traded_notional_usd': accounting['traded_notional_usd'],
        'package_choices': dict(Counter(row['selected'] for row in audits)),
        'signals_with_monthly_risk_breach': sum(row['risk_breach'] for row in audits),
        'independent_accounting': accounting,
        'ledger_sha256': trace_receipt(book),
        'causal_prefix_sha256': trace_receipt(prefix),
    }


def contrast(books, baseline):
    rows = {}
    for name, (left, right) in CONTRASTS.items():
        gained = books[left]['net_gain_usd'] - books[right]['net_gain_usd']
        log = Decimal(str(books[left]['summary']['log_growth'])) - Decimal(str(books[right]['summary']['log_growth']))
        row = {'difference_in_terminal_nav_usd': gained, 'difference_in_net_log_growth': log}
        comparison = baseline[name] if baseline is not None else row
        rows[name] = row | {
            'change_in_nav_difference_from_3bps_usd': gained - comparison['difference_in_terminal_nav_usd'],
            'change_in_log_difference_from_3bps': log - comparison['difference_in_net_log_growth'],
        }
    return rows


def run():
    fixed = references()
    study = nominal.study_scenarios()
    inputs, settings, windows, settings_file, rule_file = nominal.common_inputs()
    if (len(inputs[3]) != 254 or len(inputs[2]) != 12 or int(settings['commission_bps_per_side']) != RATES[0]
            or list(study) != list(inputs[2]) or any(set(data[0]) - set(windows[day][0]) for day, data in study.items())):
        raise ValueError('Изменился принятый календарь, ставка или поддержка прогнозов')
    rates, paired = {}, {}
    with threadpool_limits(limits=1):
        for rate in RATES:
            books = rates[str(rate)] = {}
            fee_settings = {**settings, 'commission_bps_per_side': str(rate)}
            prefix_inputs, prefix_settings = nominal.gate.through(inputs, fee_settings, nominal.PREFIX)
            for name in BASELINE:
                full = book_for(name, study, inputs, fee_settings)
                short = book_for(name, study, prefix_inputs, prefix_settings)
                nominal.verify_prefix(full, short)
                validate(full, inputs, rate)
                validate(short, prefix_inputs, rate)
                if rate == RATES[0] and encoded(full | {'prefix_summary': short['summary']}) != encoded(fixed[name]):
                    raise ValueError(f'Базовая книга {name} не совпала с принятым расчетом')
                books[name] = compact(full, short)
                print(f'{rate}/{name}: {full["summary"]["terminal_nav_usd"]}', file=sys.stderr, flush=True)
            paired[str(rate)] = contrast(books, paired.get(str(RATES[0])))
    return {
        'code': file_info(Path(__file__)), 'protocol': file_info(HERE / 'PROTOCOL.md'),
        'inputs': [file_info(path) for path in (Path(nominal.__file__), nominal.FORECAST, nominal.RANKS,
                                                settings_file, rule_file, *TAKES)],
        'runtime': {'python': nominal.python_version(), **{key: nominal.version(key) for key in ('numpy', 'pandas', 'pyarrow', 'scipy', 'threadpoolctl')}},
        'calendar': {'origin': min(inputs[3]), 'terminal': max(inputs[3]), 'sessions': len(inputs[3]), 'signals': len(inputs[2]),
                     'causal_prefix_through': nominal.PREFIX},
        'accepted_reference_books_reproduced': list(BASELINE),
        'books_by_commission_bps_per_side': rates,
        'paired_effects_by_commission_bps_per_side': paired,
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
            parser.exit(1, 'Независимый повтор расходится с result.json\n')
        print('Все девять книг, базовые контроли и парные эффекты совпали')
    else:
        args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
