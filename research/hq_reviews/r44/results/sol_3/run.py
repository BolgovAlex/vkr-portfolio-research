#!/usr/bin/env python3
"""Перенос FE на изолированной копии открытых прав"""

import csv
import hashlib
import json
import re
import sys
import types
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path


PREFLIGHT = 'research/hq_reviews/r44/inputs/preflight.csv'
QUEUE = 'research/hq_reviews/r42/results/sol_3/output/queue.csv'
BALANCES = 'research/hq_reviews/r42/results/sol_2/output/balances.csv'
R42_CODE = 'research/hq_reviews/r42/results/sol_3/run.py'
MODELS = ('H', 'B', 'M')
MODES = ('STRICT', 'KEEP', 'PLAN_CLOSE')
ACCOUNTS = {model: f'research/hq_reviews/r34/inputs/{model}.account.json' for model in MODELS}
PINS = {
    PREFLIGHT: 'eb38d191bb1b7e1fa1b75efef931bd47656e0a2bbb834c5fcfb0a579d05e184b',
    QUEUE: 'b43849e4367591310e2ea3e87eaeb48437d1d89410851dd3a21d39d5e97d01e5',
    BALANCES: 'de796953b16f211d96673a96018ec9e761979903625bedba78f80b5203424845',
    R42_CODE: '702a68a00765dcef0215dad446787adcbd5320560d88a860c53834223704ec2f',
    ACCOUNTS['H']: '8d6ed34e8b09268acf41f897fa61d5d52021b805aa0ef90b52ebb54199ba5dad',
    ACCOUNTS['B']: '2dc4f29b4089a35e1268fbcb22158ad3d94dfd6d5fab42d30cf6cdde9c1ff20c',
    ACCOUNTS['M']: '38b0c0113011d02738126b88d04058cefa4a1d65776e5c22239fa79dc1039a75',
}
TICKETS = 'research/hq_reviews/r43/inputs/tickets.csv'
LIMITS = 'research/hq_reviews/r43/results/sol_4/output/prices.csv'
SYNTHETIC = 'research/hq_reviews/r44/inputs/synthetic.csv'
CASE_PINS = {
    TICKETS: 'bd025d2458f21f0f57995978e5aa8ae563da873e094e11b1245948c0cf7fe63d',
    LIMITS: 'c7803753dabcb723debe545a883d98876e6a04d5952421577877ed284729b136',
    SYNTHETIC: '4cf78c3c09c2c3f4afce7802012170991d4abb07556dcbfd1c310cff393b6f35',
}
FE = ('CUSIP.337932107', '2020-02-06')
SIGNAL = '2020-02-28'
SCOPE = 'SYNTHETIC_ONLY'
K = ('model', 'signal', 'account_sha256', 'queue_sha256', 'targets_sha256')
CASH_EFFECTS = ('credit_close_usd', 'available_today_usd', 'available_next_usd')
FIELDS = (*K, 'mode', 'security_id', 'origin', 'action', 'amount_usd', *CASH_EFFECTS, 'rights_after_usd', 'scope')


class Refusal(ValueError):
    """Статус отказа до формирования результата"""

    def __init__(self, status, reason):
        super().__init__(f'{status}: {reason}')
        self.status = status


def require(condition, reason):
    if not condition:
        raise Refusal('STOP', reason)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def read_pinned(root, pins=PINS):
    inputs = {}
    for path, expected in pins.items():
        try:
            raw = (root / path).read_bytes()
        except OSError as error:
            raise Refusal('UNKNOWN', f'input_unavailable:{path}') from error
        require(digest(raw) == expected, f'input_hash_mismatch:{path}')
        inputs[path] = raw
    return inputs


def previous_module(raw):
    require(digest(raw) == PINS[R42_CODE], f'input_hash_mismatch:{R42_CODE}')
    module = types.ModuleType('r44_sol_3_r42')
    module.__file__ = R42_CODE
    sys.modules[module.__name__] = module
    exec(compile(raw, R42_CODE, 'exec'), module.__dict__)
    return module


@dataclass(frozen=True, slots=True)
class Inputs:
    previous: types.ModuleType
    preflight: dict
    rights: dict
    rows: dict
    effects: dict
    controls: dict
    cash: dict


def read_book(raw, model, preflight, previous):
    require(digest(raw) == preflight['account_sha256'], f'account:byte_version:{model}')
    account = json.loads(raw, object_pairs_hook=previous.json_object)
    require(account['model'] == model and account['as_of'] == SIGNAL and account['complete'] is True
            and account['queue'] == [], f'account:context:{model}')
    require(account['sha256'] == previous.snapshot_digest(account), f'account:snapshot_version:{model}')
    rights = previous.keyed(account['rights'], previous.EVENT_KEY, f'account:rights:{model}')
    require(len(rights) == 6 and FE in rights and rights.keys().isdisjoint(tuple(key) for key in account['paid_rights']),
            f'account:open_keys:{model}')
    return rights, Fraction(account['cash'])


def verify_inputs(files):
    previous = previous_module(files[R42_CODE])
    try:
        preflight = previous.keyed(previous.read_csv(files[PREFLIGHT], 'preflight'), ('model',), 'preflight')
        controls = previous.keyed(previous.read_csv(files[BALANCES], 'balances'), ('model', 'mode'), 'balances')
        queue = previous.keyed(previous.read_csv(files[QUEUE], 'queue'), ('model', 'mode', *previous.EVENT_KEY), 'queue')
        require(preflight.keys() == {(model,) for model in MODELS}, 'preflight:coverage')
        require(controls.keys() == {(model, mode) for model in MODELS for mode in MODES}, 'balances:coverage')
        rights, effects, batches, cash = {}, {}, {}, {}
        for model in MODELS:
            boundary = preflight[(model,)]
            require((boundary['signal'], boundary['transition'], boundary['submission'], boundary['price_reads'],
                     boundary['open_rights'], boundary['blocking_rights']) == (SIGNAL, 'STOP', 'STOP', '0', '6', '1'),
                    f'preflight:context:{model}')
            require(all(re.fullmatch(r'[0-9a-f]{64}', boundary[field]) for field in K[2:]), f'preflight:version:{model}')
            archived, cash[model] = read_book(files[ACCOUNTS[model]], model, boundary, previous)
            for (issue, origin), grant in archived.items():
                row = queue[(model, 'STRICT', issue, origin)]
                require(row['planned_date'] == grant['planned'] and
                        previous.decimal_amount(row['amount_usd']) == Fraction(grant['amount']),
                        f'queue:plan_or_amount:{model}:{issue}:{origin}')
                right = previous.Right(model, issue, origin, grant['planned'], row['amount_usd'],
                                       boundary['account_sha256'], boundary['queue_sha256'])
                rights[right.key] = right
            fe = rights[(model, *FE)]
            require(fe.planned_date == '2020-03-01', f'queue:fe_plan:{model}')
            for mode, deltas in (
                ('STRICT', ('UNKNOWN', 'UNKNOWN', 'UNKNOWN')),
                ('KEEP', ('0', '0', '0')),
                ('PLAN_CLOSE', (fe.amount_usd, '0', fe.amount_usd)),
            ):
                effects[(model, mode)] = dict(zip(CASH_EFFECTS, deltas))
                batches[(model, mode)] = []
        require(queue.keys() == {(model, mode, issue, origin)
                                 for model, issue, origin in rights for mode in MODES}, 'queue:coverage')
        for (model, mode, issue, origin), row in queue.items():
            expected = previous.row_for(rights[(model, issue, origin)], mode, effects)
            require(row == expected, f'queue:identity_version_or_effect:{model}:{mode}:{issue}:{origin}')
            batches[(model, mode)].append(row)
        bindings = {model: preflight[(model,)] for model in MODELS}
        return Inputs(previous, bindings, rights, batches, effects, controls, cash)
    except Refusal:
        raise
    except previous.Refusal as error:
        raise Refusal(error.status, str(error).partition(': ')[2]) from error
    except (ValueError, KeyError, TypeError, ArithmeticError, csv.Error) as error:
        raise Refusal('STOP', 'invalid_or_contradictory_input') from error


def check_control(source, model, mode, before, after, status):
    control = source.controls[(model, mode)]
    previous = source.previous
    parse = previous.decimal_amount
    before_total = sum((parse(right.amount_usd) for right in before.values()), Fraction())
    require((control['status'], control['submission'], control['actual_credit'], control['actual_available']) ==
            (status, 'STOP', 'UNKNOWN', 'UNKNOWN') and control['rights_before_count'] == str(len(before))
            and parse(control['rights_before_usd']) == before_total and parse(control['cash_before_usd']) == source.cash[model],
            f'balances:before_or_status:{model}:{mode}')
    if status == 'STOP':
        fields = ('rights_after_count', 'rights_after_usd', 'cash_after_close_usd', 'available_after_reserve_today_usd',
                  'available_after_reserve_next_usd', 'nav_delta_usd')
        require(all(control[field] == 'UNKNOWN' for field in fields), f'balances:after_stop:{model}')
        return 'UNKNOWN'
    after_book = {key: right for key, right in after.items() if key[0] == model}
    after_total = sum((parse(right.amount_usd) for right in after_book.values()), Fraction())
    credit = parse(source.effects[(model, mode)]['credit_close_usd'])
    available_today = parse(control['available_after_reserve_today_usd'])
    require(control['rights_after_count'] == str(len(after_book)) and parse(control['rights_after_usd']) == after_total
            and control['nav_delta_usd'] == '0' and before_total - after_total == credit
            and parse(control['cash_after_close_usd']) - source.cash[model] == credit
            and available_today == parse(source.preflight[model]['unused_usd'])
            and parse(control['available_after_reserve_next_usd']) == available_today + credit,
            f'balances:after_or_effect:{model}:{mode}')
    return control['rights_after_usd']


def apply_transfer(source, model, mode, *, open_rights=None, rows=None):
    """Вернуть строку и отдельную копию открытых ключей после условной ветви"""
    require(model in MODELS and mode in MODES, 'transfer:book_or_mode')
    current = source.rights if open_rights is None else open_rights
    key = model, *FE
    require(key in current, f'transfer:right_already_closed:{model}')
    require(all(source.rights.get(k) == v for k, v in current.items()), f'transfer:unknown_open_right:{model}')
    before = {k: v for k, v in current.items() if k[0] == model}
    require(before.keys() == {k for k in source.rights if k[0] == model}, f'transfer:incomplete_book:{model}')
    source_rows = source.rows[(model, mode)] if rows is None else rows
    require(isinstance(source_rows, list), f'transfer:invalid_queue:{model}:{mode}')
    isolated = source.previous.RightsCopy(current, source.effects)
    try:
        status = isolated.apply_book(model, mode, source_rows)
        after = None if status == 'STOP' else isolated.open_rights()
        remaining = check_control(source, model, mode, before, after, status)
    except source.previous.Refusal as error:
        raise Refusal(error.status, str(error).partition(': ')[2]) from error
    except (KeyError, TypeError, ArithmeticError) as error:
        raise Refusal('STOP', f'transfer:invalid_input:{model}:{mode}') from error
    fe = next(row for row in source_rows if (row['model'], row['security_id'], row['origin']) == key)
    transfer = {
        **{field: source.preflight[model][field] for field in K}, 'mode': mode,
        **{field: fe[field] for field in ('security_id', 'origin', 'action', 'amount_usd', *CASH_EFFECTS)},
        'rights_after_usd': remaining, 'scope': SCOPE,
    }
    return transfer, after


def prepare(source):
    return [apply_transfer(source, model, mode)[0] for mode in MODES for model in MODELS]


def build(root, output):
    source = verify_inputs(read_pinned(root))
    transfers = prepare(source)
    output.mkdir(parents=True, exist_ok=False)
    source.previous.write_csv(output / 'transfers.csv', FIELDS, transfers)
    versions = ({'path': path, 'sha256': sha, 'use': 'TRANSFER' if path in PINS else 'CASE_TEST'}
                for path, sha in sorted((PINS | CASE_PINS).items()))
    source.previous.write_csv(output / 'input_versions.csv', ('path', 'sha256', 'use'), versions)
    names = ('input_versions.csv', 'transfers.csv')
    hashes = [f'{digest((output / name).read_bytes())}  {name}\n' for name in names]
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
