#!/usr/bin/env python3
"""Искусственные пакеты R22 без реальных заявок, цен и результатов счета"""
import csv
from datetime import date, timedelta
from fractions import Fraction
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
R22 = HERE.parent.parent
RUN = HERE / 'run.py'
FIRST = '2019-12-31'
SECOND = '2020-01-31'
LAST = '2020-02-03'
MODELS = ('H', 'B', 'M')
ALPHA, ZERO = 'SYN.ALPHA', 'SYN.ZERO'
PACK_FIELDS = ('model', 'signal', 'execution', 'order_count', 'orders_sha256')
ORDER_FIELDS = ('model', 'signal', 'execution', 'security_id', 'held_at_signal',
                'signed_order', 'signal_mark_usd', 'order_limit_usd')
FILL_FIELDS = ('model', 'signal', 'execution', 'security_id', 'archived_fill', 'fill_price_usd')
MARKET_FIELDS = ('date', 'security_id', 'per_share_usd', 'scheduled_date')

spec = importlib.util.spec_from_file_location('r22_packets', R22 / 'packets.py')
packets = importlib.util.module_from_spec(spec)
spec.loader.exec_module(packets)


def require(condition, reason):
    if not condition:
        raise AssertionError(reason)


def rows(path):
    with path.open(encoding='utf-8', newline='') as stream:
        reader = csv.DictReader(stream, strict=True)
        return list(reader)


def save(path, fields, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator='\n')
        writer.writeheader()
        writer.writerows(data)


def cal(full):
    end = date.fromisoformat(LAST if full else SECOND)
    current = date.fromisoformat(FIRST)
    closed = {date(2020, 1, 1), date(2020, 1, 20)}
    result = []
    while current <= end:
        if current.weekday() < 5 and current not in closed:
            result.append({'date': current.isoformat()})
        current += timedelta(days=1)
    return result


def order(model, signal, execution, security, held, quantity):
    return dict(model=model, signal=signal, execution=execution, security_id=security,
                held_at_signal=str(held), signed_order=str(quantity), signal_mark_usd='10',
                order_limit_usd='10.50' if quantity > 0 else '9.50')


def fixture_rows(full):
    day = '2020-01-02'
    submissions = [
        order('H', FIRST, day, ALPHA, 0, 3), order('H', FIRST, day, ZERO, 0, 2),
        order('B', FIRST, day, ALPHA, 0, 2), order('B', FIRST, day, ZERO, 0, 1),
        order('M', FIRST, day, ALPHA, 0, 5), order('M', FIRST, day, ZERO, 0, 1),
    ]
    if full:
        submissions.extend([order('H', SECOND, LAST, ALPHA, 3, -2),
                            order('B', SECOND, LAST, ALPHA, 2, -1)])
    fills = []
    for submission in submissions:
        refusal = submission['model'] == 'M' and submission['security_id'] == ALPHA
        fills.append({key: submission[key] for key in ('model', 'signal', 'execution', 'security_id')})
        fills[-1].update(archived_fill='0' if refusal else submission['signed_order'],
                         fill_price_usd='' if refusal else '10')
    groups = [dict(model=m, signal=FIRST, execution=day) for m in MODELS]
    if full:
        groups.extend(dict(model=m, signal=SECOND, execution=LAST) for m in MODELS)
    market = {
        FIRST: [
            dict(date='2020-01-02', security_id=ALPHA, per_share_usd='0.25', scheduled_date='2020-01-04'),
            dict(date='2020-01-03', security_id=ALPHA, per_share_usd='0.25', scheduled_date='2020-01-04'),
            dict(date='2020-01-03', security_id=ZERO, per_share_usd='0', scheduled_date='2020-01-04'),
        ],
        SECOND: [dict(date=LAST, security_id=ALPHA, per_share_usd='0.10', scheduled_date='2020-02-05')],
    }
    return groups, submissions, fills, market


def canonical(packets_rows):
    ordered = sorted(packets_rows, key=lambda row: tuple(row[x] for x in ('model', 'signal', 'execution')))
    raw = json.dumps(ordered, ensure_ascii=True, sort_keys=True, separators=(',', ':')).encode('ascii')
    return hashlib.sha256(raw).hexdigest()


def fixture(root, full):
    groups, submissions, fills, market = fixture_rows(full)
    filename = 'synthetic_packets_full.csv' if full else 'synthetic_packets_prefix.csv'
    pin_path = HERE / filename
    pinned = rows(pin_path)
    manifest = json.loads((HERE / 'synthetic_commitments.json').read_text(encoding='utf-8'))[filename]
    require(hashlib.sha256(pin_path.read_bytes()).hexdigest() == manifest['sha256'], 'повреждена закрепленная опись')
    require(canonical(pinned) == manifest['canonical_sha256'], 'повреждена семантическая опись')
    require(pinned == packets.seal(groups, submissions), 'исходная опись не совпадает с заранее закрепленной')
    save(root / 'calendar.csv', ('date',), cal(full))
    save(root / 'packets.csv', PACK_FIELDS, pinned)
    save(root / 'orders.csv', ORDER_FIELDS, submissions)
    save(root / 'fills.csv', FILL_FIELDS, fills)
    save(root / 'market' / FIRST / 'events.csv', MARKET_FIELDS, market[FIRST])
    if full:
        save(root / 'market' / SECOND / 'events.csv', MARKET_FIELDS, market[SECOND])
    return canonical(pinned)


def fixture_empty_packets(root):
    # Опись отдельного примера закреплена до удаления любого входа
    fixture(root, True)
    groups, submissions, fills, _ = fixture_rows(True)
    submissions = [row for row in submissions if row['model'] != 'M']
    fills = [row for row in fills if row['model'] != 'M']
    name = 'synthetic_packets_empty_full.csv'
    path = HERE / name
    pinned = rows(path)
    manifest = json.loads((HERE / 'synthetic_commitments.json').read_text(encoding='utf-8'))[name]
    require(hashlib.sha256(path.read_bytes()).hexdigest() == manifest['sha256'], 'повреждена опись пустых пакетов')
    require(canonical(pinned) == manifest['canonical_sha256'], 'повреждена семантика описи пустых пакетов')
    require(pinned == packets.seal(groups, submissions), 'опись пустых пакетов не совпадает с фикстурой')
    require(all(row['order_count'] == '0' for row in pinned if row['model'] == 'M') and
            sum(row['model'] == 'M' for row in pinned) == 2, 'у M должны быть два подтвержденных пустых пакета')
    save(root / 'packets.csv', PACK_FIELDS, pinned)
    save(root / 'orders.csv', ORDER_FIELDS, submissions)
    save(root / 'fills.csv', FILL_FIELDS, fills)
    return canonical(pinned)


def edit(path, fields, fn):
    data = rows(path)
    fn(data)
    save(path, fields, data)


def result(root, expected='PASS'):
    inp, out = root / 'input', root / 'output'
    proc = subprocess.run([sys.executable, '-I', '-B', str(RUN), str(inp), str(out)],
                          capture_output=True, text=True, timeout=30)
    require(out.is_dir(), 'нет каталога результата: ' + proc.stderr[-1000:])
    summary = json.loads((out / 'summary.json').read_text(encoding='utf-8'))
    if expected == 'PASS':
        require(proc.returncode == 0 and summary['status'] == 'PASS', 'ожидался PASS: ' + proc.stderr[-1000:])
        require((out / 'events.csv').is_file() and (out / 'open_rights.csv').is_file(), 'нет полного выхода')
        return summary, rows(out / 'events.csv'), rows(out / 'open_rights.csv')
    require(proc.returncode != 0 and summary['status'] in expected, 'ожидался ' + str(expected) + ': ' + proc.stderr[-1000:])
    require(not (out / 'events.csv').exists(), 'частичный выход ошибочно опубликован как полный')
    require((out / 'partial_events.csv').is_file(), 'нет файла независимых известных событий')
    require((out / 'partial_open_rights.csv').is_file(), 'нет файла независимых открытых прав')
    require(summary.get('first_issue'), 'нет ключа и причины в диагностике')
    return summary, rows(out / 'partial_events.csv'), rows(out / 'partial_open_rights.csv')


def event_set(table):
    keys = ('model', 'date', 'security_id', 'type', 'origin')
    require(len({tuple(row[x] for x in keys) for row in table}) == len(table), 'дубль ключа события')
    result = {tuple(row[x] for x in keys) + (Fraction(row['amount_usd']),) for row in table}
    return result


def open_set(table):
    keys = ('model', 'security_id', 'origin', 'scheduled_date')
    require(len({tuple(row[x] for x in keys) for row in table}) == len(table), 'дубль ключа открытого права')
    result = {tuple(row[x] for x in keys) + (Fraction(row['amount_usd']),) for row in table}
    return result


def expected_events(full):
    # Значения рассчитаны отдельно для трех искусственных книг
    triples = [
        ('2020-01-02', ALPHA, '2020-01-04', ('0', '0', '0')),
        ('2020-01-03', ALPHA, '2020-01-04', ('3/4', '1/2', '0')),
        ('2020-01-03', ZERO, '2020-01-04', ('0', '0', '0')),
    ]
    if full:
        triples.append((LAST, ALPHA, '2020-02-05', ('3/10', '1/5', '0')))
    cutoff = LAST if full else SECOND
    expected = set()
    for ex, security, pay, values in triples:
        for model, value in zip(MODELS, values):
            value = Fraction(value)
            expected.add((model, ex, security, 'dividend_entitlement', ex, value))
            if pay <= cutoff:
                expected.add((model, pay, security, 'dividend_payment', ex, value))
    return expected


def expected_open():
    return {(model, ALPHA, LAST, '2020-02-05', Fraction(value))
            for model, value in zip(MODELS, ('3/10', '1/5', '0'))}


def with_case(full, mutation, expected, verify):
    with TemporaryDirectory(prefix='r22-terra-b-artificial-') as name:
        root = Path(name)
        inp = root / 'input'
        pin = fixture(inp, full)
        # Эталон описи хранится вне изменяемого каталога до любых подмен
        (root / 'independent_packet_pin.txt').write_text(pin + '\n', encoding='ascii')
        if mutation is not None:
            mutation(inp)
        before = (root / 'independent_packet_pin.txt').read_text(encoding='ascii').strip()
        return verify(inp, before, *result(root, expected))


def base_prefix():
    def verify(inp, pin, summary, events, opened):
        require(not (inp / 'market' / SECOND).exists(), 'префикс содержит будущий market')
        require(canonical(rows(inp / 'packets.csv')) == pin, 'подмена описи префикса')
        require(event_set(events) == expected_events(False), 'неверный искусственный префикс')
        require(not opened, 'в искусственном префиксе не должно быть открытых прав')
        require(len(events) == 18 and sum(Fraction(r['amount_usd']) == 0 for r in events) == 14, 'счет префикса')
    with_case(False, None, 'PASS', verify)


def base_full():
    def verify(inp, pin, summary, events, opened):
        require(canonical(rows(inp / 'packets.csv')) == pin, 'подмена описи')
        require(event_set(events) == expected_events(True), 'неверная независимая денежная арифметика')
        require(open_set(opened) == expected_open(), 'неверные открытые права или сроки')
        require(len(events) == 21 and sum(Fraction(r['amount_usd']) == 0 for r in events) == 15, 'счет полного окна')
        require({r['scheduled_date'] for r in opened} == {'2020-02-05'}, 'срок открытых прав')
        require({record for record in event_set(events) if record[1] <= SECOND} == expected_events(False), 'прошлое изменилось')
    with_case(True, None, 'PASS', verify)


def reorder():
    def mutate(inp):
        for name, fields in [('packets.csv', PACK_FIELDS), ('orders.csv', ORDER_FIELDS),
                             ('fills.csv', FILL_FIELDS), (f'market/{FIRST}/events.csv', MARKET_FIELDS)]:
            edit(inp / name, fields, lambda data: data.reverse())
    def verify(inp, pin, summary, events, opened):
        require(canonical(rows(inp / 'packets.csv')) == pin, 'перестановка изменила опись')
        require(event_set(events) == expected_events(True) and open_set(opened) == expected_open(), 'перестановка изменила результат')
    with_case(True, mutate, 'PASS', verify)


def rejected(mutation, statuses=('STOP', 'UNKNOWN'), extra=None):
    def verify(inp, pin, summary, events, opened):
        if extra is not None:
            extra(inp, summary, events, opened)
    with_case(True, mutation, statuses, verify)


def independent_books(events, opened, models):
    actual_events = {row for row in event_set(events) if row[0] in models}
    expected = {row for row in expected_events(True) if row[0] in models}
    require(actual_events == expected, 'утрачены независимые события книг ' + ''.join(models))
    actual_open = {row for row in open_set(opened) if row[0] in models}
    expected_rights = {row for row in expected_open() if row[0] in models}
    require(actual_open == expected_rights, 'утрачены независимые права книг ' + ''.join(models))


def duplicate_fill():
    rejected(lambda inp: edit(inp / 'fills.csv', FILL_FIELDS, lambda data: data.append(dict(data[0]))), ('STOP',),
             lambda inp, summary, events, opened: independent_books(events, opened, ('B', 'M')))


def duplicate_late_fill_preserves_prior_rights():
    def mutate(inp):
        def duplicate(data):
            data.append(dict(next(r for r in data if r['model'] == 'H' and r['signal'] == SECOND and r['security_id'] == ALPHA)))
        edit(inp / 'fills.csv', FILL_FIELDS, duplicate)
    def verify(inp, summary, events, opened):
        require(event_set(events) == expected_events(True), 'поздний дубль изменил предыдущие права')
        require(open_set(opened) == expected_open(), 'поздний дубль изменил предыдущие открытые права')
    rejected(mutate, ('STOP',), verify)


def duplicate_packet():
    # Описи отсортированы по книге, первая строка относится к B
    rejected(lambda inp: edit(inp / 'packets.csv', PACK_FIELDS, lambda data: data.append(dict(data[0]))), ('STOP',),
             lambda inp, summary, events, opened: independent_books(events, opened, ('H', 'M')))


def lost_empty_packet():
    def mutate(inp):
        edit(inp / 'packets.csv', PACK_FIELDS,
             lambda data: data.__setitem__(slice(None), [r for r in data if not (r['model'] == 'M' and r['signal'] == SECOND)]))
    rejected(mutate, ('UNKNOWN',),
             lambda inp, summary, events, opened: independent_books(events, opened, ('H', 'B')))


def lost_packet_with_dependencies():
    def mutate(inp):
        for name, fields in [('packets.csv', PACK_FIELDS), ('orders.csv', ORDER_FIELDS), ('fills.csv', FILL_FIELDS)]:
            edit(inp / name, fields,
                 lambda data: data.__setitem__(slice(None), [r for r in data if not (r['model'] == 'B' and r['signal'] == FIRST)]))
    rejected(mutate, ('UNKNOWN',),
             lambda inp, summary, events, opened: independent_books(events, opened, ('H', 'M')))


def synchronous_order_fill_loss():
    def mutate(inp):
        for name, fields in [('orders.csv', ORDER_FIELDS), ('fills.csv', FILL_FIELDS)]:
            edit(inp / name, fields, lambda data: data.__setitem__(slice(None), [r for r in data if not (
                r['model'] == 'H' and r['signal'] == FIRST and r['security_id'] == ALPHA)]))
    rejected(mutate, ('STOP',),
             lambda inp, summary, events, opened: independent_books(events, opened, ('B', 'M')))


def missing_one_fill():
    def mutate(inp):
        edit(inp / 'fills.csv', FILL_FIELDS, lambda data: data.__setitem__(slice(None), [r for r in data if not (
            r['model'] == 'H' and r['signal'] == FIRST and r['security_id'] == ALPHA)]))
    def verify(inp, summary, events, opened):
        independent_books(events, opened, ('B', 'M'))
        known_zero = {row for row in expected_events(True) if row[0] == 'H' and row[2] == ZERO}
        actual_zero = {row for row in event_set(events) if row[0] == 'H' and row[2] == ZERO}
        require(actual_zero == known_zero, 'потерян исход ALPHA, но независимое право H по ZERO должно сохраниться')
    rejected(mutate, ('UNKNOWN',), verify)


def missing_ledger_preserves_first_session():
    def mutate(inp):
        (inp / 'fills.csv').unlink()
    def verify(inp, summary, events, opened):
        expected = {row for row in expected_events(True) if row[4] == '2020-01-02'}
        require(event_set(events) == expected, 'не сохранены права до первого возможного исполнения')
        require(not opened, 'нельзя утверждать позднее открытое право без ленты')
    rejected(mutate, ('UNKNOWN',), verify)


def missing_table_with_empty_packets(filename):
    with TemporaryDirectory(prefix='r22-terra-b-empty-packets-') as name:
        root = Path(name)
        inp = root / 'input'
        pin = fixture_empty_packets(inp)
        (root / 'independent_packet_pin.txt').write_text(pin + '\n', encoding='ascii')
        (inp / filename).unlink()
        require(canonical(rows(inp / 'packets.csv')) == pin, 'потеряна независимая опись')
        summary, events, opened = result(root, ('UNKNOWN',))
        expected = {row for row in expected_events(True)
                    if row[0] == 'M' or (row[0] in ('H', 'B') and row[4] == '2020-01-02')}
        expected_rights = {row for row in expected_open() if row[0] == 'M'}
        require(len(expected) == 11 and len(expected_rights) == 1, 'неверный независимый счет фикстуры')
        require(event_set(events) == expected, 'при отсутствии ' + filename + ' не сохранены известные права')
        require(open_set(opened) == expected_rights, 'при отсутствии ' + filename + ' не сохранено нулевое право M')
        require(filename in json.dumps(summary, ensure_ascii=False), 'в диагностике нет имени отсутствующего файла')


def missing_fills_with_empty_packets():
    missing_table_with_empty_packets('fills.csv')


def missing_orders_with_empty_packets():
    missing_table_with_empty_packets('orders.csv')


def value_substitution():
    def mutate(inp):
        def change(data):
            next(r for r in data if r['model'] == 'H' and r['signal'] == FIRST and r['security_id'] == ALPHA)['archived_fill'] = '2'
        edit(inp / 'fills.csv', FILL_FIELDS, change)
    rejected(mutate, ('STOP',),
             lambda inp, summary, events, opened: independent_books(events, opened, ('B', 'M')))


def price_outside_limit():
    def mutate(inp):
        def change(data):
            next(r for r in data if r['model'] == 'H' and r['signal'] == FIRST and r['security_id'] == ALPHA)['fill_price_usd'] = '10.51'
        edit(inp / 'fills.csv', FILL_FIELDS, change)
    rejected(mutate, ('STOP',),
             lambda inp, summary, events, opened: independent_books(events, opened, ('B', 'M')))


def refusal_with_price():
    def mutate(inp):
        def change(data):
            next(r for r in data if r['model'] == 'M' and r['security_id'] == ALPHA)['fill_price_usd'] = '10'
        edit(inp / 'fills.csv', FILL_FIELDS, change)
    rejected(mutate, ('STOP',),
             lambda inp, summary, events, opened: independent_books(events, opened, ('H', 'B')))


def unknown_rate():
    def mutate(inp):
        def change(data):
            next(r for r in data if r['security_id'] == ZERO)['per_share_usd'] = ''
        edit(inp / 'market' / FIRST / 'events.csv', MARKET_FIELDS, change)
    def verify(inp, summary, events, opened):
        require(not any(r['security_id'] == ZERO and r['origin'] == '2020-01-03' for r in events), 'неизвестную ставку заменили нулем')
        expected = {row for row in expected_events(True) if row[2] == ALPHA}
        require({row for row in event_set(events) if row[2] == ALPHA} == expected, 'независимые права ALPHA потеряны')
        require(open_set(opened) == expected_open(), 'независимые открытые права ALPHA потеряны')
    rejected(mutate, ('UNKNOWN',), verify)


def missing_payment_basis():
    def mutate(inp):
        def change(data):
            next(r for r in data if r['security_id'] == ZERO)['scheduled_date'] = ''
        edit(inp / 'market' / FIRST / 'events.csv', MARKET_FIELDS, change)
    def verify(inp, summary, events, opened):
        require(not any(r['security_id'] == ZERO and r['type'] == 'dividend_payment' for r in events), 'выплата без установленной даты')
        require(any(r['security_id'] == ALPHA and r['type'] == 'dividend_payment' for r in events), 'независимая выплата потеряна')
    rejected(mutate, ('UNKNOWN',), verify)


def missing_second_market():
    def mutate(inp):
        (inp / 'market' / SECOND / 'events.csv').unlink()
    def verify(inp, summary, events, opened):
        past = {r for r in event_set(events) if r[1] <= SECOND}
        require(past == expected_events(False), 'утрачен известный префикс при потере второго market')
    rejected(mutate, ('UNKNOWN',), verify)


def duplicate_market_event():
    rejected(lambda inp: edit(inp / 'market' / FIRST / 'events.csv', MARKET_FIELDS,
                              lambda data: data.append(dict(data[0]))), ('STOP',))


def non_session_ex():
    def mutate(inp):
        def change(data):
            next(r for r in data if r['security_id'] == ZERO)['date'] = '2020-01-04'
        edit(inp / 'market' / FIRST / 'events.csv', MARKET_FIELDS, change)
    rejected(mutate, ('STOP',))


def changed_registry_and_packet():
    def verify(inp, pin, summary, events, opened):
        # Только независимая опись выявляет взаимосогласованную подмену
        groups, submissions, fills, _ = fixture_rows(True)
        changed = [r for r in submissions if not (r['model'] == 'H' and r['signal'] == FIRST and r['security_id'] == ZERO)]
        changed_seal = packets.seal(groups, changed)
        changed_fills = [r for r in fills if not (r['model'] == 'H' and r['signal'] == FIRST and r['security_id'] == ZERO)]
        save(inp / 'packets.csv', PACK_FIELDS, changed_seal)
        save(inp / 'orders.csv', ORDER_FIELDS, changed)
        save(inp / 'fills.csv', FILL_FIELDS, changed_fills)
        packets.verify(rows(inp / 'packets.csv'), rows(inp / 'orders.csv'), fills=rows(inp / 'fills.csv'))
        require(canonical(rows(inp / 'packets.csv')) != pin, 'внешняя фиксация не обнаружила замену описи')
    with_case(True, None, 'PASS', verify)


def plausible_alternative_fill():
    def mutate(inp):
        def change(data):
            row = next(r for r in data if r['model'] == 'M' and r['signal'] == FIRST and r['security_id'] == ALPHA)
            row['archived_fill'], row['fill_price_usd'] = '5', '10'
        edit(inp / 'fills.csv', FILL_FIELDS, change)
    def verify(inp, pin, summary, events, opened):
        require(canonical(rows(inp / 'packets.csv')) == pin, 'опись искусственного примера изменилась')
        actual = event_set(events)
        require(('M', '2020-01-03', ALPHA, 'dividend_entitlement', '2020-01-03', Fraction(5, 4)) in actual,
                'допустимое альтернативное исполнение не отражено в праве')
        require(('M', ALPHA, LAST, '2020-02-05', Fraction(1, 2)) in open_set(opened), 'альтернативное открытое право')
    with_case(True, mutate, 'PASS', verify)


def main():
    cases = [base_prefix, base_full, reorder, duplicate_fill, duplicate_late_fill_preserves_prior_rights, duplicate_packet, lost_empty_packet,
             lost_packet_with_dependencies, synchronous_order_fill_loss, missing_one_fill, missing_ledger_preserves_first_session,
             missing_fills_with_empty_packets, missing_orders_with_empty_packets, value_substitution, price_outside_limit,
             refusal_with_price, unknown_rate, missing_payment_basis, missing_second_market, duplicate_market_event,
             non_session_ex, changed_registry_and_packet, plausible_alternative_fill]
    checks = {}
    for case in cases:
        try:
            case()
            checks[case.__name__] = {'status': 'PASS'}
        except Exception as error:
            checks[case.__name__] = {'status': 'FAIL', 'reason': type(error).__name__ + ': ' + str(error)}
    failures = sum(row['status'] != 'PASS' for row in checks.values())
    print(json.dumps({'status': 'PASS' if not failures else 'FAIL', 'checks': checks,
                      'synthetic_only': True,
                      'limit': 'PACKET_KEYS_DO_NOT_AUTHENTICATE_PLAUSIBLE_FILL_VALUES'},
                     ensure_ascii=False, sort_keys=True))
    if failures:
        sys.exit(1)


if __name__ == '__main__':
    main()
