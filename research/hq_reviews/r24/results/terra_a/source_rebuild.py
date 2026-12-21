#!/usr/bin/env python3
"""Независимое восстановление R24 из закрепленных архивных CSV, без prepare.py."""
import csv
import hashlib
from collections import Counter, defaultdict
from fractions import Fraction as F
from pathlib import Path


DATES = {'2019-12-31': '2020-01-02', '2020-01-31': '2020-02-03'}
MODELS = ('H', 'B', 'M')
RATE = F(3, 10000)
INPUT_HASHES = {
    'orders.csv': 'a03c81e7188d793efb3776de9d7b642c8e33b90eb20cb8790128e3942f0fe300',
    'accounts.csv': '75a4b23f6b5855239a040901f30b4b9375857101399547d6e89f3f48b5da96ec',
    'positions.csv': '19f5b97e278e61c8ba7f5e4df02ea2f39852331da81f131c0da0aefc611b3740',
}
SOURCE_HASHES = {
    'r20/prefix/archive_orders.csv': 'adbc807c624d0ec8b1f82e09156c3c197a8bb997bcd2adcb5afc1e7f8d06c287',
    'r22/results/terra_a/first_answer/full/fills.csv': 'b3585babdacf788d3a7da9d0e3e908ad49e52b6c0df63e94d107c9c713c8ca48',
    'r22/results/terra_a/first_answer/full/expected_cost.csv': 'c156b123eb5c5263a6d9ca814d8fabdf39022052cc789f6630641e0dd0de03f3',
    'r22/results/sol_2/output/full/holdings.csv': '7da5331bfb49d11da0161228c7daf40e5f45b80a3c069bef5699244e0da849f6',
    'r22/results/sol_2/output/full/state.csv': 'aab3ec2a0e23a3673dde0c90af2cafff838d7ef7d74905f169e5e4f80372f61f',
    'r23/cash.csv': '469ebebff8a4cde483819c828c9afe5de4aec57a3cf3ef69d405f7a6a19f6df3',
    'r22/results/sol_2/output/full/expected_daily.csv': '41a4588e91acaf65735a1b6eac77194119e06106b32baf7491b8af889d66c694',
    'r21/market/2019-12-31/closes.csv': '1f5ac788282222eb242bf5db186d0681603c472b4ff810a023096ae3a5c070ed',
    'r21/market/2020-01-31/closes.csv': '794dbb43c0172ff21061ab397cb2290b68eafdd01ad4b806c7dfed729c73f9fd',
}
MANIFEST_HASHES = {
    'sources.csv': '85b2fde10a9f0c12be819ed20062076fcfe980873d72b3fd97712a8ae128d7ce',
    'kit.csv': '0306f01a57011bef0c5111a5a321121431305c6810d5bae391127f30a6188d2a',
}
HEADERS = {
    'orders.csv': 'model,signal,execution,security_id,held,close_usd,side,qty,limit_usd,archive_fee_usd',
    'accounts.csv': 'model,signal,execution,orders,signal_nav_usd,signal_cash_usd,reserved_usd,payment_after_trades_usd,closing_rights_usd,archive_cash_usd,archive_pending_usd,archive_equity_usd,archive_fee_usd,archive_nav_usd',
    'positions.csv': 'model,signal,execution,security_id,held,close_usd,signal_mark_usd',
    'r20/prefix/archive_orders.csv': 'model,signal,execution,security_id,held_at_signal,signed_order,signal_mark_usd,order_limit_usd',
    'r22/results/terra_a/first_answer/full/fills.csv': 'model,signal,execution,security_id,archived_fill,fill_price_usd',
    'r22/results/terra_a/first_answer/full/expected_cost.csv': 'model,signal,execution,security_id,commission_usd',
    'r22/results/sol_2/output/full/holdings.csv': 'model,signal,security_id,held_shares,mark_usd',
    'r22/results/sol_2/output/full/state.csv': 'model,signal,nav_usd,settled_usd,unsettled_usd,rights_usd',
    'r23/cash.csv': 'model,signal,execution,orders,cash_usd,reserve_usd,after_reserve_usd,spent_usd,after_buys_usd,sales_pending_usd,payment_usd,close_cash_usd',
    'r22/results/sol_2/output/full/expected_daily.csv': 'book,date,archive_settled_usd,archive_unsettled_usd,archive_rights_usd,archive_equity_usd,archive_nav_usd',
    'r21/market/2019-12-31/closes.csv': 'date,security_id,close_usd,status',
    'r21/market/2020-01-31/closes.csv': 'date,security_id,close_usd,status',
}
O = 'r20/prefix/archive_orders.csv'
FI = 'r22/results/terra_a/first_answer/full/fills.csv'
CO = 'r22/results/terra_a/first_answer/full/expected_cost.csv'
H = 'r22/results/sol_2/output/full/holdings.csv'
ST = 'r22/results/sol_2/output/full/state.csv'
CA = 'r23/cash.csv'
DAILY = 'r22/results/sol_2/output/full/expected_daily.csv'


class AdmissionError(Exception):
    """Невозможно независимо установить или локализовать допустимый вход."""


def digest(path):
    try:
        h = hashlib.sha256()
        with path.open('rb') as f:
            for block in iter(lambda: f.read(1024 * 1024), b''):
                h.update(block)
        return h.hexdigest()
    except OSError as exc:
        raise AdmissionError('missing source: ' + str(path)) from exc


def read_csv(path, expected_header, dates=None):
    try:
        with path.open(encoding='utf-8', newline='') as f:
            reader = csv.DictReader(f, strict=True)
            if reader.fieldnames != expected_header.split(','):
                raise AdmissionError('schema: ' + str(path))
            rows = []
            for row in reader:
                if None in row or any(v is None for v in row.values()):
                    raise AdmissionError('malformed row: ' + str(path))
                if dates is None or row.get('date') in dates:
                    rows.append(row)
            return rows
    except (OSError, UnicodeError, csv.Error) as exc:
        raise AdmissionError('read: ' + str(path)) from exc


def verify_and_load(input_dir):
    """Хешировать источники целиком, выбирать значения только на двух датах."""
    input_dir = Path(input_dir)
    source_root = input_dir.parent.parent
    verified = {}
    for name, expected in MANIFEST_HASHES.items():
        path = input_dir / name
        actual = digest(path)
        if actual != expected:
            raise AdmissionError('manifest SHA: ' + name)
        verified['r24/inputs/' + name] = actual
    for name, expected in INPUT_HASHES.items():
        path = input_dir / name
        actual = digest(path)
        if actual != expected:
            raise AdmissionError('input SHA: ' + name)
        verified['r24/inputs/' + name] = actual
    for name, expected in SOURCE_HASHES.items():
        path = source_root / name
        actual = digest(path)
        if actual != expected:
            raise AdmissionError('source SHA: ' + name)
        verified[name] = actual
    for file, expected in (('sources.csv', SOURCE_HASHES), ('kit.csv', INPUT_HASHES)):
        entries = read_csv(input_dir / file, 'file,sha256')
        pairs = [(r['file'], r['sha256']) for r in entries]
        if len(pairs) != len(expected) or dict(pairs) != expected or len(dict(pairs)) != len(pairs):
            raise AdmissionError('manifest mapping: ' + file)
    tables = {}
    for name in INPUT_HASHES:
        tables[name] = read_csv(input_dir / name, HEADERS[name])
    for name in SOURCE_HASHES:
        dates = None
        if name == DAILY:
            dates = set(DATES.values())
        elif name.startswith('r21/market/'):
            signal = name.split('/')[2]
            dates = {DATES[signal]}
        tables[name] = read_csv(source_root / name, HEADERS[name], dates)
    return tables, verified


def assemble(tables, expected_orders=67, expected_positions=106,
             expected_by_date=None, expected_pools=32):
    """Соединить исходные строки по составным ключам и независимо пересчитать счет.

    Локальная ошибка обнуляет право использовать соответствующий общий пул. Если
    установить отсутствующий ключ нельзя, неизвестной считается целая дата.
    """
    if expected_by_date is None:
        expected_by_date = {'2020-01-02': 30, '2020-02-03': 37}
    errors, unsafe_pools, unsafe_dates = [], set(), set()
    bad_accounts = set()

    def issue(scope, key, reason):
        record = {'scope': scope, 'key': list(key), 'reason': reason}
        if record not in errors:
            errors.append(record)

    def date_for(signal):
        return DATES.get(signal)

    def index(rows, columns, label):
        result, duplicate = {}, set()
        for row in rows:
            try:
                key = tuple(row[c] for c in columns)
            except KeyError as exc:
                raise AdmissionError('schema ' + label) from exc
            if key in result:
                duplicate.add(key)
                issue('duplicate', (label,) + key, 'duplicate composite key')
            else:
                result[key] = row
        return result, duplicate

    def account_for(k):
        return k[:2]

    def mark_order(key, hint_rows, reason):
        model, signal, sid = key
        execution = date_for(signal)
        issue('order', key, reason)
        bad_accounts.add((model, signal))
        if execution is None:
            unsafe_dates.update(DATES.values())
            return
        signs = set()
        for raw in hint_rows:
            if not raw:
                continue
            side = raw.get('side', '')
            if side in ('BUY', 'SELL'):
                signs.add(side)
            try:
                amount = int(raw.get('signed_order', '0'))
                if amount:
                    signs.add('BUY' if amount > 0 else 'SELL')
            except (TypeError, ValueError):
                pass
        # Нет надежной стороны - ни один из двух пулов не получает ложный Q=0
        if not signs or any(x is None for x in hint_rows):
            signs = {'BUY', 'SELL'}
        unsafe_pools.update((execution, sid, side) for side in signs)

    tradespec = ('model', 'signal', 'security_id')
    acctspec = ('model', 'signal')
    archive, dup_archive = index(tables[O], tradespec, O)
    fills, dup_fills = index(tables[FI], tradespec, FI)
    fees, dup_fees = index(tables[CO], tradespec, CO)
    posted, dup_posted = index(tables['orders.csv'], tradespec, 'orders.csv')
    held, dup_held = index(tables[H], tradespec, H)
    positions_in, dup_positions = index(tables['positions.csv'], tradespec, 'positions.csv')
    states, dup_states = index(tables[ST], acctspec, ST)
    cash, dup_cash = index(tables[CA], acctspec, CA)
    accounts_in, dup_accounts = index(tables['accounts.csv'], acctspec, 'accounts.csv')
    daily, dup_daily = index(tables[DAILY], ('book', 'date'), DAILY)
    prices, dup_prices = {}, set()
    for signal, execution in DATES.items():
        filename = 'r21/market/' + signal + '/closes.csv'
        price_map, duplicates = index(tables[filename], ('date', 'security_id'), filename)
        prices[signal] = price_map
        dup_prices.update((signal,) + p for p in duplicates)
    expected_accounts = {(m, s) for s in DATES for m in MODELS}
    for label, mapping, duplicated in ((ST, states, dup_states), (CA, cash, dup_cash),
                                        ('accounts.csv', accounts_in, dup_accounts)):
        for k in expected_accounts.symmetric_difference(mapping):
            issue('account', (label,) + k, 'missing or unexpected account')
            unsafe_dates.add(date_for(k[1])) if date_for(k[1]) else unsafe_dates.update(DATES.values())
        for k in duplicated:
            unsafe_dates.add(date_for(k[1])) if date_for(k[1]) else unsafe_dates.update(DATES.values())
    for k in expected_accounts:
        model, signal = k
        expected_daily_key = (model, DATES[signal])
        if expected_daily_key not in daily or expected_daily_key in dup_daily:
            issue('account', k, 'missing or duplicate daily account')
            bad_accounts.add(k)
            unsafe_dates.add(DATES[signal])

    all_trade_keys = set(archive) | set(fills) | set(fees) | set(posted)
    four_sets = (set(archive), set(fills), set(fees), set(posted))
    if all(x == four_sets[0] for x in four_sets):
        date_counts = Counter(DATES.get(k[1], 'UNKNOWN') for k in four_sets[0])
        if len(four_sets[0]) != expected_orders or dict(date_counts) != expected_by_date:
            issue('coverage', ('orders',), 'missing unknown order or wrong date counts')
            for date in set(expected_by_date) | set(date_counts):
                if date not in expected_by_date:
                    unsafe_dates.update(DATES.values())
                elif date_counts[date] != expected_by_date[date]:
                    unsafe_dates.add(date)
    for k in all_trade_keys:
        if k[0] not in MODELS or k[1] not in DATES or not k[2]:
            issue('order', k, 'unexpected book, signal or missing security_id')
            unsafe_dates.update(DATES.values())
        if (k not in archive or k not in fills or k not in fees or k not in posted or
            k in dup_archive or k in dup_fills or k in dup_fees or k in dup_posted):
            mark_order(k, (archive.get(k), posted.get(k)), 'missing or duplicate order/fill/fee/input')

    all_pos_keys = set(held) | set(positions_in)
    if set(held) == set(positions_in) and len(held) != expected_positions:
        issue('coverage', ('positions',), 'missing unknown position')
        unsafe_dates.update(DATES.values())
    position_records, position_map = [], {}
    for k in sorted(all_pos_keys):
        model, signal, sid = k
        ex = date_for(signal)
        row = dict(model=model, signal=signal, execution=ex or '', security_id=sid,
                   held=None, close_usd=None, signal_mark_usd=None, signed_order=None,
                   closing_shares=None, initial_status='UNKNOWN', initial_reason='',
                   closing_status='UNKNOWN', closing_reason='', status='UNKNOWN', reason='')
        failures = []
        raw, inp = held.get(k), positions_in.get(k)
        if model not in MODELS or ex is None or not sid:
            failures.append('invalid book, date or security_id')
            unsafe_dates.update(DATES.values())
        if raw is None or inp is None or k in dup_held or k in dup_positions:
            failures.append('missing or duplicate source/input position')
        price = prices.get(signal, {}).get((ex, sid))
        if price is None or (signal, ex, sid) in dup_prices:
            failures.append('missing or duplicate dated conditional Close')
        try:
            if raw is not None:
                row['held'] = int(raw['held_shares'])
                row['signal_mark_usd'] = F(raw['mark_usd'])
                if row['held'] < 0 or row['signal_mark_usd'] < 0 or (row['held'] > 0 and row['signal_mark_usd'] == 0):
                    failures.append('invalid held or signal mark')
            if price is not None:
                row['close_usd'] = F(price['close_usd'])
                if price['status'] != 'conditional_nominal_vendor_close' or row['close_usd'] <= 0:
                    failures.append('invalid conditional Close')
            if raw is not None and inp is not None and price is not None:
                if (inp['execution'] != ex or int(inp['held']) != row['held'] or
                    F(inp['signal_mark_usd']) != row['signal_mark_usd'] or
                    F(inp['close_usd']) != row['close_usd']):
                    failures.append('position differs from independent source')
        except (ValueError, KeyError, TypeError, ZeroDivisionError):
            failures.append('malformed position or price')
        if failures:
            row['reason'] = '; '.join(failures)
            row['initial_reason'] = row['reason']
            row['closing_reason'] = 'initial position unknown'
            issue('position', k, row['reason'])
            bad_accounts.add((model, signal))
            if ex:
                unsafe_pools.update((ex, sid, side) for side in ('BUY', 'SELL'))
        else:
            row['status'] = 'OK'
            row['initial_status'] = 'OK'
        position_records.append(row)
        position_map[k] = row
    for k in all_trade_keys - all_pos_keys:
        mark_order(k, (archive.get(k), posted.get(k)), 'trade without position')

    order_records, order_map = [], {}
    for k in sorted(all_trade_keys):
        model, signal, sid = k
        ex = date_for(signal)
        row = dict(model=model, signal=signal, execution=ex or '', security_id=sid,
                   held=None, close_usd=None, side='', qty=None, limit_usd=None,
                   signal_mark_usd=None, gross_usd=None, fee_usd=None,
                   status='UNKNOWN', reason='')
        raw, fill, cost, inp, pos = (archive.get(k), fills.get(k), fees.get(k),
                                    posted.get(k), position_map.get(k))
        failures = []
        if None in (raw, fill, cost, inp, pos):
            failures.append('missing order/fill/fee/input/position')
        if k in dup_archive | dup_fills | dup_fees | dup_posted:
            failures.append('duplicate order/fill/fee/input')
        if pos is None or pos['status'] != 'OK':
            failures.append('position not established')
        try:
            if raw is not None:
                signed = int(raw['signed_order'])
                row['qty'] = abs(signed)
                row['side'] = 'BUY' if signed > 0 else 'SELL' if signed < 0 else ''
                row['limit_usd'] = F(raw['order_limit_usd'])
                if not row['side'] or row['limit_usd'] <= 0:
                    failures.append('invalid signed order or limit')
                if raw['execution'] != ex:
                    failures.append('order execution date')
            else:
                signed = 0
                if inp is not None:
                    row['side'] = inp.get('side', '')
            if pos is not None:
                row.update(held=pos['held'], close_usd=pos['close_usd'], signal_mark_usd=pos['signal_mark_usd'])
            if raw is not None and pos is not None and pos['status'] == 'OK':
                if int(raw['held_at_signal']) != row['held'] or F(raw['signal_mark_usd']) != row['signal_mark_usd']:
                    failures.append('order held or signal mark')
                if row['held'] + signed < 0:
                    failures.append('oversold position')
                direction = 1 if signed > 0 else -1
                if row['side'] and direction * (row['limit_usd'] - row['close_usd']) < 0:
                    failures.append('limit excludes conditional Close')
                row['gross_usd'] = row['qty'] * row['close_usd']
                row['fee_usd'] = RATE * row['gross_usd']
            if fill is not None and raw is not None:
                if fill['execution'] != ex or int(fill['archived_fill']) != signed or F(fill['fill_price_usd']) != row['close_usd']:
                    failures.append('archive fill, execution or Close mismatch')
            if cost is not None and raw is not None:
                if cost['execution'] != ex or F(cost['commission_usd']) != row['fee_usd']:
                    failures.append('computed fee versus archive mismatch')
            if inp is not None and raw is not None and pos is not None:
                if (inp['execution'] != ex or inp['side'] != row['side'] or
                    int(inp['held']) != row['held'] or int(inp['qty']) != row['qty'] or
                    F(inp['close_usd']) != row['close_usd'] or F(inp['limit_usd']) != row['limit_usd'] or
                    F(inp['archive_fee_usd']) != row['fee_usd']):
                    failures.append('prepared order differs from independently reconstructed order')
        except (ValueError, KeyError, TypeError, ZeroDivisionError):
            failures.append('malformed order or control')
        if failures:
            row['reason'] = '; '.join(failures)
            mark_order(k, (raw, inp), row['reason'])
        else:
            row['status'] = 'OK'
        order_records.append(row)
        order_map[k] = row

    # Число подач проверяем до оценки конечных позиций и NAV. Одного общего
    # совпадения 30/37 недостаточно: пропуск в одной книге может быть скрыт
    # лишней строкой в другой книге того же дня.
    for model, signal in sorted(expected_accounts):
        key, ex = (model, signal), DATES[signal]
        funds, prepared_account = cash.get(key), accounts_in.get(key)
        archived_count = sum(k[:2] == key for k in archive)
        prepared_count = sum(k[:2] == key for k in posted)
        try:
            if (funds is None or prepared_account is None or funds['execution'] != ex or
                prepared_account['execution'] != ex or int(funds['orders']) != archived_count or
                int(prepared_account['orders']) != prepared_count or archived_count != prepared_count):
                issue('account', key, 'incomplete order count or wrong execution date')
                bad_accounts.add(key)
                unsafe_dates.add(ex)
        except (ValueError, KeyError, TypeError):
            issue('account', key, 'invalid order count')
            bad_accounts.add(key)
            unsafe_dates.add(ex)

    pool_values = defaultdict(list)
    for row in order_records:
        if row['status'] == 'OK':
            pool_values[(row['execution'], row['security_id'], row['side'])].append(row)
    if not errors and len(pool_values) != expected_pools:
        issue('coverage', ('pools',), 'unexpected count of common keys')
        unsafe_dates.update(DATES.values())
    for key, entries in pool_values.items():
        if len({(r['close_usd'], r['limit_usd']) for r in entries}) != 1:
            issue('pool', key, 'different conditional Close or limit between models')
            unsafe_pools.add(key)
            for r in entries:
                r['status'], r['reason'] = 'UNKNOWN', 'different common-pool price or limit'
                bad_accounts.add((r['model'], r['signal']))

    # Первоначальная позиция и остаток после заявки - два разных факта.
    # Непроверенную заявку нельзя превращать в известный signed_order или в ноль.
    for key, pos in position_map.items():
        if pos['initial_status'] != 'OK':
            continue
        order = order_map.get(key)
        if pos['execution'] in unsafe_dates:
            pos.update(status='UNKNOWN', reason='date order completeness unknown',
                       closing_status='UNKNOWN', closing_reason='date order completeness unknown')
        elif order is not None and order['status'] != 'OK':
            pos.update(status='UNKNOWN', reason='order unknown',
                       closing_status='UNKNOWN', closing_reason=order['reason'] or 'order unknown')
        else:
            signed = 0 if order is None else order['qty'] * (1 if order['side'] == 'BUY' else -1)
            pos.update(signed_order=signed, closing_shares=pos['held'] + signed,
                       closing_status='OK', closing_reason='')

    account_records = []
    for model, signal in sorted(expected_accounts):
        ex, key = DATES[signal], (model, signal)
        row = dict(model=model, signal=signal, execution=ex, orders=None,
                   signal_nav_usd=None, signal_cash_usd=None, signal_rights_usd=None,
                   reserved_usd=None, after_reserve_usd=None, spent_usd=None, after_buys_usd=None,
                   payment_after_trades_usd=None, closing_rights_usd=None, cash_usd=None,
                   pending_usd=None, equity_usd=None, fee_usd=None, nav_usd=None,
                   status='UNKNOWN', reason='')
        state, funds, book, inp = states.get(key), cash.get(key), daily.get((model, ex)), accounts_in.get(key)
        posrows = [p for p in position_records if (p['model'], p['signal']) == key]
        ordrows = [o for o in order_records if (o['model'], o['signal']) == key]
        failures = []
        if None in (state, funds, book, inp):
            failures.append('missing source/input account')
        if ex in unsafe_dates:
            failures.append('date order completeness unknown')
        if key in bad_accounts or any(p['status'] != 'OK' for p in posrows) or any(o['status'] != 'OK' for o in ordrows):
            failures.append('order or position unknown')
        try:
            if not failures:
                start = F(state['settled_usd'])
                initial_rights = F(state['rights_usd'])
                nav0 = sum((p['held'] * p['signal_mark_usd'] for p in posrows), F(0)) + start + initial_rights
                reserve = sum((o['qty'] * o['limit_usd'] * (1 + RATE) for o in ordrows if o['side'] == 'BUY'), F(0))
                spent = sum((o['gross_usd'] + o['fee_usd'] for o in ordrows if o['side'] == 'BUY'), F(0))
                pending = sum((o['gross_usd'] - o['fee_usd'] for o in ordrows if o['side'] == 'SELL'), F(0))
                fee_total = sum((o['fee_usd'] for o in ordrows), F(0))
                equity = sum((p['closing_shares'] * p['close_usd'] for p in posrows), F(0))
                payment = F(funds['payment_usd'])
                rights = F(book['archive_rights_usd'])
                close_cash = start - spent + payment
                nav = close_cash + pending + rights + equity
                row.update(orders=len(ordrows), signal_nav_usd=nav0, signal_cash_usd=start,
                    signal_rights_usd=initial_rights, reserved_usd=reserve,
                    after_reserve_usd=start-reserve, spent_usd=spent, after_buys_usd=start-spent,
                    payment_after_trades_usd=payment, closing_rights_usd=rights, cash_usd=close_cash,
                    pending_usd=pending, equity_usd=equity, fee_usd=fee_total, nav_usd=nav)
                if F(state['unsettled_usd']) != 0 or F(state['nav_usd']) != nav0:
                    failures.append('initial NAV or unsettled')
                if funds['execution'] != ex or int(funds['orders']) != len(ordrows):
                    failures.append('cash date or order count')
                    unsafe_dates.add(ex)
                if not (0 <= spent <= reserve <= start):
                    failures.append('reserve or available cash')
                values = {'cash_usd':start, 'reserve_usd':reserve, 'after_reserve_usd':start-reserve,
                    'spent_usd':spent, 'after_buys_usd':start-spent, 'sales_pending_usd':pending,
                    'close_cash_usd':close_cash}
                if any(F(funds[name]) != value for name,value in values.items()):
                    failures.append('cash timing or amounts')
                controls = {'settled':close_cash, 'unsettled':pending, 'rights':rights, 'equity':equity, 'nav':nav}
                if any(F(book['archive_' + name + '_usd']) != value for name,value in controls.items()):
                    failures.append('daily baseline NAV or components')
                values = {'signal_nav_usd':nav0, 'signal_cash_usd':start, 'reserved_usd':reserve,
                    'payment_after_trades_usd':payment, 'closing_rights_usd':rights,
                    'archive_cash_usd':close_cash, 'archive_pending_usd':pending,
                    'archive_equity_usd':equity, 'archive_fee_usd':fee_total, 'archive_nav_usd':nav}
                if inp['execution'] != ex or int(inp['orders']) != len(ordrows) or any(F(inp[name]) != val for name,val in values.items()):
                    failures.append('prepared account mismatch')
        except (ValueError, KeyError, TypeError, ZeroDivisionError):
            failures.append('malformed account or unknown position')
        if failures:
            row['reason'] = '; '.join(failures)
            issue('account', key, row['reason'])
            # Локальная ошибка строки уже пометила затронутый пул. Независимые
            # пулы сохраняются, хотя счет целиком при этом имеет статус UNKNOWN
            if any(reason != 'order or position unknown' for reason in failures):
                for order in ordrows:
                    if order['side'] in ('BUY', 'SELL'):
                        unsafe_pools.add((ex, order['security_id'], order['side']))
        else:
            row['status'] = 'OK'
        account_records.append(row)
    # Статус даты может выявиться при сверке более позднего по порядку счета.
    # Обнуляем не данные, а доказанность: значения остатка и NAV оставляем None.
    for pos in position_records:
        if pos['execution'] in unsafe_dates:
            pos.update(signed_order=None, closing_shares=None, status='UNKNOWN',
                       reason='date order completeness unknown', closing_status='UNKNOWN',
                       closing_reason='date order completeness unknown')
    for account in account_records:
        if account['execution'] in unsafe_dates:
            account.update(status='UNKNOWN', reason='date order completeness unknown')
            for field in ('orders', 'reserved_usd', 'after_reserve_usd', 'spent_usd',
                          'after_buys_usd', 'cash_usd', 'pending_usd', 'equity_usd',
                          'fee_usd', 'nav_usd'):
                account[field] = None
    return dict(orders=order_records, positions=position_records, accounts=account_records,
                errors=errors, unsafe_pools=unsafe_pools, unsafe_dates=unsafe_dates)


def reconstruct(input_dir):
    tables, source_hashes = verify_and_load(input_dir)
    result = assemble(tables)
    result['source_hashes'] = source_hashes
    return result
