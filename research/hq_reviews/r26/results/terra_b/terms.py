"""Проверка полей 13 кандидатов по сохраненным источникам"""

import csv
from datetime import datetime
from decimal import Decimal

import pyarrow.parquet as pq


BASE = 'research/hq_reviews/r26'
R25 = 'research/hq_reviews/r25'
SOURCE_PATHS = {
    'correction': 'research/s04_close_acceptance/dividend_corrections.parquet',
    'continuity': 'research/s04_cash_continuity/cash_overlay.csv',
    'r3': 'research/s04_evidence_r3/cash/cash_overlay.csv',
    'previous': 'research/s04_close_acceptance/dividend_terms.csv',
    'd20': 'research/individual_d20/dividend_register.csv',
}
FIELDS = ('signal date security_id symbol unit candidate_date alternative_date date_status date_evidence '
          'amount_usd amount_status scheduled_date scheduled_status source source_path source_sha256 '
          'source_grade source_evidence previous_date previous_evidence previous_source_sha256 '
          'd20_match d20_evidence d20_source_sha256 original_status original_cash_failure '
          'book_admission account_credit cash_available').split()


def read(path):
    with path.open(encoding='utf-8', newline='') as handle:
        return list(csv.DictReader(handle))


def filtered(path, date_field):
    with path.open(encoding='utf-8', newline='') as handle:
        for row in csv.DictReader(handle):
            if '2020-01-01' <= row[date_field] <= '2020-12-30':
                yield row


def unique(rows, key):
    result = {}
    for row in rows:
        k = key(row)
        if k in result:
            raise ValueError(f'повтор исходного ключа {k}')
        result[k] = row
    return result


def decimal(value):
    amount = Decimal(str(value))
    if not amount.is_finite() or amount < 0:
        raise ValueError('неверная денежная сумма')
    return amount


def compile_terms(root, hashes):
    candidates = read(root / f'{BASE}/inputs/candidates.csv')
    gaps = [r for r in read(root / f'{BASE}/inputs/gaps.csv') if r['reason'] == 'CASH_FAILURE']
    key = lambda r: (r['signal'], r['date'], r['security_id'])
    candidates_by_key = unique(candidates, key)
    gap_by_key = unique(gaps, key)
    if len(candidates) != 13 or set(candidates_by_key) != set(gap_by_key):
        raise ValueError('13 денежных флагов и кандидаты не совпали')
    raw_events = unique(read(root / f'{R25}/results/terra_b/final/events.csv'), key)
    candidate_ids = sorted({r['security_id'] for r in candidates})
    raw_corrections = pq.read_table(root / SOURCE_PATHS['correction'], filters=[
        ('signal_date', '>=', datetime(2019, 12, 31)), ('signal_date', '<=', datetime(2020, 11, 30)),
        ('date', '>', datetime(2019, 12, 31)), ('date', '<=', datetime(2020, 12, 30)),
        ('security_id', 'in', candidate_ids),
    ]).to_pylist()
    correction_key = lambda r: (r['signal_date'].date().isoformat(), r['date'].date().isoformat(), r['security_id'])
    corrections = unique((r for r in raw_corrections if correction_key(r) in candidates_by_key), correction_key)
    continuity = unique((r for r in filtered(root / SOURCE_PATHS['continuity'], 'date')
                         if r['security_id'] in candidate_ids), lambda r: (r['date'], r['security_id']))
    r3 = unique((r for r in filtered(root / SOURCE_PATHS['r3'], 'date')
                 if r['security_id'] in candidate_ids), lambda r: (r['date'], r['security_id']))
    d20 = unique((r for r in filtered(root / SOURCE_PATHS['d20'], 'ex_date')
                  if r['security_id'] in candidate_ids), lambda r: (r['ex_date'], r['security_id']))
    previous = [r for r in filtered(root / SOURCE_PATHS['previous'], 'event_date')
                if r['event_type'] == 'dividends' and r['source_symbol'] in {c['symbol'] for c in candidates}]
    result, issues = [], []
    for c in candidates:
        k, sid, signal, event_date = key(c), c['security_id'], c['signal'], c['date']
        output = {name: '' for name in FIELDS}
        output.update(signal=signal, date=event_date, security_id=sid, symbol=c['symbol'], unit='USD_PER_SHARE_AT_EX',
                      candidate_date=event_date, alternative_date='', amount_usd=c['amount_usd'],
                      scheduled_date=c['scheduled_date'], source=c['source'], original_status='STOP',
                      original_cash_failure='True', book_admission='STOP_PENDING_ADMISSION',
                      account_credit='UNKNOWN', cash_available='UNKNOWN')
        try:
            raw = raw_events[k]
            if raw['event_type'] != 'dividends' or raw['cash_failure'] != 'True' or raw['basis_failure'] != 'False' or raw['usability'] != 'STOP':
                raise ValueError('исходный флаг R25 не совпал')
            name, value, due, grade, evidence = c['source'], None, None, '', ''
            if name == 'correction':
                r = corrections[k]
                if (r['source_symbol'] != c['symbol'] or r['v1_security_id'] != raw['v1_security_id'] or
                    r['event_type'] != 'dividends' or r['basis_failure'] is not False or r['cash_failure'] is not False):
                    raise ValueError('поправка не совпала по выпуску или флагам')
                value, due = str(r['cash_usd']), r['payable_on'].date().isoformat()
                grade, evidence = str(r['cash_source_grade']), str(r['event_evidence'] or '')
            elif name in ('continuity', 'r3'):
                r = (continuity if name == 'continuity' else r3)[(event_date, sid)]
                if r['symbol'] != c['symbol']:
                    raise ValueError('датированная поправка не совпала по тикеру')
                value, due, grade, evidence = r['amount_usd'], r['pay_date'], r['evidence_grade'], r['source_url']
            else:
                raise ValueError('неизвестный источник кандидата')
            if decimal(value) != decimal(c['amount_usd']) or due != c['scheduled_date'] or due < event_date:
                raise ValueError('сумма или срок расходятся с источником')
            output.update(source_path=SOURCE_PATHS[name], source_sha256=hashes[SOURCE_PATHS[name]],
                          source_grade=grade, source_evidence=evidence,
                          amount_status='SOURCE_REPORTED_CANDIDATE', scheduled_status='SOURCE_REPORTED_CANDIDATE')
            old = [r for r in previous if r['source_symbol'] == c['symbol'] and r['pay_date'] == due and
                   decimal(r['amount_or_ratio']) == decimal(value)]
            if len(old) > 1:
                raise ValueError('несколько прежних сроков для одной суммы')
            if old:
                output.update(previous_date=old[0]['event_date'], previous_evidence=old[0]['evidence_scope'],
                              previous_source_sha256=hashes[SOURCE_PATHS['previous']])
            if output['previous_date'] != c['previous_date']:
                raise ValueError('предыдущая дата расходится с кандидатом')
            d20row = d20.get((event_date, sid))
            if d20row:
                if d20row['symbol'] != c['symbol'] or d20row['currency'] != 'USD' or decimal(d20row['gross_per_historical_share']) != decimal(value) or d20row['scheduled_pay_date'] != due:
                    raise ValueError('сумма или срок D20 не совпали')
                output.update(d20_match='1', d20_evidence=d20row['ex_scope'], d20_source_sha256=hashes[SOURCE_PATHS['d20']])
            else:
                output['d20_match'] = '0'
            if output['d20_match'] != c['d20_match']:
                raise ValueError('признак контроля D20 не совпал')
            scope = output['previous_evidence'].lower()
            if c['symbol'] == 'T':
                if not old or 'inferred' not in scope:
                    raise ValueError('нет ограничения по выведенной дате T')
                if output['previous_date'] != event_date:
                    output.update(date_status='UNKNOWN_CONFLICT', alternative_date=output['previous_date'],
                                  date_evidence='разные сохраненные даты, США не подтверждена')
                else:
                    output.update(date_status='UNKNOWN_INFERRED', date_evidence=output['previous_evidence'])
            elif name == 'continuity':
                if grade != 'issuer_explicit_dates_and_reconciled_nominal':
                    raise ValueError('нет признака явно указанной даты')
                output.update(date_status='SOURCE_REPORTED_EXPLICIT', date_evidence=grade)
            elif c['symbol'] == 'MRK':
                if not old or 'explicit ex-date' not in scope or output['previous_date'] != event_date:
                    raise ValueError('нет прежней явной даты MRK')
                output.update(date_status='SOURCE_REPORTED_EXPLICIT', date_evidence=output['previous_evidence'])
            else:
                raise ValueError('дата не получила отдельного решения')
        except (KeyError, ValueError, TypeError, ArithmeticError, AttributeError) as error:
            output.update(date_status='STOP', amount_status=output['amount_status'] or 'STOP',
                          scheduled_status=output['scheduled_status'] or 'STOP')
            issues.append(dict(signal=signal, date=event_date, security_id=sid, status='STOP',
                               reason=f'несогласованные условия: {error}',
                               impact='нельзя допустить зависимое событие', unblock='сверить закрепленные источники'))
        issues.append(dict(signal=signal, date=event_date, security_id=sid, status='STOP',
                           reason='исходный денежный флаг не снят',
                           impact='кандидат нельзя автоматически применить к книге', unblock='отдельный допуск штаба после проверки условий и права'))
        if output['date_status'].startswith('UNKNOWN'):
            issues.append(dict(signal=signal, date=event_date, security_id=sid, status='UNKNOWN',
                               reason='дата права выведена или имеет конфликт',
                               impact='день и размер права могут измениться', unblock='подтвердить дату США на разрешенном источнике'))
        issues.append(dict(signal=signal, date=event_date, security_id=sid, status='UNKNOWN',
                           reason='зачисление и расходуемость исследуемого счета неизвестны',
                           impact='плановый срок не подтверждает свободные деньги', unblock='выписка и правила исследуемого счета'))
        result.append(output)
    return result, issues
