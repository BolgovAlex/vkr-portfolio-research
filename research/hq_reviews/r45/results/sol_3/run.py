#!/usr/bin/env python3
"""Сроки старых прав и проверка состава свидетельств о новых событиях"""

import csv
import hashlib
import io
import json
import re
import sys
from datetime import date, datetime
from fractions import Fraction
from pathlib import Path


REQUEST = 'research/hq_reviews/r45/inputs/request.json'
KIT = 'research/hq_reviews/r45/inputs/kit.csv'
CONTROL_PINS = {
    REQUEST: 'aeb39bb2a793831b960456a08885f4bc94908911a4830ec16af2c719c4265e74',
    KIT: '5a310447b127f306d7ab871b1c244582ece4cf8b2e0c2f271c95d83e727a05d2',
}
PRIOR = 'research/hq_reviews/r34/results/terra_b/output/prior.csv'
R43_RIGHTS = 'research/hq_reviews/r43/results/sol_3/output/rights.csv'
PREFLIGHT = 'research/hq_reviews/r44/inputs/preflight.csv'
MODELS = ('H', 'B', 'M')
ACCOUNTS = {model: f'research/hq_reviews/r34/inputs/{model}.account.json' for model in MODELS}
ROLE_PATHS = (PRIOR, R43_RIGHTS, PREFLIGHT, *ACCOUNTS.values())
SIGNAL, BOUNDARY = '2020-02-28', '2020-03-02'
K = ('model', 'signal', 'account_sha256', 'queue_sha256', 'targets_sha256')
RIGHT_KEY = ('model', 'security_id', 'origin')
FIELDS = (*K, 'security_id', 'origin', 'planned_date', 'amount_usd', 'blocks_transition', 'actual_credit', 'actual_available')
ACTUALS = ('payment_date', 'actual_credit', 'cash_available_date', 'cash_available_amount')
RULES = {
    'TRADING_DAY': {
        'blocks_transition': {'FUTURE': 'NO', 'AT_BOUNDARY': 'NO', 'OVERDUE': 'YES'},
        'before_trade': {'FUTURE': 'PRESERVE_OPEN', 'AT_BOUNDARY': 'PRESERVE_OPEN', 'OVERDUE': 'STOP_OPEN_OVERDUE'},
        'proposed_after_trade': 'CLOSE_ONCE_IF_SESSION_REACHED_AND_ACCOUNT_CREDIT_CONFIRMED',
        'proposed_cash_after': 'ADMIT_ONLY_WITH_ACCOUNT_AVAILABILITY_AND_APPROVED_PHASE',
        'proposed_retry_condition': 'OPEN_AND_NEW_CREDIT_OR_AVAILABILITY_EVIDENCE',
    },
    'NON_TRADING_DAY': {
        'blocks_transition': {'FUTURE': 'NO', 'AT_BOUNDARY': 'YES', 'OVERDUE': 'YES'},
        'before_trade': {'FUTURE': 'PRESERVE_OPEN', 'AT_BOUNDARY': 'STOP_NO_PAY_SESSION', 'OVERDUE': 'STOP_OPEN_OVERDUE'},
        'proposed_after_trade': 'KEEP_OPEN_OR_CLOSE_UNDER_SEPARATELY_APPROVED_TIMING',
        'proposed_cash_after': 'KEEP_ZERO_OR_APPLY_ONLY_UNDER_APPROVED_TIMING_AND_AVAILABILITY',
        'proposed_retry_condition': 'OPEN_AND_VERIFIED_ACCOUNT_EVIDENCE_OR_APPROVED_ALTERNATIVE',
    },
    'UNPROVEN_DUE': {
        'blocks_transition': {'UNKNOWN': 'UNKNOWN'},
        'before_trade': {'UNKNOWN': 'PRESERVE_OPEN_STOP_PENDING_DUE_EVIDENCE'},
        'proposed_after_trade': 'PRESERVE_OPEN_NO_POSTING_UNTIL_DUE_EVIDENCE',
        'proposed_cash_after': 'ZERO_WHILE_DUE_AND_AVAILABILITY_UNCONFIRMED',
        'proposed_retry_condition': 'OPEN_AND_VERIFIED_DUE_DATE_AND_CALENDAR',
    },
}
SCOPE_FIELDS = ('market', 'calendar_ref', 'window_start_exclusive', 'window_end_inclusive',
                'knowledge_cutoff', 'security_ids', 'event_types')
CERT_FIELDS = ('scope', 'source_ref', 'source_version', 'source_as_of', 'source_sha256', 'attestation_ref',
               'complete', 'event_count', 'event_keys_sha256', 'empty_confirmed')
EVENT_FIELDS = ('security_id', 'event_type', 'event_id', 'effective_date')


class Refusal(ValueError):
    """Статус отказа до формирования пакета"""

    def __init__(self, status, reason):
        super().__init__(f'{status}: {reason}')
        self.status = status


def require(condition, reason):
    if not condition:
        raise Refusal('STOP', reason)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf-8')


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, f'duplicate_json_key:{key}')
        result[key] = value
    return result


def read_csv(raw, label):
    reader = csv.DictReader(io.StringIO(raw.decode('utf-8'), newline=''), strict=True)
    header = reader.fieldnames
    require(header and len(header) == len(set(header)), f'{label}:invalid_header')
    rows = list(reader)
    require(all(None not in row and None not in row.values() for row in rows), f'{label}:invalid_row')
    return rows


def keyed(rows, fields, label):
    result = {}
    for row in rows:
        key = tuple(row[field] for field in fields)
        require(all(isinstance(value, str) and value for value in key), f'{label}:invalid_key')
        require(key not in result, f'{label}:duplicate_key:{"/".join(key)}')
        result[key] = row
    return result


def hash_string(value):
    return isinstance(value, str) and re.fullmatch(r'[0-9a-f]{64}', value) is not None


def check_request(request, kit):
    require(request['models'] == list(MODELS) and (request['market'], request['signal'], request['boundary']) ==
            ('US', SIGNAL, BOUNDARY), 'request:scope_or_boundary')
    require((request['scope'], request['policy'], request['event_coverage'], request['authorization'],
             request['transition'], request['submission']) ==
            ('PREPARATION_ONLY', 'STRICT', 'UNKNOWN', 'NOT_GRANTED', 'STOP', 'STOP'), 'request:status')
    fields = ('allowed_new_observations', 'allowed_optimizations', 'allowed_trades', 'annual_slots_granted', 'price_reads')
    require(all(type(request[field]) is int and request[field] == 0 for field in fields), 'request:nonzero_budget')
    listed = keyed(kit, ('path',), 'kit')
    pins = {path: row['sha256'] for (path,), row in listed.items()}
    require(len(pins) == 11 and pins == request['inputs'] and all(hash_string(sha) for sha in pins.values())
            and set(ROLE_PATHS) <= pins.keys(), 'kit:coverage_or_hash')
    return {path: pins[path] for path in ROLE_PATHS}


def read_pinned(root, pins):
    files = {}
    for path, sha in pins.items():
        try:
            raw = (root / path).read_bytes()
        except OSError as error:
            raise Refusal('UNKNOWN', f'input_unavailable:{path}') from error
        require(digest(raw) == sha, f'input_hash_mismatch:{path}')
        files[path] = raw
    return files


def load(root):
    control = read_pinned(root, CONTROL_PINS)
    request = json.loads(control[REQUEST], object_pairs_hook=unique_object)
    pins = check_request(request, read_csv(control[KIT], 'kit'))
    return request, read_pinned(root, pins), CONTROL_PINS | pins


def iso_day(text):
    candidate = date.fromisoformat(text)
    require(candidate.isoformat() == text, 'invalid_iso_date')
    return candidate


def classify_timing(planned_date, planned_session, boundary):
    """Проверить вклад срока права в допуск без движения денег"""
    cutoff = iso_day(boundary)
    if planned_date in ('', 'UNKNOWN') or planned_session == 'UNKNOWN':
        situation, timing = 'UNPROVEN_DUE', 'UNKNOWN'
    else:
        planned = iso_day(planned_date)
        require(planned_session in ('YES', 'NO'), 'invalid_planned_session')
        situation = 'TRADING_DAY' if planned_session == 'YES' else 'NON_TRADING_DAY'
        timing = 'FUTURE' if planned > cutoff else 'OVERDUE' if planned < cutoff else 'AT_BOUNDARY'
    rule = RULES[situation]
    return {
        'situation': situation, 'timing': timing, 'blocks_transition': rule['blocks_transition'][timing],
        'before_trade': rule['before_trade'][timing], 'free_cash_delta_before_usd': '0',
    }


def read_account(raw, binding):
    model = binding['model']
    require(digest(raw) == binding['account_sha256'], f'account:byte_version:{model}')
    account = json.loads(raw, object_pairs_hook=unique_object)
    require(account['model'] == model and account['as_of'] == SIGNAL and account['complete'] is True,
            f'account:context:{model}')
    snapshot = {key: value for key, value in account.items() if key != 'sha256'}
    require(digest(canonical(snapshot)) == account['sha256'], f'account:snapshot_version:{model}')
    rights = keyed(account['rights'], RIGHT_KEY[1:], f'account:rights:{model}')
    paid = {tuple(key) for key in account['paid_rights']}
    require(rights.keys().isdisjoint(paid), f'account:open_and_paid:{model}')
    return rights


def prepare_rights(request, files):
    try:
        prior = keyed(read_csv(files[PRIOR], 'prior'), RIGHT_KEY, 'prior')
        previous = keyed(read_csv(files[R43_RIGHTS], 'r43'), RIGHT_KEY, 'r43')
        preflight = keyed(read_csv(files[PREFLIGHT], 'preflight'), ('model',), 'preflight')
        require(len(prior) == 18 and prior.keys() == previous.keys() and {key[0] for key in prior} == set(MODELS),
                'rights:coverage')
        require(preflight.keys() == {(model,) for model in MODELS}, 'preflight:coverage')
        out = []
        for model in MODELS:
            binding = preflight[(model,)]
            require(binding['signal'] == request['signal'] and binding['transition'] == request['transition']
                    and binding['submission'] == request['submission'] and binding['price_reads'] == str(request['price_reads'])
                    and all(hash_string(binding[field]) for field in K[2:]), f'preflight:context:{model}')
            rights = read_account(files[ACCOUNTS[model]], binding)
            events = sorted((issue, origin) for book, issue, origin in prior if book == model)
            require(len(events) == 6 and events == sorted(rights) and binding['open_rights'] == str(len(events)),
                    f'account:open_keys:{model}')
            blocked = 0
            for issue, origin in events:
                key = model, issue, origin
                archived, row, r43 = rights[(issue, origin)], prior[key], previous[key]
                require(iso_day(origin) <= iso_day(request['signal']) and row['status_at_2020_02_28'] == 'OPEN'
                        and all(row[field] == 'UNKNOWN' for field in ACTUALS), f'prior:open_or_actual:{key}')
                plan, amount = row['planned_date'], row['amount_usd']
                require(archived['planned'] == plan == r43['planned_date']
                        and re.fullmatch(r'[0-9]+(?:\.[0-9]+)?', amount) and amount == r43['amount_usd']
                        and Fraction(amount) == Fraction(archived['amount']), f'rights:plan_or_amount:{key}')
                timing = classify_timing(plan, row['planned_session'], request['boundary'])
                block = timing['blocks_transition']
                require(block in ('YES', 'NO') and r43['action'] == ('STOP' if block == 'YES' else 'PRESERVE')
                        and (r43['actual_credit'], r43['actual_available']) == ('UNKNOWN', 'UNKNOWN')
                        and all(r43[field] == binding[field] for field in K), f'r43:status_or_version:{key}')
                blocked += block == 'YES'
                out.append({**{field: binding[field] for field in K}, 'security_id': issue, 'origin': origin,
                            'planned_date': plan, 'amount_usd': amount, 'blocks_transition': block,
                            'actual_credit': 'UNKNOWN', 'actual_available': 'UNKNOWN'})
            require(binding['blocking_rights'] == str(blocked), f'preflight:blocking_count:{model}')
        return out
    except Refusal:
        raise
    except (ValueError, KeyError, TypeError, ArithmeticError, csv.Error) as error:
        raise Refusal('STOP', 'invalid_or_contradictory_rights_input') from error


def event_keys_hash(rows):
    ordered = sorted(tuple(row[field] for field in EVENT_FIELDS) for row in rows)
    return digest(canonical(ordered))


def timestamp(text):
    parsed = datetime.fromisoformat(text)
    require(parsed.utcoffset() is not None, 'missing_time_zone')
    return parsed


def unknown_coverage(reason):
    return {'event_coverage': 'UNKNOWN', 'event_count': 'UNKNOWN', 'reason': reason}


def assess_coverage(scope, certificate, rows):
    """Проверка структуры свидетельства, без доступа к источнику и допуска"""
    if certificate is None:
        return unknown_coverage('NO_ATTESTATION')
    try:
        require(isinstance(scope, dict) and set(scope) == set(SCOPE_FIELDS), 'INCOMPLETE_SCOPE')
        require(scope['market'] == 'US' and isinstance(scope['calendar_ref'], str) and scope['calendar_ref'].strip(),
                'INCOMPLETE_SCOPE')
        start = iso_day(scope['window_start_exclusive'])
        end = iso_day(scope['window_end_inclusive'])
        require(start < end, 'INCOMPLETE_SCOPE')
        cutoff = timestamp(scope['knowledge_cutoff'])
        for name in ('security_ids', 'event_types'):
            values = scope[name]
            require(isinstance(values, list) and values and all(isinstance(v, str) and v.strip() for v in values)
                    and len(values) == len(set(values)), 'INCOMPLETE_SCOPE')
        require(isinstance(certificate, dict) and set(certificate) == set(CERT_FIELDS), 'INCOMPLETE_ATTESTATION')
        require(certificate['scope'] == scope and certificate['complete'] is True, 'ATTESTATION_SCOPE_OR_COVERAGE')
        require(all(isinstance(certificate[field], str) and certificate[field].strip()
                    for field in ('source_ref', 'source_version', 'attestation_ref'))
                and hash_string(certificate['source_sha256'])
                and timestamp(certificate['source_as_of']) <= cutoff, 'SOURCE_PROVENANCE_OR_CUTOFF')
        require(isinstance(rows, list) and type(certificate['event_count']) is int
                and certificate['event_count'] == len(rows), 'EVENT_COUNT_MISMATCH')
        seen = set()
        for row in rows:
            require(isinstance(row, dict) and set(row) == set(EVENT_FIELDS)
                    and all(isinstance(value, str) and value.strip() for value in row.values()), 'INVALID_EVENT_KEY')
            key = tuple(row[field] for field in EVENT_FIELDS[:3])
            require(key not in seen, 'DUPLICATE_EVENT_KEY')
            seen.add(key)
            require(row['security_id'] in scope['security_ids'] and row['event_type'] in scope['event_types']
                    and start < iso_day(row['effective_date']) <= end, 'EVENT_OUTSIDE_SCOPE')
        require(certificate['event_keys_sha256'] == event_keys_hash(rows), 'EVENT_KEYS_HASH_MISMATCH')
        require(certificate['empty_confirmed'] is (not rows), 'EMPTY_ASSERTION_MISMATCH')
    except Refusal as error:
        return unknown_coverage(str(error).partition(': ')[2])
    except (KeyError, TypeError, ValueError, OverflowError):
        return unknown_coverage('INVALID_COVERAGE_EVIDENCE')
    return {'event_coverage': 'COMPLETE_NONEMPTY' if rows else 'COMPLETE_EMPTY', 'event_count': len(rows),
            'reason': 'STRUCTURAL_CHECK_ONLY'}


def coverage_spec(request):
    status = assess_coverage(None, None, [])
    require(status['event_coverage'] == request['event_coverage'], 'request:coverage_conflict')
    return {
        'current': {**status, **{field: request[field] for field in
                               ('market', 'signal', 'boundary', 'scope', 'authorization', 'transition', 'price_reads')}},
        'proposed_attestation_contract': {
            'status': 'PROPOSAL_ONLY', 'scope_fields': SCOPE_FIELDS, 'certificate_fields': CERT_FIELDS,
            'event_fields': EVENT_FIELDS, 'event_identity': EVENT_FIELDS[:3],
            'scope_basis': 'PREAPPROVED_CALENDAR_RELEVANT_ISSUES_AND_EVENT_TYPES_INDEPENDENT_OF_RETURNED_ROWS',
            'source_basis': 'AUTHORITATIVE_VERSIONED_EXTRACT_AND_VERIFIED_COMPLETE_SCOPE_ATTESTATION',
            'event_keys_sha256': 'SHA-256_OF_UTF8_COMPACT_JSON_ARRAY_OF_SORTED_EVENT_FIELD_TUPLES',
            'empty_acceptance': 'COMPLETE_ATTESTATION_EXPLICIT_EMPTY_AND_ZERO_COUNT_AND_EMPTY_KEYS_HASH',
            'limits': 'STRUCTURE_ONLY_SEPARATE_SOURCE_AUTHORITY_ACCOUNT_ENTITLEMENT_AND_AUTHORIZATION',
        },
    }


def write_json(path, value):
    path.write_text(json.dumps(value, sort_keys=True, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def write_csv(path, fields, rows):
    with path.open('w', encoding='utf-8', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def build(root, output):
    request, files, pins = load(root)
    rights = prepare_rights(request, files)
    coverage = coverage_spec(request)
    rules = {
        'current_policy': request['policy'], 'current_transition': request['transition'],
        'deadline_gate': 'STRICT_SCHEDULE_ONLY_R45_NO_TRADING_OR_POSTING',
        'post_trade_and_retry_rules': 'PROPOSAL_ONLY_SEPARATE_APPROVAL_REQUIRED',
        'right_key': RIGHT_KEY, 'paid_or_duplicate_key': 'STOP_NO_SECOND_MOVEMENT',
        'incoming_evidence': {
            'OPEN_KEY': 'MATCH_EVIDENCE_TO_EXISTING_RIGHT_WITHOUT_CREATING_ANOTHER',
            'CLOSED_KEY': 'STOP_NO_SECOND_MOVEMENT',
            'NEW_ORIGIN_IN_APPROVED_SCOPE': 'CHECK_CENSUS_AND_ACCOUNT_ENTITLEMENT_BEFORE_NEW_RIGHT',
            'UNRESOLVED_IDENTITY_OR_ORIGIN': 'UNKNOWN_STOP',
        },
        'free_cash_delta_before_usd': '0', 'rules': RULES,
    }
    output.mkdir(parents=True, exist_ok=False)
    write_csv(output / 'rights.csv', FIELDS, rights)
    write_json(output / 'right_rules.json', rules)
    write_json(output / 'event_coverage.json', coverage)
    versions = ({'path': path, 'sha256': sha} for path, sha in sorted(pins.items()))
    write_csv(output / 'input_versions.csv', ('path', 'sha256'), versions)
    names = ('event_coverage.json', 'input_versions.csv', 'right_rules.json', 'rights.csv')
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
