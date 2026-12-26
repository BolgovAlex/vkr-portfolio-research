#!/usr/bin/env python3
"""Строгий допуск по открытым правам и основания остановки"""

import csv
import hashlib
import io
import json
import re
import sys
import types
from datetime import date
from fractions import Fraction
from pathlib import Path


PRIOR = 'research/hq_reviews/r34/results/terra_b/output/prior.csv'
QUEUE = 'research/hq_reviews/r42/results/sol_3/output/queue.csv'
TICKETS = 'research/hq_reviews/r43/inputs/tickets.csv'
R42_CODE = 'research/hq_reviews/r42/results/sol_3/run.py'
ACCOUNTS = {model: f'research/hq_reviews/r34/inputs/{model}.account.json' for model in ('H', 'B', 'M')}
PINS = {
    PRIOR: 'caaa166d629aab38b652b79a4255a151a4687a1454656d55db41b9bb2ad72c08',
    QUEUE: 'b43849e4367591310e2ea3e87eaeb48437d1d89410851dd3a21d39d5e97d01e5',
    TICKETS: 'bd025d2458f21f0f57995978e5aa8ae563da873e094e11b1245948c0cf7fe63d',
    R42_CODE: '702a68a00765dcef0215dad446787adcbd5320560d88a860c53834223704ec2f',
    ACCOUNTS['H']: '8d6ed34e8b09268acf41f897fa61d5d52021b805aa0ef90b52ebb54199ba5dad',
    ACCOUNTS['B']: '2dc4f29b4089a35e1268fbcb22158ad3d94dfd6d5fab42d30cf6cdde9c1ff20c',
    ACCOUNTS['M']: '38b0c0113011d02738126b88d04058cefa4a1d65776e5c22239fa79dc1039a75',
}
SIGNAL, NEXT_SESSION = '2020-02-28', '2020-03-02'
STOP_BOUNDARY = 'STOP_2020_03_02'
FE = ('CUSIP.337932107', '2020-02-06')
MODELS = ('H', 'B', 'M')
COUNTS = {'H': 20, 'B': 19, 'M': 20}
K = ('model', 'signal', 'account_sha256', 'queue_sha256', 'targets_sha256')
EVENT_KEY = ('security_id', 'origin')
RIGHT_KEY = ('model', *EVENT_KEY)
RIGHTS_FIELDS = (*K, *EVENT_KEY, 'planned_date', 'amount_usd', 'action', 'actual_credit', 'actual_available')
EVIDENCE_FIELDS = (
    *RIGHT_KEY, 'symbol', 'prior_ref', 'strict_ref', 'position_ref', 'ticket_ref',
    'quantity_at_origin', 'amount_usd', 'quantity_at_signal', 'position_basis',
    'planned_date', 'planned_session', 'independent_plan_status', 'blocks_next_transition',
    'book_reachability', 'book_stop_reason',
    'first_decision_date', 'first_decision_phase', 'decision_status',
    'actual_payment_date', 'actual_credit', 'actual_available',
    'issuer_evidence_group', 'issuer_evidence_required', 'account_evidence_required',
    'availability_evidence_required', 'closure_required',
)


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


def read_pinned(root):
    files = {}
    for path, expected in PINS.items():
        try:
            raw = (root / path).read_bytes()
        except OSError as error:
            raise Refusal('UNKNOWN', f'input_unavailable:{path}') from error
        require(digest(raw) == expected, f'input_hash_mismatch:{path}')
        files[path] = raw
    return files


def read_rows(raw, path, *, strict_only=False):
    reader = csv.DictReader(io.StringIO(raw.decode('utf-8'), newline=''), strict=True)
    header = reader.fieldnames
    require(header and len(header) == len(set(header)) and 'source_ref' not in header, f'invalid_header:{path}')
    rows = []
    for row in reader:
        if strict_only and row.get('mode') != 'STRICT':
            continue
        require(None not in row and None not in row.values(), f'invalid_row:{path}:{reader.line_num}')
        rows.append(dict(row, source_ref=f'{path}#L{reader.line_num}'))
    return rows


def previous_module(raw):
    require(digest(raw) == PINS[R42_CODE], f'input_hash_mismatch:{R42_CODE}')
    module = types.ModuleType('r43_sol_3_r42')
    module.__file__ = R42_CODE
    sys.modules[module.__name__] = module
    exec(compile(raw, R42_CODE, 'exec'), module.__dict__)
    return module


def binding_by_book(tickets):
    books = {}
    for model in MODELS:
        rows = [row for (book, _, _), row in tickets.items() if book == model]
        require(len(rows) == COUNTS[model], f'tickets:book_coverage:{model}')
        k = {field: rows[0][field] for field in K}
        require(all(all(row[field] == k[field] for field in K) and row['submission'] == 'STOP' for row in rows),
                f'tickets:binding:{model}')
        require(all(re.fullmatch(r'[0-9a-f]{64}', k[field]) for field in K[2:]), f'tickets:invalid_version:{model}')
        books[model] = k
    require(len(tickets) == sum(COUNTS.values()) and all(signal == SIGNAL for _, signal, _ in tickets),
            'tickets:coverage_or_signal')
    return books


def read_account(raw, k, previous):
    model = k['model']
    require(digest(raw) == k['account_sha256'], f'account:byte_version:{model}')
    account = json.loads(raw, object_pairs_hook=previous.json_object)
    require(account['model'] == model and account['as_of'] == SIGNAL and account['complete'] is True,
            f'account:scope_or_identity:{model}')
    require(account['sha256'] == previous.snapshot_digest(account), f'account:snapshot_version:{model}')
    positions = {}
    for index, (security_id, qty) in enumerate(account['positions']):
        require(isinstance(security_id, str) and security_id not in positions and type(qty) is int and qty >= 0,
                f'account:invalid_position:{model}')
        positions[security_id] = (qty, f'{ACCOUNTS[model]}#/positions/{index}')
    rights = previous.keyed(account['rights'], EVENT_KEY, f'account:rights:{model}')
    paid = {tuple(key) for key in account['paid_rights']}
    require(rights.keys().isdisjoint(paid), f'account:open_and_paid:{model}')
    return positions, rights


def audit_right(prior, strict, archived, position, ticket, k, previous):
    model, issue, origin = (prior[field] for field in RIGHT_KEY)
    label = f'{model}:{issue}:{origin}'
    plan, amount = prior['planned_date'], prior['amount_usd']
    require(plan and plan != 'UNKNOWN', f'prior:missing_plan:{label}')
    require(date.fromisoformat(plan).isoformat() == plan and date.fromisoformat(origin).isoformat() == origin
            and origin <= SIGNAL < plan, f'prior:dates:{label}')
    require(archived['planned'] == strict['planned_date'] == plan, f'right:plan_mismatch:{label}')
    claim = previous.decimal_amount(amount)
    require(claim == Fraction(archived['amount']) and strict['amount_usd'] == amount, f'right:amount_mismatch:{label}')
    require(re.fullmatch(r'[0-9]+', prior['quantity_before']), f'prior:quantity_at_origin:{label}')
    require(prior['status_at_2020_02_28'] == 'OPEN' and prior['book_reachability'] == STOP_BOUNDARY
            and prior['book_stop_reason'] == 'overdue_open_right'
            and prior['scope'] == 'ARCHIVE_MODEL_CONDITIONAL', f'prior:open_or_reachability:{label}')
    require(all(prior[field] == 'UNKNOWN' for field in ('payment_date', 'actual_credit',
                                                        'cash_available_date', 'cash_available_amount')),
            f'prior:unverified_payment_or_availability:{label}')
    require(all(strict[field] == k[field] for field in ('account_sha256', 'queue_sha256')),
            f'strict:version_mismatch:{label}')

    is_fe = (issue, origin) == FE
    action, money_effect = ('STOP', 'UNKNOWN') if is_fe else ('PRESERVE', '0')
    require(strict['action'] == action and all(strict[field] == money_effect for field in previous.CASH_EFFECTS),
            f'strict:action_or_effect:{label}')
    if is_fe:
        require(plan < NEXT_SESSION and (prior['planned_session'], prior['independent_plan_status'],
                prior['conditional_phase']) == ('NO', 'NONSESSION_STOP', 'NOT_ON_NONSESSION'),
                f'prior:blocked_plan:{label}')
        decision = (NEXT_SESSION, 'BEFORE_NEXT_SESSION_PRICE', 'STOP')
    else:
        require(plan > NEXT_SESSION and (prior['planned_session'], prior['independent_plan_status'],
                prior['conditional_phase']) == ('YES', 'SESSION_IF_REACHED', 'AFTER_TRADE_PHASE_IF_PREREQUISITES_MET'),
                f'prior:later_plan:{label}')
        decision = (plan, prior['conditional_phase'], 'NOT_REACHED')

    held, position_ref = position if position is not None else (0, f'{ACCOUNTS[model]}#/positions')
    if ticket is not None:
        require(ticket['held'] == str(held), f'tickets:position_mismatch:{label}')
    issuer_evidence = 'ISSUER_OR_AGENT_ACTUAL_DATE_AMOUNT_REFERENCE'
    if is_fe:
        issuer_evidence = 'ISSUER_ORIGINAL_DECLARATION_OR_CERTIFIED_COPY|' + issuer_evidence
    account_evidence = 'ACCOUNT_EVENT_RIGHT_AND_CREDIT_DATE_TIME_AMOUNT_CURRENCY' if claim else 'ACCOUNT_ZERO_RIGHT_RECONCILIATION'
    availability_evidence = 'ACCOUNT_AVAILABLE_DATE_TIME_AMOUNT_CURRENCY' if claim else 'RECONCILE_ZERO_CASH_EFFECT'
    right = {**k, 'security_id': issue, 'origin': origin, 'planned_date': plan, 'amount_usd': amount,
             'action': action, 'actual_credit': 'UNKNOWN', 'actual_available': 'UNKNOWN'}
    evidence = {
        'model': model, 'security_id': issue, 'origin': origin, 'symbol': prior['symbol'],
        'prior_ref': prior['source_ref'], 'strict_ref': strict['source_ref'], 'position_ref': position_ref,
        'ticket_ref': ticket['source_ref'] if ticket is not None else 'NO_MATCH',
        'quantity_at_origin': prior['quantity_before'], 'amount_usd': amount, 'quantity_at_signal': str(held),
        'position_basis': 'POSITION_ROW' if position is not None else 'ABSENT_IN_COMPLETE_ACCOUNT',
        'planned_date': plan, 'planned_session': prior['planned_session'],
        'independent_plan_status': prior['independent_plan_status'], 'blocks_next_transition': 'YES' if is_fe else 'NO',
        'book_reachability': prior['book_reachability'], 'book_stop_reason': prior['book_stop_reason'],
        'first_decision_date': decision[0], 'first_decision_phase': decision[1], 'decision_status': decision[2],
        'actual_payment_date': prior['payment_date'], 'actual_credit': 'UNKNOWN', 'actual_available': 'UNKNOWN',
        'issuer_evidence_group': f'{issue}/{origin}', 'issuer_evidence_required': issuer_evidence,
        'account_evidence_required': account_evidence, 'availability_evidence_required': availability_evidence,
        'closure_required': 'AUTHORIZED_EXACTLY_ONCE_CLOSE_WITH_REFERENCE',
    }
    return right, evidence


def prepare(files):
    previous = previous_module(files[R42_CODE])
    try:
        prior = previous.keyed(read_rows(files[PRIOR], PRIOR), RIGHT_KEY, 'prior')
        strict = previous.keyed(read_rows(files[QUEUE], QUEUE, strict_only=True), RIGHT_KEY, 'strict')
        tickets = previous.keyed(read_rows(files[TICKETS], TICKETS), ('model', 'signal', 'security_id'), 'tickets')
        books = binding_by_book(tickets)
        require(len(prior) == 18 and {key[0] for key in prior} == set(books) and prior.keys() == strict.keys(),
                'rights:coverage')
        rights, evidence = [], []
        for model, k in books.items():
            positions, archived = read_account(files[ACCOUNTS[model]], k, previous)
            events = sorted((issue, origin) for book, issue, origin in prior if book == model)
            require(len(events) == 6 and FE in events and set(events) == archived.keys(), f'account:rights_coverage:{model}')
            for issue, origin in events:
                key = model, issue, origin
                row, proof = audit_right(prior[key], strict[key], archived[(issue, origin)], positions.get(issue),
                                         tickets.get((model, SIGNAL, issue)), k, previous)
                rights.append(row)
                evidence.append(proof)
        return rights, evidence
    except Refusal:
        raise
    except previous.Refusal as error:
        raise Refusal(error.status, str(error).partition(': ')[2]) from error
    except (ValueError, KeyError, TypeError, ArithmeticError, csv.Error) as error:
        raise Refusal('STOP', 'invalid_or_contradictory_input') from error


def write_csv(path, fields, rows):
    with path.open('w', encoding='utf-8', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def build(root, output):
    rights, evidence = prepare(read_pinned(root))
    output.mkdir(parents=True, exist_ok=False)
    write_csv(output / 'rights.csv', RIGHTS_FIELDS, rights)
    write_csv(output / 'evidence.csv', EVIDENCE_FIELDS, evidence)
    write_csv(output / 'input_versions.csv', ('path', 'sha256'),
              ({'path': path, 'sha256': sha} for path, sha in sorted(PINS.items())))
    names = ('evidence.csv', 'input_versions.csv', 'rights.csv')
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
