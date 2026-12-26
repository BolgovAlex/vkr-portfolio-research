#!/usr/bin/env python3
"""Полная очередь действий по открытым правам на срезе 28.02.2020"""

import csv
import hashlib
import io
import json
import re
import sys
import types
from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from pathlib import Path


PRIOR = 'research/hq_reviews/r34/results/terra_b/output/prior.csv'
BOUNDARY = 'research/hq_reviews/r40/results/sol_2/output/boundary.csv'
FE_ACTIONS = 'research/hq_reviews/r41/results/sol_3/output/actions.csv'
R41_CODE = 'research/hq_reviews/r41/results/sol_3/run.py'
ARCHIVE = 'research/hq_reviews/r34/inputs/'
PINS = {
    PRIOR: 'caaa166d629aab38b652b79a4255a151a4687a1454656d55db41b9bb2ad72c08',
    BOUNDARY: '4da19b07decb2c8697d6687a5a34b2202efca44f76db5b7e7629d2245703644f',
    FE_ACTIONS: 'c1024aa40ce7ecb198770983f31f154362943dacbf6dd894fd766fe1708e2c5e',
    R41_CODE: 'ae03a53da9c8ca82c3a7f61c353f0e362ec7de4302381a35907c5d74aa0c371b',
    ARCHIVE + 'H.account.json': '8d6ed34e8b09268acf41f897fa61d5d52021b805aa0ef90b52ebb54199ba5dad',
    ARCHIVE + 'H.queue.json': '8f3c836eb90d93e39a5a650358f34fb7432edbf04425ecc344fe8b8b8cbd056b',
    ARCHIVE + 'B.account.json': '2dc4f29b4089a35e1268fbcb22158ad3d94dfd6d5fab42d30cf6cdde9c1ff20c',
    ARCHIVE + 'B.queue.json': 'ac12524895d105cbb3679390d0743ece29fac94df4675c2e39229eb165339f70',
    ARCHIVE + 'M.account.json': '38b0c0113011d02738126b88d04058cefa4a1d65776e5c22239fa79dc1039a75',
    ARCHIVE + 'M.queue.json': '92e0aaa77940e2a012e32e9b0ce6e11b493c23a0d4ff87d11286d6a0477f982c',
}
MODELS = ('H', 'B', 'M')
MODES = ('STRICT', 'KEEP', 'PLAN_CLOSE')
FE = ('CUSIP.337932107', '2020-02-06')
SIGNAL, SESSION = '2020-02-28', '2020-03-02'
EVENT_KEY = ('security_id', 'origin')
RIGHT_KEY = ('model', *EVENT_KEY)
VERSIONS = ('account_sha256', 'queue_sha256')
CASH_EFFECTS = ('credit_close_usd', 'available_today_usd', 'available_next_usd')
QUEUE_FIELDS = ('model', 'mode', *EVENT_KEY, 'planned_date', 'amount_usd', *VERSIONS, 'action', *CASH_EFFECTS)


class Refusal(ValueError):
    """Статус и причина отказа без частичного пакета"""

    def __init__(self, status, reason):
        super().__init__(f'{status}: {reason}')
        self.status = status


def require(condition, reason):
    if not condition:
        raise Refusal('STOP', reason)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def read_pinned(root):
    raw_files = {}
    for path, expected in PINS.items():
        try:
            raw = (root / path).read_bytes()
        except OSError as error:
            raise Refusal('UNKNOWN', f'input_unavailable:{path}') from error
        require(digest(raw) == expected, f'input_hash_mismatch:{path}')
        raw_files[path] = raw
    return raw_files


def read_csv(raw, label):
    reader = csv.DictReader(io.StringIO(raw.decode('utf-8'), newline=''), strict=True)
    header = reader.fieldnames
    require(header and len(header) == len(set(header)), f'{label}:invalid_header')
    rows = list(reader)
    require(all(None not in row and None not in row.values() for row in rows), f'{label}:invalid_row')
    return rows


def json_object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, f'archive:duplicate_json_key:{key}')
        result[key] = value
    return result


def snapshot_digest(account):
    payload = {key: value for key, value in account.items() if key != 'sha256'}
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    return digest(raw)


def keyed(rows, fields, label):
    result = {}
    for row in rows:
        require(isinstance(row, dict) and all(isinstance(row.get(field), str) and row[field] for field in fields),
                f'{label}:invalid_key')
        key = tuple(row[field] for field in fields)
        require(key not in result, f'{label}:duplicate_key:{"/".join(key)}')
        result[key] = row
    return result


def decimal_amount(value):
    require(isinstance(value, str) and re.fullmatch(r'[0-9]+(?:\.[0-9]+)?', value), 'invalid_decimal_amount')
    return Fraction(value)


@dataclass(frozen=True, slots=True)
class Right:
    model: str
    security_id: str
    origin: str
    planned_date: str
    amount_usd: str
    account_sha256: str
    queue_sha256: str

    @property
    def key(self):
        return self.model, self.security_id, self.origin

    def notice(self):
        return {
            'model': self.model, 'security_id': self.security_id, 'origin': self.origin,
            'planned_date': self.planned_date, 'session': SESSION, 'claim_usd': self.amount_usd,
            'account_sha256': self.account_sha256, 'queue_sha256': self.queue_sha256,
            'actual_credit': 'UNKNOWN', 'actual_available': 'UNKNOWN',
        }


def reconcile_book(model, prior, boundary, account_raw, queue_raw):
    account_sha, queue_sha = digest(account_raw), digest(queue_raw)
    require((account_sha, queue_sha) == tuple(boundary[field] for field in VERSIONS), f'archive:byte_version:{model}')
    require((boundary['signal'], boundary['session'], boundary['transition'], boundary['submission'],
             boundary['actual_credit'], boundary['actual_available']) ==
            (SIGNAL, SESSION, 'STOP', 'STOP', 'UNKNOWN', 'UNKNOWN'), f'boundary:context:{model}')
    account = json.loads(account_raw, object_pairs_hook=json_object)
    queue = json.loads(queue_raw, object_pairs_hook=json_object)
    ledger = queue['ledger_state']
    require(account['sha256'] == boundary['snapshot_sha256'] == snapshot_digest(account),
            f'archive:snapshot_version:{model}')
    require((account['model'], account['as_of'], account['mode']) == (model, SIGNAL, 'first_open_strictly_after')
            and account['complete'] is True, f'account:context:{model}')
    require((queue['model'], queue['asof'], queue['scope'], ledger['last_closed_date'], ledger['active_date']) ==
            (model, SIGNAL, 'ARCHIVE', SIGNAL, '') and queue['queue_complete'] is True
            and ledger['rights_complete'] is True, f'queue:context:{model}')
    accounts = keyed(account['rights'], EVENT_KEY, f'account:{model}')
    queued = keyed(ledger['rights'], EVENT_KEY, f'queue:{model}')
    require(all(row['model'] == model and row['status'] in ('OPEN', 'PAID_CONDITIONAL') for row in queued.values()),
            f'queue:model_or_status:{model}')
    open_keys = {key for key, row in queued.items() if row['status'] == 'OPEN'}
    paid = [tuple(key) for key in account['paid_rights']]
    require(len(paid) == len(set(paid)) and set(paid) == queued.keys() - open_keys, f'archive:paid_keys:{model}')
    require(len(open_keys) == 6 and FE in open_keys and open_keys == accounts.keys() == prior.keys(),
            f'archive:open_keys:{model}')
    rights = []
    for key, row in prior.items():
        security_id, origin = key
        a, q = accounts[key], queued[key]
        label = f'{model}:{security_id}:{origin}'
        plan = row['planned_date']
        origin_date, planned_date = date.fromisoformat(origin), date.fromisoformat(plan)
        require(origin_date.isoformat() == origin and planned_date.isoformat() == plan
                and origin <= SIGNAL < plan and a['planned'] == q['scheduled_date'] == plan,
                f'archive:dates:{label}')
        require((row['status_at_2020_02_28'], row['book_reachability'], row['payment_date'],
                 row['actual_credit'], row['cash_available_date'], row['cash_available_amount']) ==
                ('OPEN', 'STOP_2020_03_02', 'UNKNOWN', 'UNKNOWN', 'UNKNOWN', 'UNKNOWN')
                and (q['paid_date'], q['actual_credit'], q['cash_available']) == ('', 'UNKNOWN', 'UNKNOWN'),
                f'archive:open_status:{label}')
        amount = decimal_amount(row['amount_usd'])
        qty = q['quantity_before']
        require(type(qty) is int and qty >= 0 and str(qty) == row['quantity_before'], f'archive:quantity:{label}')
        require(amount == Fraction(a['amount']) == decimal_amount(q['amount_usd'])
                == qty * decimal_amount(q['per_share_usd']), f'archive:amount:{label}')
        rights.append(Right(model, security_id, origin, plan, row['amount_usd'], account_sha, queue_sha))
    return rights


def verify_inputs(files):
    """Сверить состав прав и разрешенные эффекты FE с закрепленными состояниями"""
    try:
        prior = keyed(read_csv(files[PRIOR], 'prior'), RIGHT_KEY, 'prior')
        bounds = keyed(read_csv(files[BOUNDARY], 'boundary'), ('model',), 'boundary')
        actions = keyed(read_csv(files[FE_ACTIONS], 'fe_actions'), ('model', 'mode'), 'fe_actions')
        require(len(prior) == 18 and {key[0] for key in prior} == set(MODELS), 'prior:coverage')
        require(bounds.keys() == {(model,) for model in MODELS}, 'boundary:coverage')
        require(actions.keys() == {(model, mode) for model in MODELS for mode in MODES}, 'fe_actions:coverage')
        rights = {}
        for model in MODELS:
            book_prior = {key[1:]: row for key, row in prior.items() if key[0] == model}
            book = reconcile_book(model, book_prior, bounds[(model,)], files[f'{ARCHIVE}{model}.account.json'],
                                  files[f'{ARCHIVE}{model}.queue.json'])
            rights.update((right.key, right) for right in book)
        source = files[R41_CODE]
        require(digest(source) == PINS[R41_CODE], f'input_hash_mismatch:{R41_CODE}')
        r41 = types.ModuleType('r42_r41_sol_3')
        exec(compile(source, R41_CODE, 'exec'), r41.__dict__)
        for (model, mode), action in actions.items():
            expected = r41.action_for(rights[(model, *FE)].notice(), mode)
            require(action == expected, f'fe_actions:identity_version_or_effect:{model}:{mode}')
        return rights, actions
    except Refusal:
        raise
    except (ValueError, KeyError, TypeError, ArithmeticError, csv.Error) as error:
        raise Refusal('STOP', 'invalid_or_contradictory_input') from error


def row_for(right, mode, fe_actions):
    action = 'PRESERVE'
    values = ('0', '0', '0')
    if (right.security_id, right.origin) == FE and mode != 'KEEP':
        action = 'STOP' if mode == 'STRICT' else 'CLOSE'
        source = fe_actions[(right.model, mode)]
        values = tuple(source[field] for field in CASH_EFFECTS)
    return {
        'model': right.model, 'mode': mode, 'security_id': right.security_id, 'origin': right.origin,
        'planned_date': right.planned_date, 'amount_usd': right.amount_usd,
        'account_sha256': right.account_sha256, 'queue_sha256': right.queue_sha256, 'action': action,
        **dict(zip(CASH_EFFECTS, values)),
    }


def prepare_queue(rights, fe_actions):
    model_order = {model: index for index, model in enumerate(MODELS)}
    ordered = sorted(rights.values(), key=lambda r: (model_order[r.model], r.planned_date, r.security_id, r.origin))
    return [row_for(right, mode, fe_actions) for mode in MODES for right in ordered]


class RightsCopy:
    """Изолированное состояние прав для проверки сохранения ключей"""

    def __init__(self, rights, fe_actions):
        self._initial = dict(rights)
        self._open = dict(rights)
        self._fe_actions = {key: row.copy() for key, row in fe_actions.items()}

    def open_rights(self):
        return dict(self._open)

    def apply_book(self, model, mode, rows):
        require(model in MODELS and mode in MODES, 'copy:book_or_mode')
        book = {key: right for key, right in self._initial.items() if right.model == model}
        require((model, *FE) in book, 'copy:missing_fe')
        proposed = keyed(rows, RIGHT_KEY, 'copy')
        require(proposed.keys() == book.keys(), 'copy:incomplete_or_foreign_keys')
        require(all(proposed[key] == row_for(right, mode, self._fe_actions) for key, right in book.items()),
                'copy:identity_version_or_effect')
        if mode == 'STRICT':
            return 'STOP'
        require(book.keys() <= self._open.keys(), 'copy:right_already_closed')
        if mode == 'PLAN_CLOSE':
            del self._open[(model, *FE)]
        return 'CONDITIONAL'


def compute(root):
    return prepare_queue(*verify_inputs(read_pinned(Path(root))))


def write_csv(path, fields, rows):
    with path.open('w', encoding='utf-8', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def build(root, output):
    rows = compute(root)
    output.mkdir(parents=True, exist_ok=False)
    write_csv(output / 'queue.csv', QUEUE_FIELDS, rows)
    write_csv(output / 'input_versions.csv', ('path', 'sha256'),
              ({'path': path, 'sha256': sha} for path, sha in sorted(PINS.items())))
    hashes = [f'{digest((output / name).read_bytes())}  {name}\n' for name in ('input_versions.csv', 'queue.csv')]
    (output / 'output.sha256').write_text(''.join(hashes), encoding='utf-8')


def main(argv):
    if len(argv) != 3:
        raise SystemExit('использование: run.py ROOT OUTPUT')
    try:
        build(Path(argv[1]).resolve(), Path(argv[2]).resolve())
    except Refusal as error:
        raise SystemExit(str(error)) from error


if __name__ == '__main__':
    main(sys.argv)
