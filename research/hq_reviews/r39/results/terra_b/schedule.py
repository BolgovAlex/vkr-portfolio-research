"""Проверка закрепленных прав и условной календарной границы"""

import csv
import hashlib
import io
import json
from datetime import date
from fractions import Fraction
from pathlib import Path


BETWEEN = 'research/hq_reviews/r37/inputs/between.csv'
CALENDAR = 'research/hq_reviews/r36/results/terra_b/output/calendar.csv'
GAPS = 'research/hq_reviews/r36/results/terra_b/output/gaps.csv'
BASE = 'research/hq_reviews/r34/inputs/'
INPUT_PINS = {
    BETWEEN: '4e1de28844a2e22b70d7ed797a6629ee29b5dba9f94658625aa81cecf1f19e90',
    CALENDAR: 'b6cf00281df0354c32a3c1c25516d96889f19e8b7e2ac9a2b317c79906c44f01',
    GAPS: '4a8499f463abdb7e429bc02ecc37ac5cf4198774e931636f31c7556692e8db37',
    BASE + 'H.account.json': '8d6ed34e8b09268acf41f897fa61d5d52021b805aa0ef90b52ebb54199ba5dad',
    BASE + 'H.queue.json': '8f3c836eb90d93e39a5a650358f34fb7432edbf04425ecc344fe8b8b8cbd056b',
    BASE + 'B.account.json': '2dc4f29b4089a35e1268fbcb22158ad3d94dfd6d5fab42d30cf6cdde9c1ff20c',
    BASE + 'B.queue.json': 'ac12524895d105cbb3679390d0743ece29fac94df4675c2e39229eb165339f70',
    BASE + 'M.account.json': '38b0c0113011d02738126b88d04058cefa4a1d65776e5c22239fa79dc1039a75',
    BASE + 'M.queue.json': '92e0aaa77940e2a012e32e9b0ce6e11b493c23a0d4ff87d11286d6a0477f982c',
}
MODELS = ('H', 'B', 'M')
OUTPUT_FIELDS = ('model', 'security_id', 'origin', 'planned_date', 'session',
                 'claim_usd', 'actual_credit', 'actual_available')
CALENDAR_FIELDS = ('security_id', 'origin', 'planned_date', 'previous_session',
                   'next_session', 'future_rights', 'future_amount_usd')
FE = ('CUSIP.337932107', '2020-02-06')
EVENTS = {
    FE: ('FE', '2020-03-01', '2020-02-28', '2020-03-02', 'MATCH'),
    ('CUSIP.25746U109', '2020-06-04'): ('D', '2020-06-20', '2020-06-19', '2020-06-22', 'NOT_FOUND_IN_D20'),
    ('CUSIP.25746U109', '2020-09-03'): ('D', '2020-09-20', '2020-09-18', '2020-09-21', 'NOT_FOUND_IN_D20'),
    ('CUSIP.25746U109', '2020-12-03'): ('D', '2020-12-20', '2020-12-18', '2020-12-21', 'MATCH'),
}


class ScheduleRefusal(ValueError):
    """Статус отказа и причина без частичного результата"""

    def __init__(self, status, reason):
        super().__init__(f'{status}: {reason}')
        self.status = status
        self.reason = reason


def require(condition, reason):
    if not condition:
        raise ScheduleRefusal('STOP', reason)


def _object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, 'duplicate_json_key:' + key)
        result[key] = value
    return result


def _csv(raw):
    reader = csv.DictReader(io.StringIO(raw.decode('utf-8'), newline=''))
    require(reader.fieldnames is not None and len(set(reader.fieldnames)) == len(reader.fieldnames), 'invalid_csv_header')
    rows = list(reader)
    require(all(None not in row and None not in row.values() for row in rows), 'invalid_csv_row')
    return rows


def load_inputs(root):
    """Проверить байты всех девяти файлов до чтения содержимого"""
    root = Path(root)
    blobs = {}
    for path, digest in INPUT_PINS.items():
        try:
            raw = (root / path).read_bytes()
        except OSError as error:
            raise ScheduleRefusal('UNKNOWN', 'input_unavailable:' + path) from error
        require(hashlib.sha256(raw).hexdigest() == digest, 'input_hash_mismatch:' + path)
        blobs[path] = raw
    try:
        between, calendar, gaps = (_csv(blobs[path]) for path in (BETWEEN, CALENDAR, GAPS))
        accounts = {m: json.loads(blobs[BASE + m + '.account.json'], object_pairs_hook=_object) for m in MODELS}
        queues = {m: json.loads(blobs[BASE + m + '.queue.json'], object_pairs_hook=_object) for m in MODELS}
    except (UnicodeError, ValueError, TypeError) as error:
        if isinstance(error, ScheduleRefusal):
            raise
        raise ScheduleRefusal('STOP', 'invalid_input_format') from error
    return between, calendar, gaps, accounts, queues


def _index(rows, label, expected):
    result = {}
    for row in rows:
        key = (row['security_id'], row['origin'])
        require(key in expected and key not in result, label + ':duplicate_or_unknown_key')
        result[key] = row
    require(set(result) == set(expected), label + ':missing_key')
    return result


def _money(value):
    require(isinstance(value, str) and value != '', 'invalid_money')
    result = Fraction(value)
    require(result >= 0, 'negative_money')
    return result


def _account_rights(rows, model):
    result = {}
    for row in rows:
        key = (row['security_id'], row['origin'])
        require(key not in result, 'duplicate_account_right:' + model)
        result[key] = (row['planned'], _money(row['amount']))
    return result


def _queue_rights(rows, model):
    result = {}
    seen = set()
    for row in rows:
        key = (row['security_id'], row['origin'])
        require(key not in seen, 'duplicate_queue_right:' + model)
        seen.add(key)
        if row['status'] != 'OPEN':
            continue
        require(row['model'] == model, 'queue_right_model:' + model)
        result[key] = row
    return result


def _event_signature(entries, model):
    require(isinstance(entries, list), 'invalid_signature:' + model)
    result = {}
    for entry in entries:
        require(isinstance(entry, list) and len(entry) == 2 and isinstance(entry[0], str),
                'invalid_signature_entry:' + model)
        key, value = entry
        require(key not in result, 'duplicate_signature_key:' + model)
        result[key] = value
    return result


def _unknown_gap_actuals(row, label):
    fields = ('d20_issuer_paid_date', 'd20_issuer_paid_source', 'd20_account_credit_date_time',
              'd20_account_credit_scope', 'd20_account_credit_source', 'd20_available_date_time',
              'd20_available_amount', 'd20_available_currency', 'actual_account_credit',
              'actual_cash_available')
    require(all(row[field] == 'UNKNOWN' for field in fields), 'gap_actual_not_unknown:' + label)


def _assemble(between_rows, calendar_rows, gap_rows, accounts, queues):
    between = _index(between_rows, 'between', EVENTS)
    calendar = _index([r for r in calendar_rows if r['calendar_class'] == 'BETWEEN_SESSIONS'
                       or (r['security_id'], r['origin']) in EVENTS], 'calendar', EVENTS)
    for row in gap_rows:
        key = (row['security_id'], row['origin'])
        if key in EVENTS:
            allowed = ('BETWEEN_EVENT', 'OPEN_RIGHT') if key == FE else ('BETWEEN_EVENT',)
            require(row['record_type'] in allowed, 'unexpected_event_gap_type:' + key[1])
    gaps = _index([r for r in gap_rows if r['record_type'] == 'BETWEEN_EVENT'], 'gaps', EVENTS)
    for key, (symbol, plan, previous, following, d20) in EVENTS.items():
        b, c, g = between[key], calendar[key], gaps[key]
        for row in (b, c, g):
            require((row['symbol'], row['planned_date'], row['previous_session'], row['next_session']) ==
                    (symbol, plan, previous, following), 'event_calendar_mismatch:' + key[1])
        require(date.fromisoformat(plan).isoweekday() == int(b['weekday']) and previous < plan < following,
                'event_session_order:' + key[1])
        require(b['D20'] == g['d20_match'] == d20, 'event_source_match:' + key[1])
        require((b['issuer_day'], b['account_credit'], b['cash_available'], c['actual_payment'],
                 c['cash_available']) == ('UNKNOWN',) * 5, 'event_actual_not_unknown:' + key[1])
        _unknown_gap_actuals(g, key[1])
        require((c['event_type'], c['source_status'], c['source_usability'], c['calendar_class']) ==
                ('dividends', 'cash_amount_and_payable_supported', 'CONDITIONAL', 'BETWEEN_SESSIONS'),
                'event_source_status:' + key[1])
        for field in ('signal', 'event_type', 'source_status', 'source_usability', 'cash_per_share_usd', 'calendar_class'):
            require(c[field] == g[field], 'event_gap_mismatch:' + key[1] + ':' + field)
        if key != FE:
            require(all(b[m] == 'UNKNOWN' for m in MODELS), 'future_amount_known:' + key[1])
            require(g['open_28feb_models'] == 'NO_MATCH_IN_PRIOR', 'future_right_status:' + key[1])
        else:
            require((g['open_28feb_models'], g['d20_plan_comparison'], g['d20_rate_comparison'],
                     g['d20_planned_date'], g['d20_gross_per_share']) ==
                    ('H|B|M', 'MATCH', 'MATCH', plan, c['cash_per_share_usd']), 'fe_gap_evidence')

    require(set(accounts) == set(MODELS) and set(queues) == set(MODELS), 'model_coverage')
    fe_gaps = [r for r in gap_rows if r['record_type'] == 'OPEN_RIGHT'
               and (r['security_id'], r['origin']) == FE]
    gap_by_model = {}
    for row in fe_gaps:
        model = row['model']
        require(model in MODELS and model not in gap_by_model, 'duplicate_or_invalid_fe_gap')
        gap_by_model[model] = row
    require(set(gap_by_model) == set(MODELS), 'missing_fe_gap')
    output = []
    first_signature = None
    for model in MODELS:
        account, queue = accounts[model], queues[model]
        ledger = queue['ledger_state']
        require((account['model'], account['as_of'], account['complete'], account['mode']) ==
                (model, '2020-02-28', True, 'first_open_strictly_after'), 'account_context:' + model)
        require((queue['model'], queue['asof'], queue['queue_complete'], queue['scope'],
                 ledger['last_closed_date'], ledger['active_date'], ledger['rights_complete']) ==
                (model, '2020-02-28', True, 'ARCHIVE', '2020-02-28', '', True), 'queue_context:' + model)
        ar = _account_rights(account['rights'], model)
        qr = _queue_rights(ledger['rights'], model)
        require(len(ar) == 6 and set(ar) == set(qr) and FE in ar, 'complete_rights_mismatch:' + model)
        require(FE not in {tuple(k) for k in account['paid_rights']}, 'already_paid:' + model)
        for key in ar:
            q = qr[key]
            require(ar[key] == (q['scheduled_date'], _money(q['amount_usd'])), 'account_queue_mismatch:' + model)
        q, g, b = qr[FE], gap_by_model[model], between[FE]
        _unknown_gap_actuals(g, model)
        signature = _event_signature(q['source_signature'], model)
        if first_signature is None:
            first_signature = signature
        else:
            require(signature == first_signature, 'fe_signature_book_mismatch:' + model)
        require((signature['security_id'], signature['origin'], signature['event_type'], signature['unit'],
                 signature['scheduled_date'], signature['source_symbol'], signature['source_status'],
                 signature['admission'], signature['basis_failure'], signature['cash_failure']) ==
                (q['security_id'], q['origin'], calendar[FE]['event_type'], 'USD_PER_SHARE',
                 q['scheduled_date'], calendar[FE]['symbol'], calendar[FE]['source_status'],
                 'SOURCE_CONDITIONAL', False, False), 'fe_signature_mismatch:' + model)
        require(_money(signature['per_share_usd']) == _money(signature['raw_cash_usd']) ==
                _money(q['per_share_usd']) and _money(signature['raw_split_ratio']) == 1,
                'fe_signature_rate_mismatch:' + model)
        for field in ('signal', 'symbol', 'event_type', 'source_status', 'source_usability',
                      'cash_per_share_usd', 'planned_date', 'calendar_class', 'previous_session', 'next_session'):
            require(g[field] == calendar[FE][field], 'fe_gap_event_mismatch:' + model + ':' + field)
        require((q['scheduled_date'], q['status'], q['actual_credit'], q['cash_available'], q['paid_date']) ==
                ('2020-03-01', 'OPEN', 'UNKNOWN', 'UNKNOWN', ''), 'fe_queue_context:' + model)
        require((g['symbol'], g['planned_date'], g['previous_session'], g['next_session'],
                 g['prior_open_status'], g['book_reachability'], g['book_stop_reason'], g['d20_match'],
                 g['d20_plan_comparison'], g['d20_rate_comparison'], g['d20_planned_date'],
                 g['d20_gross_per_share'], g['d20_issuer_paid_date'], g['d20_account_credit_date_time'],
                 g['d20_available_date_time'], g['actual_account_credit'], g['actual_cash_available']) ==
                ('FE', '2020-03-01', '2020-02-28', '2020-03-02', 'OPEN', 'STOP_2020_03_02',
                 'overdue_open_right', 'MATCH', 'MATCH', 'MATCH', '2020-03-01', '0.39',
                 'UNKNOWN', 'UNKNOWN', 'UNKNOWN', 'UNKNOWN', 'UNKNOWN'), 'fe_gap_context:' + model)
        amount = _money(q['amount_usd'])
        require(amount == _money(g['open_amount_usd']) == _money(b[model]), 'fe_amount_mismatch:' + model)
        qty = q['quantity_before']
        require(type(qty) is int and qty >= 0 and str(qty) == g['open_quantity'], 'fe_quantity_mismatch:' + model)
        require(_money(q['per_share_usd']) == _money(calendar[FE]['cash_per_share_usd']) and
                amount == qty * _money(q['per_share_usd']), 'fe_rate_mismatch:' + model)
        require(isinstance(q['lots'], list) and sum(lot['quantity'] for lot in q['lots']) == qty and
                sum((_money(lot['amount_usd']) for lot in q['lots']), Fraction()) == amount, 'fe_lots_mismatch:' + model)
        output.append(dict(zip(OUTPUT_FIELDS, (model, FE[0], FE[1], '2020-03-01', '2020-03-02',
                                              q['amount_usd'], 'UNKNOWN', 'UNKNOWN'))))
    result_calendar = [dict(zip(CALENDAR_FIELDS, (key[0], key[1], *EVENTS[key][1:4], 'UNKNOWN', 'UNKNOWN')))
                       for key in EVENTS if key != FE]
    return {'schedule': output, 'calendar': result_calendar}


def assemble(between_rows, calendar_rows, gap_rows, accounts, queues):
    """Сверить структуры в памяти, не изменяя их"""
    try:
        return _assemble(between_rows, calendar_rows, gap_rows, accounts, queues)
    except ScheduleRefusal:
        raise
    except (KeyError, TypeError, ValueError, ArithmeticError, OverflowError) as error:
        raise ScheduleRefusal('STOP', 'invalid_input_structure') from error


def compute(root):
    """Вернуть полный график и проверенные версии или явный отказ"""
    result = assemble(*load_inputs(root))
    result['input_versions'] = [{'path': path, 'sha256': digest} for path, digest in INPUT_PINS.items()]
    return result
