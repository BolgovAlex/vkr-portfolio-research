#!/usr/bin/env python3
"""Годовые входы Terra B, без портфельного расчета"""

import csv
import hashlib
import json
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path

import pyarrow
import pyarrow.parquet as pq


BASE = "research/hq_reviews/r25"
KIT = f"{BASE}/inputs"
EVENT_SOURCE = "research/data_foundation/s04/development_path_events.parquet"
CAL_SOURCE = "research/s04_next/daily_calendar.csv"
FIRST = date(2019, 12, 31)
LAST = date(2020, 12, 30)
SHORT_END = "2020-02-03"
REVISION = "9e22a7e13173ae7b35980c4b300721d85ccf4cf2"

# Хеши непосредственно из Git на исходной ревизии
PINNED = {
    f"{KIT}/kit.csv": "50b35dfb993d640bf7ac882202e0572f8a7ae4564fe15c4b1c84052956b4132c",
    f"{BASE}/source_lock.csv": "bd746755d4d7dd7554e56de797181677e45835adf28a23d58caeaa042fc39d40",
    "research/hq_reviews/r21/market.py": "82f0c160f7746709cf02a8f8fba3a4e8664c4a622a2b3fcce797c8c57f11369a",
    f"{BASE}/pilot/nominal/full/events.csv": "eec6b048f9637fb028915e7d9a6a9076d3c970cdb52f7f4f75b1f9323bb7e009",
    f"{BASE}/pilot/nominal/full/open_rights.csv": "0be6184bd5c1682fc8303c8c715ec942082b6d5138987548617dafcaf510ca1d",
    f"{BASE}/pilot/nominal/full/planned_open_rights.csv": "aa61370f0649d5d818fd51bc9c6a48e048d0b60360df2e8ceafa027fe90fe694",
    f"{BASE}/pilot/nominal/prefix/events.csv": "47aec51125b1a626ddf5f8c23d3869bdfdf63d72e1723780176429233ae91e11",
    f"{BASE}/pilot/nominal/prefix/open_rights.csv": "dd487a3adcb2128716094e36cf60cecb7fbb80c217ad7bf2a635780c06775f64",
    f"{BASE}/pilot/nominal/prefix/planned_open_rights.csv": "aa61370f0649d5d818fd51bc9c6a48e048d0b60360df2e8ceafa027fe90fe694",
}
R21 = ["research/hq_reviews/r21/market/2019-12-31/events.csv", "research/hq_reviews/r21/market/2020-01-31/events.csv"]

EVENT_FIELDS = "signal date security_id event_type source_status cash_per_share_usd source_cash_usd split_ratio source_split_ratio scheduled_date basis_failure cash_failure cash_source_grade v1_security_id source_symbol event_evidence usability pay_after_window pay_after_year actual_payment cash_available".split()
ISSUE_FIELDS = "signal date security_id source reason status impact unblock".split()
SETTLEMENT_FIELDS = "sale_date settlement_t_plus_2 first_open_on_or_after first_open_strictly_after actual_cash_available r22_short_queue".split()
LINK_FIELDS = "kind model date security_id origin source_signal source_per_share scheduled_date saved_amount implied_integer_multiple status detail".split()


def rows(path):
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def write_csv(path, fields, data):
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(data)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def add_issue(issues, reason, status, source, impact, unblock, signal="", day="", security=""):
    issues.append(dict(signal=signal, date=day, security_id=security, source=source,
                       reason=reason, status=status, impact=impact, unblock=unblock))


def check_inputs(root, issues):
    expected = dict(PINNED)
    kit_path = root / f"{KIT}/kit.csv"
    lock_path = root / f"{BASE}/source_lock.csv"
    if kit_path.is_file() and digest(kit_path) == PINNED[f"{KIT}/kit.csv"]:
        expected.update({f"{KIT}/{r['file']}": r['sha256'] for r in rows(kit_path)})
        sources = root / f"{KIT}/sources.csv"
        if sources.is_file() and digest(sources) == expected.get(f"{KIT}/sources.csv"):
            expected.update({r['file']: r['sha256'] for r in rows(sources) if r['file'] in (EVENT_SOURCE, CAL_SOURCE)})
    if lock_path.is_file() and digest(lock_path) == PINNED[f"{BASE}/source_lock.csv"]:
        expected.update({r['path']: r['sha256'] for r in rows(lock_path) if r['path'] in R21})
    required = set(PINNED) | {f"{KIT}/{x}.csv" for x in ("windows", "sessions", "universe", "sources")}
    required.update((EVENT_SOURCE, CAL_SOURCE, *R21))
    versions, good = [], set()
    for path in sorted(required):
        actual = digest(root / path) if (root / path).is_file() else "MISSING"
        want = expected.get(path, "UNKNOWN")
        status = "MATCH" if want != "UNKNOWN" and actual == want else "STOP"
        versions.append(dict(file=path, expected_sha256=want, actual_sha256=actual, status=status))
        if status == "MATCH":
            good.add(path)
        else:
            add_issue(issues, "отсутствует файл или не совпадает хеш", "STOP", path,
                      "зависимые результаты не готовятся", "восстановить вход из указанной ревизии")
    return versions, good


def read_grid(root):
    windows = rows(root / f"{KIT}/windows.csv")
    sessions = rows(root / f"{KIT}/sessions.csv")
    universe = rows(root / f"{KIT}/universe.csv")
    if (len(windows), len(sessions), len(universe)) != (12, 252, 490):
        raise ValueError("неожиданный размер готовой сетки")
    win = {r['signal']: r for r in windows}
    if len(win) != 12:
        raise ValueError("повтор сигналов")
    ds, ids, active = defaultdict(list), defaultdict(list), Counter()
    for r in sessions:
        if r['signal'] not in win or not r['signal'] < r['date'] <= win[r['signal']]['end'] or not FIRST.isoformat() < r['date'] <= LAST.isoformat():
            raise ValueError("сессия вне своего окна")
        ds[r['signal']].append(r['date'])
    for r in universe:
        if r['signal'] not in win or r['active'] not in ('0', '1'):
            raise ValueError("неизвестный сигнал или признак состава")
        ids[r['signal']].append(r['security_id'])
        active[r['signal']] += int(r['active'])
    all_dates = [r['date'] for r in sessions]
    if len(set(all_dates)) != 252:
        raise ValueError("сессии разных окон пересекаются")
    for sig, w in win.items():
        if len(set(ds[sig])) != len(ds[sig]) or len(set(ids[sig])) != len(ids[sig]):
            raise ValueError("повтор в сессиях или составе")
        if (len(ds[sig]), len(ids[sig]), len(ds[sig]) * len(ids[sig])) != (int(w['sessions']), int(w['known']), int(w['daily_keys'])):
            raise ValueError("показатели окна не совпали с готовой сеткой")
        if active[sig] != int(w['active']) or active[sig] != 16:
            raise ValueError("число активных выпусков не совпало")
        if min(ds[sig]) != w['execution'] or max(ds[sig]) != w['end']:
            raise ValueError("границы сессий не совпали с окном")
    keys = {(s, d, i) for s in win for d in ds[s] for i in ids[s]}
    if len(keys) != 10319:
        raise ValueError("дневных ключей не 10319")
    return win, ds, ids, keys


def daystr(value):
    return value.date().isoformat() if value is not None else ""


def decimal_value(value):
    try:
        result = Decimal(str(value))
        return result if result.is_finite() else None
    except (InvalidOperation, ValueError):
        return None


def normalize_event(row, end):
    kind, status = row['event_type'], row['event_status']
    amount = decimal_value(row['cash_usd'])
    ratio = decimal_value(row['split_ratio'])
    scheduled, day = daystr(row['payable_on']), daystr(row['date'])
    basis_ok = row['basis_failure'] is False
    cash_ok = row['cash_failure'] is False
    supported_cash = (kind == 'dividends' and status == 'cash_amount_and_payable_supported'
                      and basis_ok and cash_ok and amount is not None and amount >= 0
                      and scheduled != '' and scheduled >= day)
    supported_split = (kind == 'splits' and status == 'quantity_split_with_document'
                       and basis_ok and cash_ok and ratio is not None and ratio > 0)
    def after(bound):
        if scheduled:
            return str(int(scheduled > bound))
        return 'NOT_APPLICABLE' if supported_split else 'UNKNOWN'
    return dict(signal=daystr(row['signal_date']), date=day, security_id=row['security_id'],
                event_type=kind, source_status=status,
                cash_per_share_usd=str(amount) if supported_cash else '',
                source_cash_usd='' if row['cash_usd'] is None else str(row['cash_usd']),
                split_ratio=str(ratio) if supported_split else '',
                source_split_ratio='' if row['split_ratio'] is None else str(row['split_ratio']),
                scheduled_date=scheduled, basis_failure=str(row['basis_failure']),
                cash_failure=str(row['cash_failure']), cash_source_grade=row['cash_source_grade'] or '',
                v1_security_id=row['v1_security_id'] or '', source_symbol=row['source_symbol'] or '',
                event_evidence=row['event_evidence'] or '',
                usability='CONDITIONAL' if supported_cash or supported_split else 'STOP',
                pay_after_window=after(end), pay_after_year=after(LAST.isoformat()),
                actual_payment='NOT_APPLICABLE' if supported_split else 'UNKNOWN',
                cash_available='NOT_APPLICABLE' if supported_split else 'UNKNOWN')


def build_events(root, win, ds, ids, keys, issues):
    table = pq.read_table(root / EVENT_SOURCE, filters=[
        ('date', '>', datetime.combine(FIRST, datetime.min.time())),
        ('date', '<=', datetime.combine(LAST, datetime.min.time())),
        ('signal_date', 'in', [datetime.fromisoformat(x) for x in win]),
    ])
    known = {sig: set(v) for sig, v in ids.items()}
    events, off_grid = [], []
    for source_row in table.to_pylist():
        sig, day, sid = daystr(source_row['signal_date']), daystr(source_row['date']), source_row['security_id']
        if sig not in win or sid not in known[sig] or not sig < day <= win[sig]['end']:
            continue
        event = normalize_event(source_row, win[sig]['end'])
        key = (sig, day, sid)
        if key not in keys:
            off_grid.append(event)
            add_issue(issues, 'событие источника вне торговых сессий сетки', 'STOP', EVENT_SOURCE,
                      'событие не сопоставлено дневному ключу', 'разрешить дату события и календарь', sig, day, sid)
            continue
        events.append(event)
        if event['usability'] == 'STOP':
            add_issue(issues, 'неподтверждено событие, база, сумма или срок', 'STOP', EVENT_SOURCE,
                      'блокировать зависимый учет события', 'подтвердить тип, базу, сумму и дату на разрешенном источнике', sig, day, sid)
        if event['actual_payment'] == 'UNKNOWN':
            add_issue(issues, 'фактическая выплата и расходуемость неизвестны', 'UNKNOWN', EVENT_SOURCE,
                      'срок источника не устанавливает зачисление и свободную кассу',
                      'получить выписку исследуемого счета и правило доступности', sig, day, sid)
    events.sort(key=lambda r: (r['signal'], r['date'], r['security_id'], r['event_type'], r['source_status']))
    counts = Counter((r['signal'], r['date'], r['security_id'], r['event_type']) for r in events)
    for (sig, day, sid, kind), n in sorted(counts.items()):
        if n > 1:
            add_issue(issues, f'повтор события одного типа: {kind}, строк {n}', 'STOP', EVENT_SOURCE,
                      'не суммировать записи автоматически', 'сверить идентичность событий', sig, day, sid)
    groups = defaultdict(list)
    for r in events:
        groups[(r['date'], r['security_id'], r['event_type'])].append(r)
    repeated = []
    for (day, sid, kind), group in sorted(groups.items()):
        signals = sorted({r['signal'] for r in group})
        if len(signals) > 1:
            repeated.append(dict(date=day, security_id=sid, event_type=kind,
                                 signals='|'.join(signals), source_rows=len(group)))
            add_issue(issues, 'одно событие в нескольких срезах', 'STOP', EVENT_SOURCE,
                      'возможен повторный учет', 'сверить пересечение окон и идентичность', '|'.join(signals), day, sid)
    coverage_counts = Counter((r['signal'], r['date'], r['security_id']) for r in events)
    coverage = [dict(signal=s, date=d, security_id=i, event_rows=coverage_counts[(s, d, i)],
                     source_observation='REPORTED' if coverage_counts[(s, d, i)] else 'NO_SOURCE_ROW')
                for s, d, i in sorted(keys)]
    add_issue(issues, 'нет независимого доказательства полноты разреженного файла событий', 'UNKNOWN', EVENT_SOURCE,
              'NO_SOURCE_ROW не доказывает отсутствие корпоративного события',
              'подтвердить полноту источника для каждого выпуска и даты', security='*')
    return events, off_grid, repeated, coverage


def read_calendar(root):
    calendar = {}
    for r in rows(root / CAL_SOURCE):
        day = date.fromisoformat(r['date'])
        if not FIRST <= day <= LAST:
            continue
        if day in calendar or r['xnys_trading_session'] not in ('0', '1') or r['candidate_standard_equity_settlement_day'] not in ('0', '1'):
            raise ValueError('повтор или неизвестный признак календаря')
        calendar[day] = (int(r['xnys_trading_session']), int(r['candidate_standard_equity_settlement_day']))
    current = FIRST
    while current <= LAST:
        if current not in calendar:
            raise ValueError(f'в календаре отсутствует {current}')
        current += timedelta(days=1)
    return calendar


def settlement_dates(sale, calendar, end=LAST):
    current, found = sale + timedelta(days=1), []
    while current <= end and len(found) < 2:
        if current not in calendar:
            return ('UNKNOWN', 'UNKNOWN', 'UNKNOWN')
        if calendar[current][1] == 1:
            found.append(current)
        current += timedelta(days=1)
    if len(found) != 2:
        return ('UNKNOWN', 'UNKNOWN', 'UNKNOWN')
    settlement = found[1]
    def find_open(start):
        current = start
        while current <= end:
            if current not in calendar:
                return 'UNKNOWN'
            if calendar[current][0] == 1:
                return current.isoformat()
            current += timedelta(days=1)
        return 'UNKNOWN'
    return (settlement.isoformat(), find_open(settlement), find_open(settlement + timedelta(days=1)))


def build_settlements(root, ds, issues):
    calendar = read_calendar(root)
    session_dates = {date.fromisoformat(d) for dates in ds.values() for d in dates}
    expected = {d for d, (trading, _) in calendar.items() if FIRST < d <= LAST and trading == 1}
    if session_dates != expected:
        raise ValueError('торговые сессии сетки и календаря S04 различаются')
    output = []
    for sale in sorted(session_dates):
        settlement, opening, later = settlement_dates(sale, calendar)
        row = dict(sale_date=sale.isoformat(), settlement_t_plus_2=settlement,
                   first_open_on_or_after=opening, first_open_strictly_after=later,
                   actual_cash_available='UNKNOWN',
                   r22_short_queue='PENDING_THROUGH_2020-02-03' if sale.isoformat() <= SHORT_END else 'NOT_APPLICABLE')
        output.append(row)
        if 'UNKNOWN' in (settlement, opening, later):
            add_issue(issues, 'дата расчета или открытия за пределом разрешенного окна', 'UNKNOWN', CAL_SOURCE,
                      'невозможно определить дату внутри окна', 'отдельно разрешить и проверить последующий календарь', day=sale.isoformat())
        add_issue(issues, 'фактическая доступность выручки не установлена', 'UNKNOWN', CAL_SOURCE,
                  'условный T+2 не означает свободную кассу', 'выписка и правила исследуемого брокерского счета', day=sale.isoformat())
    return output


def compare_r21(root, events, issues):
    out, summaries = [], []
    for path, sig, end in [(R21[0], '2019-12-31', '2020-01-31'), (R21[1], '2020-01-31', SHORT_END)]:
        old = rows(root / path)
        new = [r for r in events if r['signal'] == sig and r['date'] <= end]
        start = len(out)
        old_keys = Counter((r['date'], r['security_id']) for r in old)
        new_keys = Counter((r['date'], r['security_id']) for r in new)
        for day, sid in sorted(set(old_keys) | set(new_keys)):
            a = [r for r in old if (r['date'], r['security_id']) == (day, sid)]
            b = [r for r in new if (r['date'], r['security_id']) == (day, sid)]
            ok = (len(a) == len(b) == 1 and b[0]['event_type'] == 'dividends' and
                  b[0]['usability'] == 'CONDITIONAL' and
                  decimal_value(a[0]['per_share_usd']) == decimal_value(b[0]['cash_per_share_usd']) and
                  a[0]['scheduled_date'] == b[0]['scheduled_date'])
            out.append(dict(signal=sig, date=day, security_id=sid, old_rows=len(a), new_rows=len(b),
                            old_amount=a[0]['per_share_usd'] if len(a) == 1 else '',
                            new_amount=b[0]['cash_per_share_usd'] if len(b) == 1 else '',
                            old_scheduled=a[0]['scheduled_date'] if len(a) == 1 else '',
                            new_scheduled=b[0]['scheduled_date'] if len(b) == 1 else '', status='MATCH' if ok else 'STOP'))
            if not ok:
                add_issue(issues, 'расхождение с событием R21', 'STOP', path,
                          'не подтвержден перенос события', 'сверить исходные строки и базу', sig, day, sid)
        matches = sum(r['status'] == 'MATCH' for r in out[start:])
        summaries.append(dict(signal=sig, scope_end=end, old_events=len(old), new_events=len(new),
                              matched_events=matches,
                              status='MATCH' if len(old) == len(new) == matches else 'STOP'))
    return out, summaries


def integer_multiple(total, rate):
    amount, per_share = decimal_value(total), decimal_value(rate)
    if amount is None or per_share is None or amount < 0 or per_share < 0:
        return None
    if per_share == 0:
        return 'UNDETERMINED' if amount == 0 else None
    amount_num, amount_den = amount.as_integer_ratio()
    rate_num, rate_den = per_share.as_integer_ratio()
    quotient, remainder = divmod(amount_num * rate_den, amount_den * rate_num)
    return str(quotient) if remainder == 0 else None


def link_short(root, events, issues):
    full = rows(root / f'{BASE}/pilot/nominal/full/events.csv')
    prefix = rows(root / f'{BASE}/pilot/nominal/prefix/events.csv')
    open_full = rows(root / f'{BASE}/pilot/nominal/full/open_rights.csv')
    open_prefix = rows(root / f'{BASE}/pilot/nominal/prefix/open_rights.csv')
    plan_full = rows(root / f'{BASE}/pilot/nominal/full/planned_open_rights.csv')
    plan_prefix = rows(root / f'{BASE}/pilot/nominal/prefix/planned_open_rights.csv')
    ent = [r for r in full if r['type'] == 'dividend_entitlement']
    pays = [r for r in full if r['type'] == 'dividend_payment']
    if (len(ent), len(pays), len(full)) != (15, 9, 24):
        add_issue(issues, 'не совпало число записей короткого опыта', 'STOP', 'pilot/nominal/full/events.csv',
                  'связность начислений и выплат неполная', 'сверить сохраненный короткий опыт')
    source = defaultdict(list)
    for r in events:
        if r['signal'] == '2019-12-31' and r['date'] <= '2020-01-31':
            source[(r['date'], r['security_id'])].append(r)
    ents = defaultdict(list)
    for r in ent:
        ents[(r['model'], r['security_id'], r['origin'])].append(r)
    paid = defaultdict(list)
    for r in pays:
        paid[(r['model'], r['security_id'], r['origin'])].append(r)
    opens = defaultdict(list)
    for r in open_full:
        opens[(r['model'], r['security_id'], r['origin'])].append(r)
    result = []
    for e in ent:
        key = (e['model'], e['security_id'], e['origin'])
        candidates = source[(e['origin'], e['security_id'])]
        src = candidates[0] if len(candidates) == 1 else None
        rate = src['cash_per_share_usd'] if src else ''
        multiple = integer_multiple(e['amount_usd'], rate)
        ok = (len(ents[key]) == 1 and src is not None and src['event_type'] == 'dividends'
              and src['usability'] == 'CONDITIONAL' and e['date'] == e['origin'] and multiple is not None)
        result.append(dict(kind='entitlement', model=e['model'], date=e['date'], security_id=e['security_id'],
                           origin=e['origin'], source_signal=src['signal'] if src else '', source_per_share=rate,
                           scheduled_date=src['scheduled_date'] if src else '', saved_amount=e['amount_usd'],
                           implied_integer_multiple=multiple if multiple is not None else '', status='MATCH' if ok else 'STOP',
                           detail='кратность не доказывает позицию'))
        if not ok:
            add_issue(issues, 'начисление не связано с исходным событием', 'STOP', 'pilot/nominal/full/events.csv',
                      'нельзя подтвердить сохраненное начисление', 'сверить событие и исходный учет',
                      '2019-12-31', e['date'], e['security_id'])
        expected_paid = bool(src and src['scheduled_date'] <= SHORT_END)
        if expected_paid:
            matches = paid[key]
            valid = (len(matches) == 1 and matches[0]['date'] == src['scheduled_date'] and
                     decimal_value(matches[0]['amount_usd']) == decimal_value(e['amount_usd']) and not opens[key])
        else:
            matches = opens[key]
            valid = (len(matches) == 1 and src is not None and matches[0]['scheduled_date'] == src['scheduled_date'] and
                     decimal_value(matches[0]['amount_usd']) == decimal_value(e['amount_usd']) and not paid[key])
        if not valid:
            add_issue(issues, 'выплата или открытое право не связаны с начислением', 'STOP', 'pilot/nominal/full',
                      'не подтвержден перенос права', 'сверить дату и сумму начисления и права',
                      '2019-12-31', e['origin'], e['security_id'])
    for p in pays:
        key = (p['model'], p['security_id'], p['origin'])
        candidates, origins = source[(p['origin'], p['security_id'])], ents[key]
        src = candidates[0] if len(candidates) == 1 else None
        ok = (len(paid[key]) == 1 and len(origins) == 1 and src is not None and
              p['date'] == src['scheduled_date'] and decimal_value(p['amount_usd']) == decimal_value(origins[0]['amount_usd']))
        result.append(dict(kind='payment', model=p['model'], date=p['date'], security_id=p['security_id'],
                           origin=p['origin'], source_signal=src['signal'] if src else '',
                           source_per_share=src['cash_per_share_usd'] if src else '',
                           scheduled_date=src['scheduled_date'] if src else '', saved_amount=p['amount_usd'],
                           implied_integer_multiple='', status='MATCH' if ok else 'STOP',
                           detail='модельная выплата не подтверждает зачисление брокера'))
        if not ok:
            add_issue(issues, 'выплата без соответствующего начисления или срока', 'STOP', 'pilot/nominal/full/events.csv',
                      'не подтвержден перенос права', 'сверить сохраненные начисление и выплату', day=p['date'], security=p['security_id'])
    for r in open_full:
        key = (r['model'], r['security_id'], r['origin'])
        candidates, origins = source[(r['origin'], r['security_id'])], ents[key]
        src = candidates[0] if len(candidates) == 1 else None
        ok = (len(opens[key]) == len(origins) == 1 and src is not None and r['scheduled_date'] == src['scheduled_date']
              and r['scheduled_date'] > SHORT_END and decimal_value(r['amount_usd']) == decimal_value(origins[0]['amount_usd']))
        result.append(dict(kind='open_right', model=r['model'], date=SHORT_END, security_id=r['security_id'], origin=r['origin'],
                           source_signal=src['signal'] if src else '', source_per_share=src['cash_per_share_usd'] if src else '',
                           scheduled_date=r['scheduled_date'], saved_amount=r['amount_usd'], implied_integer_multiple='',
                           status='MATCH' if ok else 'STOP', detail='остаток после короткого окна'))
        if not ok:
            add_issue(issues, 'открытое право не связано с начислением', 'STOP', 'pilot/nominal/full/open_rights.csv',
                      'не подтвержден остаток права', 'сверить сохраненные права', day=r['origin'], security=r['security_id'])
    def canonical(records, fields):
        return Counter(tuple(decimal_value(r[f]) if f == 'amount_usd' else r[f] for f in fields) for r in records)
    event_fields = ['model', 'date', 'security_id', 'type', 'origin', 'amount_usd']
    right_fields = ['model', 'security_id', 'origin', 'scheduled_date', 'amount_usd']
    expected_prefix = [r for r in full if r['date'] <= '2020-01-31']
    expected_open = []
    for e in ent:
        candidates = source[(e['origin'], e['security_id'])]
        if len(candidates) == 1 and candidates[0]['scheduled_date'] > '2020-01-31':
            expected_open.append(dict(model=e['model'], security_id=e['security_id'], origin=e['origin'],
                                      scheduled_date=candidates[0]['scheduled_date'], amount_usd=e['amount_usd']))
    prefix_ok = (canonical(prefix, event_fields) == canonical(expected_prefix, event_fields)
                 and canonical(open_prefix, right_fields) == canonical(expected_open, right_fields)
                 and canonical(plan_prefix, right_fields) == canonical(open_prefix, right_fields)
                 and canonical(plan_full, right_fields) == canonical(open_prefix, right_fields)
                 and all(r['signal'] == '2020-01-31' for r in plan_full + plan_prefix))
    if not prefix_ok:
        add_issue(issues, 'не совпали события или открытые права на 31.01', 'STOP', 'pilot/nominal/prefix',
                  'не подтвержден перенос на второй сигнал', 'сверить префикс и сохраненные права', day='2020-01-31')
    return result, prefix_ok


def main(root, output):
    output.mkdir(parents=True, exist_ok=False)
    issues = []
    versions, good = check_inputs(root, issues)
    write_csv(output / 'input_versions.csv', 'file expected_sha256 actual_sha256 status'.split(), versions)
    tables = {'events.csv': (EVENT_FIELDS, []), 'off_grid_events.csv': (EVENT_FIELDS, []),
              'splits.csv': (EVENT_FIELDS, []), 'repeated_events.csv': ('date security_id event_type signals source_rows'.split(), []),
              'coverage.csv': ('signal date security_id event_rows source_observation'.split(), []),
              'settlements.csv': (SETTLEMENT_FIELDS, []),
              'r21_check.csv': ('signal date security_id old_rows new_rows old_amount new_amount old_scheduled new_scheduled status'.split(), []),
              'r21_counts.csv': ('signal scope_end old_events new_events matched_events status'.split(), []),
              'short_linkage.csv': (LINK_FIELDS, [])}
    counts = {}
    required_grid = {f'{KIT}/{name}.csv' for name in ('kit', 'sources', 'windows', 'sessions', 'universe')}
    grid = None
    if required_grid <= good:
        try:
            grid = read_grid(root)
        except (ValueError, KeyError) as error:
            add_issue(issues, f'сетка: {error}', 'STOP', KIT, 'входы по ключам не строятся', 'восстановить проверенную сетку')
    if grid:
        win, ds, ids, keys = grid
        counts['grid_keys'] = len(keys)
        if EVENT_SOURCE in good:
            events, off_grid, repeated, coverage = build_events(root, win, ds, ids, keys, issues)
            tables['events.csv'] = (EVENT_FIELDS, events)
            tables['off_grid_events.csv'] = (EVENT_FIELDS, off_grid)
            tables['splits.csv'] = (EVENT_FIELDS, [r for r in events if r['event_type'] == 'splits'])
            tables['repeated_events.csv'] = (tables['repeated_events.csv'][0], repeated)
            tables['coverage.csv'] = (tables['coverage.csv'][0], coverage)
            if set(R21) <= good:
                checks, r21_counts = compare_r21(root, events, issues)
                tables['r21_check.csv'] = (tables['r21_check.csv'][0], checks)
                tables['r21_counts.csv'] = (tables['r21_counts.csv'][0], r21_counts)
            short_paths = {p for p in PINNED if '/pilot/nominal/' in p}
            if short_paths <= good:
                links, prefix_ok = link_short(root, events, issues)
                tables['short_linkage.csv'] = (LINK_FIELDS, links)
                counts['prefix_rights_match'] = prefix_ok
        if CAL_SOURCE in good:
            try:
                tables['settlements.csv'] = (SETTLEMENT_FIELDS, build_settlements(root, ds, issues))
            except (ValueError, KeyError) as error:
                add_issue(issues, f'календарь: {error}', 'STOP', CAL_SOURCE,
                          'расчетные даты не подтверждены', 'восстановить календарь и сессии')
    for name, (fields, data) in tables.items():
        write_csv(output / name, fields, data)
        counts[name.removesuffix('.csv')] = len(data)
    write_csv(output / 'issues.csv', ISSUE_FIELDS, issues)
    counts['issues'] = dict(sorted(Counter(r['status'] for r in issues).items()))
    summary = dict(source_revision=REVISION, python=sys.version.split()[0], pyarrow=pyarrow.__version__,
                   counts=counts, status='STOP' if any(r['status'] == 'STOP' for r in issues) else 'UNKNOWN')
    (output / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    out_files = sorted(p for p in output.iterdir() if p.is_file())
    write_csv(output / 'output_hashes.csv', ['file', 'sha256'],
              [dict(file=p.name, sha256=digest(p)) for p in out_files])
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True))


if __name__ == '__main__':
    if len(sys.argv) != 3:
        raise SystemExit('usage: run.py ROOT_DIR NEW_OUTPUT_DIR')
    main(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
