#!/usr/bin/env python3
"""Проверки внешнего интерфейса модуля на полностью синтетических данных."""

import csv
import subprocess
import sys
import tempfile
from fractions import Fraction
from pathlib import Path


RUN = Path(__file__).resolve().with_name('run.py')
ORDER_FIELDS = ('model', 'signal', 'execution', 'security_id', 'held_at_signal',
                'signed_order', 'signal_mark_usd', 'order_limit_usd')
FILL_FIELDS = ('model', 'signal', 'execution', 'security_id', 'archived_fill',
               'fill_price_usd')
KEY_FIELDS = ('model', 'signal', 'execution', 'security_id')
OUTPUT_FIELDS = KEY_FIELDS + ('commission_usd',)
FAILURES = []


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def order(**changes):
    row = dict(model='H', signal='2019-12-31', execution='2020-01-02',
               security_id='SYN000001', held_at_signal='10', signed_order='10',
               signal_mark_usd='10.01', order_limit_usd='10.51')
    row.update(changes)
    return row


def fill(**changes):
    row = dict(model='H', signal='2019-12-31', execution='2020-01-02',
               security_id='SYN000001', archived_fill='3', fill_price_usd='10.501')
    row.update(changes)
    return row


def row_key(row):
    return tuple(str(row[name]) for name in KEY_FIELDS)


def fee(quantity, price):
    return Fraction(3, 10000) * abs(Fraction(quantity)) * Fraction(price)


def write_table(path, fields, rows):
    with path.open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator='\n',
                                extrasaction='ignore')
        writer.writeheader()
        writer.writerows(rows)


def _exercise(name, orders, fills, *, expected=None, error_key=None, filename=None,
              order_fields=ORDER_FIELDS, fill_fields=FILL_FIELDS, decoy=False,
              output_exists=False, expected_order=None, raw_files=None,
              diagnostic_file=None, diagnostic_contains=()):
    with tempfile.TemporaryDirectory(prefix='r20_terra_a_synthetic_') as root:
        root = Path(root)
        inputs = root / 'inputs'
        output = root / 'result'
        inputs.mkdir()
        if filename != 'archive_orders.csv':
            write_table(inputs / 'archive_orders.csv', order_fields, orders)
        if filename != 'archive_fills.csv':
            write_table(inputs / 'archive_fills.csv', fill_fields, fills)
        for raw_name, raw_content in (raw_files or {}).items():
            (inputs / raw_name).write_bytes(raw_content)
        if decoy:
            (inputs / 'expected_cost.csv').write_text('not,an,oracle\ncorrupt\n', encoding='utf-8')
        if output_exists:
            output.mkdir()
            (output / 'sentinel').write_text('untouched', encoding='utf-8')
        process = subprocess.run([sys.executable, '-I', '-B', str(RUN), str(inputs), str(output)],
                                 capture_output=True, text=True, timeout=10)
        diagnostic = process.stdout + process.stderr
        result_file = output / 'expected_cost.csv'
        if expected is not None:
            require(process.returncode == 0, f'{name}: неожиданный код {process.returncode}: {diagnostic}')
            require(result_file.is_file(), f'{name}: нет ожидаемого CSV')
            with result_file.open(encoding='utf-8', newline='') as stream:
                reader = csv.DictReader(stream)
                require(tuple(reader.fieldnames or ()) == OUTPUT_FIELDS,
                        f'{name}: неверный заголовок {reader.fieldnames}')
                actual = {}
                actual_order = []
                for row in reader:
                    require(None not in row and all(value is not None for value in row.values()),
                            f'{name}: неполная или лишняя колонка')
                    key = row_key(row)
                    require(key not in actual, f'{name}: дубликат ключа {key}')
                    actual[key] = Fraction(row['commission_usd'])
                    actual_order.append(key)
            require(actual == expected, f'{name}: получено {actual}, ожидалось {expected}')
            if expected_order is not None:
                require(actual_order == expected_order,
                        f'{name}: порядок {actual_order}, ожидался {expected_order}')
        else:
            require(process.returncode != 0, f'{name}: ошибочный вход принят')
            require('STOP' in diagnostic or 'UNKNOWN' in diagnostic,
                    f'{name}: нет статуса STOP/UNKNOWN: {diagnostic}')
            require('Traceback (most recent call last)' not in diagnostic,
                    f'{name}: неконтролируемое исключение: {diagnostic}')
            if error_key is not None:
                for part in error_key:
                    require(str(part) in diagnostic,
                            f'{name}: в диагностике нет части ключа {part}: {diagnostic}')
            if filename:
                require(filename in diagnostic, f'{name}: в диагностике нет имени файла')
            if diagnostic_file:
                require(diagnostic_file in diagnostic,
                        f'{name}: в диагностике нет имени файла {diagnostic_file}')
            for fragment in diagnostic_contains:
                require(fragment in diagnostic,
                        f'{name}: в диагностике нет {fragment!r}: {diagnostic}')
            require(not result_file.exists(), f'{name}: оставлен принятый выход после отказа')
            if output_exists:
                require((output / 'sentinel').read_text(encoding='utf-8') == 'untouched',
                        f'{name}: изменен существующий каталог')


def exercise(name, *args, **kwargs):
    try:
        _exercise(name, *args, **kwargs)
    except Exception as error:
        FAILURES.append(name)
        print(f'{name}: FAIL: {error}', flush=True)
    else:
        print(name + ': PASS', flush=True)


def main():
    buy = order()
    bought = fill()
    sale = order(signed_order='-10', order_limit_usd='9.51')
    sold = fill(archived_fill='-3', fill_price_usd='9.519')
    key = row_key(buy)

    exercise('partial_buy_exact_fee', [buy], [bought],
             expected={key: fee('3', '10.501')})
    exercise('partial_sale_exact_fee', [sale], [sold],
             expected={key: fee('-3', '9.519')})
    exercise('explicit_zero_rejection', [buy], [fill(archived_fill='0', fill_price_usd='')],
             expected={key: Fraction(0)})
    exercise('buy_exact_limit', [buy], [fill(fill_price_usd='10.51')],
             expected={key: fee('3', '10.51')})
    exercise('sale_exact_limit', [sale], [fill(archived_fill='-3', fill_price_usd='9.51')],
             expected={key: fee('-3', '9.51')})
    rational_order = order(signed_order='7', signal_mark_usd='12/5', order_limit_usd='63/25')
    exercise('rational_mark_limit_price', [rational_order],
             [fill(archived_fill='7', fill_price_usd='251/100')],
             expected={key: fee('7', '251/100')})
    large = '9007199254740993'
    exercise('integer_and_price_above_float_precision',
             [order(signed_order=large, signal_mark_usd='1', order_limit_usd='1.05')],
             [fill(archived_fill=large, fill_price_usd='1.000000000000000001')],
             expected={key: fee(large, '1.000000000000000001')})
    exercise('input_replacement_changes_fee', [buy], [fill(fill_price_usd='10.49')],
             expected={key: fee('3', '10.49')})
    exercise('ignored_expected_cost_decoy', [buy], [bought],
             expected={key: fee('3', '10.501')}, decoy=True)

    second_order = order(model='B', security_id='SYN000002', signed_order='-7',
                         order_limit_usd='9.51')
    second_fill = fill(model='B', security_id='SYN000002', archived_fill='-6',
                       fill_price_usd='9.51')
    exercise('join_by_full_key_not_row_order', [buy, second_order], [second_fill, bought],
             expected={key: fee('3', '10.501'), row_key(second_order): fee('-6', '9.51')})
    january_order = order(signal='2020-01-31', execution='2020-02-03')
    january_fill = fill(signal='2020-01-31', execution='2020-02-03')
    exercise('same_issue_on_two_signals', [january_order, buy], [bought, january_fill],
             expected={key: fee('3', '10.501'), row_key(january_order): fee('3', '10.501')},
             expected_order=[key, row_key(january_order)])
    early_order = order(signal='2020-01-29', execution='2020-01-30',
                        security_id='SYN000002')
    early_fill = fill(signal='2020-01-29', execution='2020-01-30',
                      security_id='SYN000002')
    late_order = order(execution='2020-02-03')
    late_fill = fill(execution='2020-02-03')
    exercise('execution_order_across_signals', [late_order, early_order], [late_fill, early_fill],
             expected={row_key(early_order): fee('3', '10.501'),
                       row_key(late_order): fee('3', '10.501')},
             expected_order=[row_key(early_order), row_key(late_order)])
    other_book_order = order(model='M')
    other_book_fill = fill(model='M')
    exercise('same_issue_in_two_books', [buy, other_book_order], [other_book_fill, bought],
             expected={key: fee('3', '10.501'), row_key(other_book_order): fee('3', '10.501')})

    exercise('empty_inputs_are_unknown_or_stop', [], [])
    exercise('missing_fill_row', [buy], [], error_key=key)
    exercise('orphan_fill_row', [], [bought], error_key=key)
    exercise('duplicate_order_key', [buy, dict(buy)], [bought], error_key=key)
    exercise('duplicate_fill_key', [buy], [bought, dict(bought)], error_key=key)
    exercise('wrong_fill_sign', [buy], [fill(archived_fill='-3')], error_key=key)
    exercise('quantity_exceeds_order', [buy], [fill(archived_fill='11')], error_key=key)
    exercise('sale_exceeds_available', [order(signed_order='-10', held_at_signal='3',
                                               order_limit_usd='9.51')],
             [fill(archived_fill='-4', fill_price_usd='9.51')], error_key=key)
    exercise('buy_price_above_limit', [buy],
             [fill(fill_price_usd='10.510000000000000001')], error_key=key)
    exercise('sale_price_below_limit', [sale],
             [fill(archived_fill='-3', fill_price_usd='9.509999999999999999')], error_key=key)
    exercise('incorrect_buy_limit', [order(order_limit_usd='10.52')], [bought], error_key=key)
    exercise('incorrect_sale_limit', [order(signed_order='-10', order_limit_usd='9.50')],
             [sold], error_key=key)
    exercise('fractional_order', [order(signed_order='3/2')], [bought], error_key=key)
    exercise('fractional_fill', [buy], [fill(archived_fill='3/2')], error_key=key)
    exercise('fractional_holding', [order(held_at_signal='3/2')], [bought], error_key=key)
    exercise('negative_holding', [order(held_at_signal='-1')], [bought], error_key=key)
    exercise('zero_signal_mark', [order(signal_mark_usd='0', order_limit_usd='0')],
             [bought], error_key=key)
    exercise('nan_signal_mark', [order(signal_mark_usd='NaN')], [bought], error_key=key)
    exercise('negative_fill_price', [buy], [fill(fill_price_usd='-1')], error_key=key)
    exercise('missing_fill_price', [buy], [fill(fill_price_usd='')], error_key=key)
    exercise('nan_fill_price', [buy], [fill(fill_price_usd='NaN')], error_key=key)
    exercise('infinite_fill_price', [buy], [fill(fill_price_usd='Infinity')], error_key=key)
    bad_order = order(signal='2020-02-31')
    bad_fill = fill(signal='2020-02-31')
    exercise('invalid_date', [bad_order], [bad_fill], error_key=row_key(bad_order))
    reversed_order = order(signal='2020-01-02', execution='2019-12-31')
    reversed_fill = fill(signal='2020-01-02', execution='2019-12-31')
    exercise('execution_before_signal', [reversed_order], [reversed_fill],
             error_key=row_key(reversed_order))
    exercise('missing_fills_file', [buy], [bought], filename='archive_fills.csv')
    exercise('missing_order_column', [buy], [bought], order_fields=ORDER_FIELDS[:-1])
    raw_header = ','.join(FILL_FIELDS).encode('ascii') + b'\n'
    raw_prefix = b'H,2019-12-31,2020-01-02,SYN000001,3,'
    exercise('unclosed_quote_in_fill_price', [buy], [bought],
             raw_files={'archive_fills.csv': raw_header + raw_prefix + b'"10.501\n'},
             diagnostic_file='archive_fills.csv', diagnostic_contains=('line 2',))
    exercise('invalid_utf8_in_fills', [buy], [bought],
             raw_files={'archive_fills.csv': raw_header + raw_prefix + b'\xff\n'},
             diagnostic_file='archive_fills.csv')
    raw_order_header = ','.join(ORDER_FIELDS).encode('ascii') + b'\n'
    raw_order_prefix = b'H,2019-12-31,2020-01-02,SYN000001,10,10,10.01,'
    exercise('unclosed_quote_in_order_limit', [buy], [bought],
             raw_files={'archive_orders.csv': raw_order_header + raw_order_prefix + b'"10.51\n'},
             diagnostic_file='archive_orders.csv', diagnostic_contains=('line 2',))
    exercise('invalid_utf8_in_orders', [buy], [bought],
             raw_files={'archive_orders.csv': raw_order_header + raw_order_prefix + b'\xff\n'},
             diagnostic_file='archive_orders.csv')
    exercise('existing_output_directory', [buy], [bought], output_exists=True)
    if FAILURES:
        print(f'FAILURES: {len(FAILURES)}', flush=True)
        raise SystemExit(1)
    print('ALL SYNTHETIC TESTS: PASS', flush=True)


if __name__ == '__main__':
    main()
