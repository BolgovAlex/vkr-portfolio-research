"""Сообщения о плане FE, привязанные к версиям трех исходных счетов"""

import hashlib
import json
import sys
import types
from fractions import Fraction
from pathlib import Path


SCHEDULE = 'research/hq_reviews/r39/results/terra_b/output/schedule.csv'
FE_CHECK = 'research/hq_reviews/r40/inputs/fe.csv'
BETWEEN = 'research/hq_reviews/r37/inputs/between.csv'
NEXT = 'research/hq_reviews/r34/inputs/next.csv'
LEGACY = 'research/hq_reviews/r39/results/terra_b/schedule.py'
BASE = 'research/hq_reviews/r34/inputs/'
PINS = {
    SCHEDULE: '4e1e86dc674c1a8ccec74b2546f7759146345515727b89686eec6ed1ecfb400f',
    FE_CHECK: '059ed5eeb984927ea0eeceacfd200d9e259443727f3c1fa8d25a41fec835de26',
    BETWEEN: '4e1de28844a2e22b70d7ed797a6629ee29b5dba9f94658625aa81cecf1f19e90',
    NEXT: 'aa0a4d9894d7a4e08de7c3f1efcc23fdf9c43482d6097e83c335789fbeed30db',
    LEGACY: 'cf429061e7ef998cbd7a0523dcafe76c46a1c9c1101522360d946ea059dd0321',
    BASE + 'H.account.json': '8d6ed34e8b09268acf41f897fa61d5d52021b805aa0ef90b52ebb54199ba5dad',
    BASE + 'H.queue.json': '8f3c836eb90d93e39a5a650358f34fb7432edbf04425ecc344fe8b8b8cbd056b',
    BASE + 'B.account.json': '2dc4f29b4089a35e1268fbcb22158ad3d94dfd6d5fab42d30cf6cdde9c1ff20c',
    BASE + 'B.queue.json': 'ac12524895d105cbb3679390d0743ece29fac94df4675c2e39229eb165339f70',
    BASE + 'M.account.json': '38b0c0113011d02738126b88d04058cefa4a1d65776e5c22239fa79dc1039a75',
    BASE + 'M.queue.json': '92e0aaa77940e2a012e32e9b0ce6e11b493c23a0d4ff87d11286d6a0477f982c',
}
MODELS = ('H', 'B', 'M')
FE = ('CUSIP.337932107', '2020-02-06')
SIGNAL, PLAN, SESSION = '2020-02-28', '2020-03-01', '2020-03-02'
NOTICE_FIELDS = ('model', 'security_id', 'origin', 'planned_date', 'session', 'claim_usd',
                 'account_sha256', 'queue_sha256', 'actual_credit', 'actual_available')
SCHEDULE_FIELDS = ('model', 'security_id', 'origin', 'planned_date', 'session', 'claim_usd',
                   'actual_credit', 'actual_available')


class NoticeRefusal(ValueError):
    """Явный отказ без частичного пакета"""

    def __init__(self, status, reason):
        super().__init__(f'{status}: {reason}')
        self.status, self.reason = status, reason


def require(condition, reason):
    if not condition:
        raise NoticeRefusal('STOP', reason)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def snapshot_digest(account):
    payload = {key: value for key, value in account.items() if key != 'sha256'}
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    return digest(raw)


def _legacy(raw, path):
    module = types.ModuleType('r40_terra_b_r39_schedule')
    module.__file__ = str(path)
    sys.modules[module.__name__] = module
    exec(compile(raw, str(path), 'exec'), module.__dict__)
    return module


def _fe_csv(raw, legacy):
    """Разобрать только строку нужного события после проверки полного хеша"""
    header_end = raw.find(b'\n')
    require(header_end >= 0, 'between:missing_header')
    security = FE[0].encode('ascii')
    origin = FE[1].encode('ascii')
    position, matches = header_end + 1, []
    while True:
        hit = raw.find(security, position)
        if hit < 0:
            break
        begin = raw.rfind(b'\n', 0, hit) + 1
        end = raw.find(b'\n', hit)
        if end < 0:
            end = len(raw)
        if raw.find(origin, begin, end) >= 0:
            matches.append((begin, end))
        position = end + 1
    require(len(matches) == 1, 'between:missing_or_duplicate_fe')
    begin, end = matches[0]
    rows = legacy._csv(raw[:header_end + 1] + raw[begin:end] + b'\n')
    require(len(rows) == 1 and (rows[0]['security_id'], rows[0]['origin']) == FE,
            'between:identity')
    return rows


def load_snapshot(root):
    """Прочитать только закрепленные входы, проверить полные байты"""
    root = Path(root)
    blobs = {}
    for path, sha in PINS.items():
        try:
            raw = (root / path).read_bytes()
        except OSError as error:
            raise NoticeRefusal('UNKNOWN', 'input_unavailable:' + path) from error
        require(digest(raw) == sha, 'input_hash_mismatch:' + path)
        blobs[path] = raw
    try:
        old = _legacy(blobs[LEGACY], root / LEGACY)
        fe_between = _fe_csv(blobs[BETWEEN], old)
        return {
            'schedule': old._csv(blobs[SCHEDULE]),
            'fe_check': old._csv(blobs[FE_CHECK]),
            'between': fe_between,
            'next': old._csv(blobs[NEXT]),
            'accounts': {m: blobs[BASE + m + '.account.json'] for m in MODELS},
            'queues': {m: blobs[BASE + m + '.queue.json'] for m in MODELS},
            'legacy': old,
        }
    except NoticeRefusal:
        raise
    except (ValueError, KeyError, TypeError, UnicodeError) as error:
        raise NoticeRefusal('STOP', 'invalid_input_format') from error


def _unique(rows, fields, label):
    result = {}
    for row in rows:
        require(isinstance(row, dict), label + ':invalid_row')
        key = tuple(row[name] for name in fields)
        require(key not in result, label + ':duplicate_key')
        result[key] = row
    return result


def _json_object(raw, legacy):
    require(isinstance(raw, bytes), 'state_not_bytes')
    return json.loads(raw, object_pairs_hook=legacy._object)


def _same_number(value, expected, label):
    require(isinstance(value, str) and value != '', label + ':invalid_number')
    require(Fraction(value) == expected, label + ':mismatch')


def _check_fe_result(row, model, mode, amount, total, cash):
    require((row['model'], row['mode']) == (model, mode), 'fe_key:' + model)
    _same_number(row['claim_usd'], amount, 'fe_claim:' + model)
    _same_number(row['rights_before_usd'], total, 'fe_rights_before:' + model)
    _same_number(row['cash_before_usd'], cash, 'fe_cash_before:' + model)
    if mode == 'STRICT':
        require(row['status'] == 'STOP', 'fe_strict_status:' + model)
        for field in ('rights_after_usd', 'cash_after_usd', 'spendable_delta_today_usd',
                      'spendable_delta_next_usd', 'nav_delta_usd'):
            require(row[field] == 'UNKNOWN', 'fe_strict_unknown:' + model)
        return
    require(row['status'] == 'CONDITIONAL', 'fe_conditional_status:' + model)
    close = mode == 'PLAN_CLOSE'
    expected = {'rights_after_usd': total - amount if close else total,
                'cash_after_usd': cash + amount if close else cash,
                'spendable_delta_today_usd': Fraction(0),
                'spendable_delta_next_usd': amount if close else Fraction(0),
                'nav_delta_usd': Fraction(0)}
    for field, value in expected.items():
        _same_number(row[field], value, 'fe_' + field + ':' + model)


def _assemble(snapshot):
    old = snapshot['legacy']
    schedules = _unique(snapshot['schedule'], ('model',), 'schedule')
    next_rows = _unique(snapshot['next'], ('model',), 'next')
    fe_rows = _unique(snapshot['fe_check'], ('model', 'mode'), 'fe_check')
    require(set(schedules) == {(m,) for m in MODELS}, 'schedule:model_coverage')
    require(set(next_rows) == {(m,) for m in MODELS}, 'next:model_coverage')
    require(set(fe_rows) == {(m, mode) for m in MODELS for mode in ('STRICT', 'KEEP', 'PLAN_CLOSE')},
            'fe_check:coverage')
    require(len(snapshot['between']) == 1, 'between:missing_or_duplicate_fe')
    b = snapshot['between'][0]
    require((b['symbol'], b['security_id'], b['origin'], b['planned_date'], b['weekday'],
             b['previous_session'], b['next_session'], b['D20'], b['issuer_day'],
             b['account_credit'], b['cash_available']) ==
            ('FE', *FE, PLAN, '7', SIGNAL, SESSION, 'MATCH', 'UNKNOWN', 'UNKNOWN', 'UNKNOWN'),
            'between:identity_or_status')
    require(set(snapshot['accounts']) == set(MODELS) and set(snapshot['queues']) == set(MODELS),
            'state:model_coverage')
    notices = []
    signature0 = None
    for model in MODELS:
        row, nxt = schedules[(model,)], next_rows[(model,)]
        require(set(row) == set(SCHEDULE_FIELDS) and all(isinstance(v, str) for v in row.values()),
                'schedule:fields:' + model)
        require((row['model'], row['security_id'], row['origin'], row['planned_date'], row['session'],
                 row['actual_credit'], row['actual_available']) ==
                (model, *FE, PLAN, SESSION, 'UNKNOWN', 'UNKNOWN'), 'schedule:identity_or_status:' + model)
        require((nxt['model'], nxt['signal'], nxt['binding'], nxt['authorization'], nxt['searches']) ==
                (model, SIGNAL, 'PASS', 'NOT_GRANTED', '0'), 'next:context:' + model)
        account_raw, queue_raw = snapshot['accounts'][model], snapshot['queues'][model]
        account, queue = _json_object(account_raw, old), _json_object(queue_raw, old)
        require((nxt['account_sha256'], nxt['queue_sha256']) == (digest(account_raw), digest(queue_raw)),
                'state:byte_version:' + model)
        require(account['sha256'] == nxt['snapshot_sha256'] == snapshot_digest(account),
                'account:snapshot_version:' + model)
        require((account['model'], account['as_of'], account['complete'], account['mode']) ==
                (model, SIGNAL, True, 'first_open_strictly_after'), 'account:context:' + model)
        ledger = queue['ledger_state']
        require((queue['model'], queue['asof'], queue['queue_complete'], queue['scope'],
                 ledger['last_closed_date'], ledger['active_date'], ledger['rights_complete']) ==
                (model, SIGNAL, True, 'ARCHIVE', SIGNAL, '', True), 'queue:context:' + model)
        ar = old._account_rights(account['rights'], model)
        qr = old._queue_rights(ledger['rights'], model)
        require(len(ar) == 6 and set(ar) == set(qr) and FE in ar, 'rights:coverage:' + model)
        require(FE not in {tuple(key) for key in account['paid_rights']}, 'rights:already_paid:' + model)
        for key in ar:
            require(ar[key] == (qr[key]['scheduled_date'], old._money(qr[key]['amount_usd'])),
                    'rights:account_queue:' + model)
        q = qr[FE]
        require((q['security_id'], q['origin'], q['model'], q['scheduled_date'], q['status'],
                 q['paid_date'], q['actual_credit'], q['cash_available']) ==
                (*FE, model, PLAN, 'OPEN', '', 'UNKNOWN', 'UNKNOWN'), 'rights:fe_status:' + model)
        amount = old._money(q['amount_usd'])
        _same_number(row['claim_usd'], amount, 'schedule:claim:' + model)
        _same_number(b[model], amount, 'between:claim:' + model)
        signature = old._event_signature(q['source_signature'], model)
        if signature0 is None:
            signature0 = signature
        else:
            require(signature == signature0, 'signature:book_mismatch:' + model)
        require((signature['security_id'], signature['origin'], signature['event_type'], signature['unit'],
                 signature['scheduled_date'], signature['source_symbol'], signature['source_status'],
                 signature['admission'], signature['basis_failure'], signature['cash_failure']) ==
                (*FE, 'dividends', 'USD_PER_SHARE', PLAN, 'FE', 'cash_amount_and_payable_supported',
                 'SOURCE_CONDITIONAL', False, False), 'signature:identity:' + model)
        require(old._money(signature['per_share_usd']) == old._money(signature['raw_cash_usd']) ==
                old._money(q['per_share_usd']) == Fraction(39, 100) and
                old._money(signature['raw_split_ratio']) == 1, 'signature:rate:' + model)
        qty = q['quantity_before']
        require(type(qty) is int and qty >= 0 and amount == qty * Fraction(39, 100), 'rights:quantity:' + model)
        require(isinstance(q['lots'], list) and sum(x['quantity'] for x in q['lots']) == qty and
                sum((old._money(x['amount_usd']) for x in q['lots']), Fraction()) == amount,
                'rights:lots:' + model)
        total = sum((amount0 for _, amount0 in ar.values()), Fraction())
        cash = old._money(account['cash'])
        for mode in ('STRICT', 'KEEP', 'PLAN_CLOSE'):
            _check_fe_result(fe_rows[(model, mode)], model, mode, amount, total, cash)
        notices.append(dict(zip(NOTICE_FIELDS, (model, *FE, PLAN, SESSION, row['claim_usd'],
                                               digest(account_raw), digest(queue_raw), 'UNKNOWN', 'UNKNOWN'))))
    return notices


def assemble(snapshot):
    """Проверить привязку к состояниям и вернуть полный план в памяти"""
    try:
        return _assemble(snapshot)
    except NoticeRefusal:
        raise
    except (ValueError, KeyError, TypeError, ArithmeticError, OverflowError) as error:
        raise NoticeRefusal('STOP', 'invalid_or_contradictory_state') from error


def validate_notices(notices, snapshot):
    """Отказать всему пакету при повторе или смене версии состояния"""
    try:
        require(isinstance(notices, list), 'notices:not_a_list')
        actual = _unique(notices, ('model', 'security_id', 'origin'), 'notices')
        expected = _unique(assemble(snapshot), ('model', 'security_id', 'origin'), 'expected')
        require(set(actual) == set(expected), 'notices:key_coverage')
        for key in expected:
            row = actual[key]
            require(set(row) == set(NOTICE_FIELDS) and all(isinstance(v, str) for v in row.values()),
                    'notices:fields:' + key[0])
            require(row == expected[key], 'notices:mismatch:' + key[0])
        return True
    except NoticeRefusal:
        raise
    except (ValueError, KeyError, TypeError, ArithmeticError, OverflowError) as error:
        raise NoticeRefusal('STOP', 'invalid_notices') from error


def compute(root):
    """Подготовить пакет и версии входов без изменения состояний"""
    snapshot = load_snapshot(root)
    notices = assemble(snapshot)
    validate_notices(notices, snapshot)
    return {'notices': notices,
            'input_versions': [{'path': path, 'sha256': sha} for path, sha in PINS.items()]}
