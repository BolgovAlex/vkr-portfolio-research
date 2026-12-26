#!/usr/bin/env python3
"""Действия по открытому праву FE на срезе 28.02.2020"""

import csv
import hashlib
import io
import re
import sys
from decimal import Decimal
from pathlib import Path


NOTICES = 'research/hq_reviews/r40/results/terra_b/output/notices.csv'
BOUNDARY = 'research/hq_reviews/r40/results/sol_2/output/boundary.csv'
CASH = 'research/hq_reviews/r41/inputs/cash.csv'
PINS = {
    NOTICES: 'acb82930a0531e758c5b8c12cde3fce4c2d60ff80b8f8df7f41f57e73237804f',
    BOUNDARY: '4da19b07decb2c8697d6687a5a34b2202efca44f76db5b7e7629d2245703644f',
    CASH: '2a2900edb0b02795588770378faa73331e027a951e287b28fb28eac7c088d359',
}
MODELS = ('H', 'B', 'M')
MODES = ('STRICT', 'KEEP', 'PLAN_CLOSE')
FE = ('CUSIP.337932107', '2020-02-06')
SIGNAL, PLAN, SESSION = '2020-02-28', '2020-03-01', '2020-03-02'
IDENTITY = ('model', 'security_id', 'origin', 'planned_date', 'session', 'account_sha256', 'queue_sha256')
FACTS = ('actual_credit', 'actual_available')
NOTICE_FIELDS = (*IDENTITY, 'claim_usd', *FACTS)
DELTAS = ('claim_delta_close_usd', 'credit_close_usd', 'available_today_usd', 'available_next_usd')
ACTION_FIELDS = ('model', 'mode', *IDENTITY[1:], 'status', 'claim_usd', *DELTAS)
CASH_BOUNDARY = ('nonzero', 'reserve_usd', 'unused_usd')
BOUNDARY_FIELDS = ('model', 'signal', 'session', *CASH_BOUNDARY, 'account_sha256', 'queue_sha256',
                   'transition', 'submission', *FACTS)
CASH_FIELDS = ('model', 'mode', 'status', *CASH_BOUNDARY, 'delta_today_usd', 'delta_next_usd', 'submission')


class Refusal(ValueError):
    """Статус и причина отказа без частичного пакета"""

    def __init__(self, status, reason):
        super().__init__(f'{status}: {reason}')
        self.status = status
        self.reason = reason


def require(condition, reason):
    if not condition:
        raise Refusal('STOP', reason)


def read_input(root, path):
    try:
        raw = (root / path).read_bytes()
    except OSError as error:
        raise Refusal('UNKNOWN', f'input_unavailable:{path}') from error
    require(hashlib.sha256(raw).hexdigest() == PINS[path], f'input_hash_mismatch:{path}')
    try:
        reader = csv.DictReader(io.StringIO(raw.decode('utf-8'), newline=''), strict=True)
        header = reader.fieldnames
        require(header and len(header) == len(set(header)), f'invalid_header:{path}')
        rows = list(reader)
    except (UnicodeError, csv.Error) as error:
        raise Refusal('STOP', f'invalid_csv:{path}') from error
    require(all(None not in row and None not in row.values() for row in rows), f'invalid_row:{path}')
    return rows


def index_rows(rows, fields, key_fields, expected, label):
    index = {}
    for row in rows:
        require(isinstance(row, dict) and all(isinstance(row.get(field), str) for field in fields),
                f'{label}:missing_or_invalid_field')
        key = tuple(row[field] for field in key_fields)
        require(key in expected and key not in index, f'{label}:unexpected_or_duplicate_key')
        index[key] = row
    require(index.keys() == expected, f'{label}:incomplete_coverage')
    return index


def notice_amount(notice):
    require(isinstance(notice, dict) and set(notice) == set(NOTICE_FIELDS)
            and all(isinstance(value, str) for value in notice.values()), 'notices:invalid_fields')
    model = notice['model']
    require(model in MODELS, 'notices:invalid_book')
    require((notice['security_id'], notice['origin'], notice['planned_date'], notice['session']) ==
            (*FE, PLAN, SESSION), f'notices:event_mismatch:{model}')
    require((notice['actual_credit'], notice['actual_available']) == ('UNKNOWN', 'UNKNOWN'),
            f'notices:actual_not_unknown:{model}')
    require(all(re.fullmatch(r'[0-9a-f]{64}', notice[field]) for field in ('account_sha256', 'queue_sha256')),
            f'notices:invalid_version:{model}')
    require(re.fullmatch(r'[0-9]+(?:\.[0-9]+)?', notice['claim_usd']), f'notices:invalid_amount:{model}')
    return Decimal(notice['claim_usd'])


def action_for(notice, mode):
    amount = notice_amount(notice)
    require(mode in MODES, f'actions:invalid_mode:{notice["model"]}')
    status = 'STOP' if mode == 'STRICT' else 'CONDITIONAL'
    values = ('0',) * 4
    if mode == 'STRICT':
        values = ('UNKNOWN',) * 4
    elif mode == 'PLAN_CLOSE' and amount:
        credit = notice['claim_usd']
        values = (format(amount.copy_negate(), 'f'), credit, '0', credit)
    return {
        'model': notice['model'],
        'mode': mode,
        **{field: notice[field] for field in IDENTITY[1:]},
        'status': status,
        'claim_usd': notice['claim_usd'],
        **dict(zip(DELTAS, values)),
    }


def prepare_actions(notices, boundary, cash):
    """Сверить полный пакет с R40 и контрольными строками R41"""
    books = {(model,) for model in MODELS}
    book_modes = {(model, mode) for model in MODELS for mode in MODES}
    notices = index_rows(notices, NOTICE_FIELDS, ('model',), books, 'notices')
    boundary = index_rows(boundary, BOUNDARY_FIELDS, ('model',), books, 'boundary')
    cash = index_rows(cash, CASH_FIELDS, ('model', 'mode'), book_modes, 'cash')
    actions = []
    for mode in MODES:
        for model in MODELS:
            notice, frozen, check = notices[(model,)], boundary[(model,)], cash[(model, mode)]
            action = action_for(notice, mode)
            require((frozen['signal'], frozen['session'], frozen['transition'], frozen['submission']) ==
                    (SIGNAL, notice['session'], 'STOP', 'STOP'), f'boundary:session_or_status:{model}')
            for field in ('account_sha256', 'queue_sha256', *FACTS):
                require(frozen[field] == notice[field], f'boundary:{field}:{model}')
            require(all(check[field] == frozen[field] for field in CASH_BOUNDARY),
                    f'cash:boundary_mismatch:{model}:{mode}')
            require((check['status'], check['submission'], check['delta_today_usd'], check['delta_next_usd']) ==
                    (action['status'], 'STOP', action['available_today_usd'], action['available_next_usd']),
                    f'cash:status_or_availability:{model}:{mode}')
            actions.append(action)
    return actions


class RightCopy:
    """Минимальная копия одного открытого права для изолированной проверки"""

    def __init__(self, notice):
        notice_amount(notice)
        self._notice = dict(notice)
        self._is_open = True

    @property
    def is_open(self):
        return self._is_open

    def apply(self, action, phase):
        """Проверить действие и закрыть право на условном CLOSE"""
        require(self._is_open, 'actions:right_already_closed')
        require(isinstance(action, dict), 'actions:invalid_row')
        expected = action_for(self._notice, action.get('mode'))
        require(action == expected, 'actions:identity_version_or_delta_mismatch')
        require(phase in ('OPEN', 'CLOSE', 'NEXT_OPEN'), 'actions:invalid_phase')
        if expected['mode'] == 'PLAN_CLOSE':
            require(phase == 'CLOSE', 'actions:requires_close')
            self._is_open = False
        return expected


def compute(root):
    root = Path(root)
    return prepare_actions(*(read_input(root, path) for path in (NOTICES, BOUNDARY, CASH)))


def write_csv(path, fields, rows):
    with path.open('w', encoding='utf-8', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def build(root, output):
    actions = compute(root)
    output.mkdir(parents=True, exist_ok=False)
    write_csv(output / 'actions.csv', ACTION_FIELDS, actions)
    write_csv(output / 'input_versions.csv', ('path', 'sha256'),
              ({'path': path, 'sha256': sha} for path, sha in sorted(PINS.items())))
    hashes = []
    for name in ('actions.csv', 'input_versions.csv'):
        sha = hashlib.sha256((output / name).read_bytes()).hexdigest()
        hashes.append(f'{sha}  {name}\n')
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
