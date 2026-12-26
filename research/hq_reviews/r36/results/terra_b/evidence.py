"""Сверка только совпадающих событий D20 и открытых прав на 28 февраля"""

import csv
from fractions import Fraction
import hashlib
import io
from pathlib import Path

D20 = 'research/individual_d20/dividend_register.csv'
PRIOR = 'research/hq_reviews/r34/results/terra_b/output/prior.csv'
INPUT_PINS = {
    D20: 'effea13d5fad42ad94e630237e128306a85070d29a2cda28980dd0e7bd09e4c4',
    PRIOR: 'caaa166d629aab38b652b79a4255a151a4687a1454656d55db41b9bb2ad72c08',
}
FE = 'CUSIP.337932107'
PFE = 'CUSIP.717081103'
DETAIL_FIELDS = ('identity_status', 'ex_scope', 'scheduled_pay_date', 'gross_per_historical_share',
                 'terms_status', 'terms_source', 'issuer_paid_date', 'issuer_paid_source', 'issuer_paid_period',
                 'issuer_paid_period_source', 'account_credit_date_time', 'account_credit_scope',
                 'account_credit_source', 'available_date_time', 'available_amount', 'available_currency',
                 'first_unknown', 'unlock_condition')


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def read_pinned(root, path, digest):
    try:
        raw = (root / path).read_bytes()
    except OSError as error:
        raise ValueError('input_unavailable:' + path) from error
    require(sha(raw) == digest, 'input_hash_mismatch:' + path)
    return raw


def csv_rows(raw):
    reader = csv.DictReader(io.StringIO(raw.decode('utf-8'), newline=''), strict=True)
    require(reader.fieldnames and len(set(reader.fieldnames)) == len(reader.fieldnames), 'invalid_csv_header')
    result = list(reader)
    require(all(None not in row and None not in row.values() for row in result), 'invalid_csv_record')
    return result


def select_d20(raw, requested):
    """Использовать только строки с точным CUSIP и датой события"""
    reader = csv.DictReader(io.StringIO(raw.decode('utf-8'), newline=''), strict=True)
    fields = {'security_id', 'ex_date', *DETAIL_FIELDS}
    require(reader.fieldnames and fields.issubset(reader.fieldnames)
            and len(reader.fieldnames) == len(set(reader.fieldnames)), 'invalid_d20_header')
    found = {}
    while True:
        line = reader.line_num + 1
        try:
            row = next(reader)
        except StopIteration:
            break
        require(None not in row and None not in row.values(), 'invalid_d20_record')
        key = row['security_id'], row['ex_date']
        if key not in requested:
            continue
        require(key not in found, 'ambiguous_d20_match:' + '|'.join(key))
        found[key] = (line, {name: row[name] or 'UNKNOWN' for name in DETAIL_FIELDS})
    return found


def _known(value):
    return value not in ('', 'UNKNOWN', 'NOT_APPLICABLE', None)


def _comparison(first, second, *, amount=False):
    if not _known(first) or not _known(second):
        return 'UNKNOWN'
    try:
        same = Fraction(first) == Fraction(second) if amount else first == second
    except (ValueError, TypeError, ZeroDivisionError):
        return 'INVALID_STOP'
    return 'MATCH' if same else 'MISMATCH_STOP'


def _requirements(event, previous, d20, checked):
    need = []
    if d20 is None:
        need.append('ISSUER_PLAN_SOURCE_NOT_CONFIRMED_IN_D20' if checked else 'ISSUER_PLAN_SOURCE_NOT_CHECKED_IN_D20')
    elif 'NO_RAW' in d20['terms_status']:
        need.append('ISSUER_ORIGINAL_DECLARATION_OR_CERTIFIED_COPY')
    if d20 is not None and (_comparison(event['planned_date'], d20['scheduled_pay_date']) == 'MISMATCH_STOP'
                            or _comparison(event['cash_per_share_usd'], d20['gross_per_historical_share'],
                                           amount=True) in ('MISMATCH_STOP', 'INVALID_STOP')):
        need.append('RESOLVE_SOURCE_CONFLICT_BEFORE_CLOSURE')
    if event['planned_date'] == 'UNKNOWN' or event['cash_per_share_usd'] == 'UNKNOWN':
        need.append('RECONCILE_SOURCE_STOP_WITH_D20_TERMS' if d20 else 'EVENT_TYPE_RATE_AND_PLANNED_DATE')
    if event['event_type'] == 'splits':
        need.append('DISTRIBUTION_COMPONENTS_AND_SHARE_BASIS')
    need.append('ISSUER_OR_AGENT_ACTUAL_DATE_AMOUNT_REFERENCE')
    if previous is None:
        need.append('ACCOUNT_IDENTITY_AND_ENTITLEMENT_UNKNOWN')
        need.append('ACCOUNT_SPECIFIC_CREDIT_DATE_TIME_AND_AMOUNT')
    elif Fraction(previous['amount_usd']) == 0:
        need.append('ACCOUNT_SPECIFIC_ZERO_RIGHT_RECONCILIATION_AND_AUTHORIZED_CLOSURE')
        need.append('NO_NONZERO_TRANSFER_INFERRED')
    else:
        need.append('ACCOUNT_SPECIFIC_CREDIT_DATE_TIME_AND_AMOUNT')
    if previous is None or Fraction(previous['amount_usd']) != 0:
        need.append('ACTUAL_AVAILABLE_DATE_TIME_AND_AMOUNT')
    need.append('EXACTLY_ONCE_ATOMIC_CLOSE_WITH_REFERENCE')
    return '|'.join(need)


def _record(kind, event, previous, match, checked, models):
    detail = match[1] if match else None
    if detail is None:
        detail = {name: 'UNKNOWN' for name in DETAIL_FIELDS}
    plan_comparison = _comparison(event['planned_date'], detail['scheduled_pay_date'])
    rate_comparison = _comparison(event['cash_per_share_usd'], detail['gross_per_historical_share'], amount=True)
    return dict(record_type=kind, signal=event['signal'], origin=event['origin'], security_id=event['security_id'],
                symbol=event['symbol'], event_type=event['event_type'], source_status=event['source_status'],
                source_usability=event['source_usability'], cash_per_share_usd=event['cash_per_share_usd'],
                planned_date=event['planned_date'],
                calendar_class=event['calendar_class'], previous_session=event['previous_session'],
                next_session=event['next_session'],
                open_28feb_models='|'.join(m for m in 'HBM' if m in models) or 'NO_MATCH_IN_PRIOR',
                model=previous['model'] if previous else 'NOT_EVALUATED',
                open_quantity=previous['quantity_before'] if previous else 'NOT_EVALUATED',
                open_amount_usd=previous['amount_usd'] if previous else 'NOT_EVALUATED',
                prior_open_status=previous['status_at_2020_02_28'] if previous else 'NOT_EVALUATED',
                book_reachability=previous['book_reachability'] if previous else 'NOT_EVALUATED',
                book_stop_reason=previous['book_stop_reason'] if previous else 'NOT_EVALUATED',
                d20_match='MATCH' if match else ('NOT_FOUND_IN_D20' if checked else 'NOT_CHECKED'),
                d20_source=(f'{D20}:L{match[0]}' if match else 'UNKNOWN'),
                d20_identity_status=detail['identity_status'], d20_ex_scope=detail['ex_scope'],
                d20_issuer_terms_status=detail['terms_status'], d20_issuer_terms_source=detail['terms_source'],
                d20_planned_date=detail['scheduled_pay_date'], d20_gross_per_share=detail['gross_per_historical_share'],
                d20_plan_comparison=plan_comparison, d20_rate_comparison=rate_comparison,
                d20_issuer_paid_date=detail['issuer_paid_date'], d20_issuer_paid_source=detail['issuer_paid_source'],
                d20_issuer_paid_period=detail['issuer_paid_period'],
                d20_issuer_period_source=detail['issuer_paid_period_source'],
                d20_account_credit_date_time=detail['account_credit_date_time'],
                d20_account_credit_scope=detail['account_credit_scope'], d20_account_credit_source=detail['account_credit_source'],
                d20_available_date_time=detail['available_date_time'], d20_available_amount=detail['available_amount'],
                d20_available_currency=detail['available_currency'], d20_first_unknown=detail['first_unknown'],
                d20_unlock_condition=detail['unlock_condition'],
                actual_account_credit='UNKNOWN', actual_cash_available='UNKNOWN',
                missing_confirmations=_requirements(event, previous, match[1] if match else None, checked))


def analyze(calendar_rows, excluded, prior_rows, d20_raw):
    """Разделить события, неизвестные сроки и конкретные открытые права"""
    by_key = {}
    for event in calendar_rows:
        key = event['security_id'], event['origin']
        require(key not in by_key, 'duplicate_event_identity:' + '|'.join(key))
        by_key[key] = event
    prior_keys, models_by_key = set(), {}
    for previous in prior_rows:
        key = previous['security_id'], previous['origin']
        identity = previous['model'], *key
        require(identity not in prior_keys, 'duplicate_open_right:' + '|'.join(identity))
        prior_keys.add(identity)
        models_by_key.setdefault(key, set()).add(previous['model'])
        require(previous['model'] in ('H', 'B', 'M') and key in by_key
                and previous['status_at_2020_02_28'] == 'OPEN', 'unmatched_open_right:' + '|'.join(identity))
        event = by_key[key]
        require(event['symbol'] == previous['symbol'] and event['planned_date'] == previous['planned_date']
                and event['cash_per_share_usd'] != 'UNKNOWN', 'open_right_event_mismatch:' + '|'.join(identity))
        require(previous['planned_session'] == ('YES' if event['calendar_class'] == 'ON_SESSION' else 'NO'),
                'open_right_session_mismatch:' + '|'.join(identity))
        qty = previous['quantity_before']
        require(qty.isdigit() and str(int(qty)) == qty
                and Fraction(previous['amount_usd']) == int(qty) * Fraction(event['cash_per_share_usd']),
                'open_right_amount_mismatch:' + '|'.join(identity))
    require(len(prior_rows) == 18 and all(sum(p['model'] == model for p in prior_rows) == 6 for model in 'HBM'),
            'open_right_coverage_mismatch')
    between = [r for r in calendar_rows if r['calendar_class'] == 'BETWEEN_SESSIONS']
    unresolved = [r for r in calendar_rows if r['calendar_class'] == 'UNKNOWN']
    require(len(between) == 4 and len(unresolved) == 13 and len(excluded) == 1, 'event_gap_coverage_mismatch')
    requested = {(r['security_id'], r['origin']) for r in between}
    requested.update((p['security_id'], p['origin']) for p in prior_rows)
    requested.update((r['security_id'], r['origin']) for r in unresolved)
    matched = select_d20(d20_raw, requested)
    output = []
    for event in between:
        key = event['security_id'], event['origin']
        output.append(_record('BETWEEN_EVENT', event, None, matched.get(key), True, models_by_key.get(key, ())))
    for event in unresolved:
        key = event['security_id'], event['origin']
        output.append(_record('UNKNOWN_PLAN_EVENT', event, None, matched.get(key), True, models_by_key.get(key, ())))
    for event in excluded:
        item = dict(event, calendar_class='UNRESOLVED_SPLIT', previous_session='UNKNOWN', next_session='UNKNOWN')
        key = event['security_id'], event['origin']
        output.append(_record('UNRESOLVED_SPLIT_EVENT', item, None, None, False, models_by_key.get(key, ())))
    for previous in prior_rows:
        key = previous['security_id'], previous['origin']
        output.append(_record('OPEN_RIGHT', by_key[key], previous, matched.get(key), True, models_by_key[key]))
    return output


def compute(root, calendar):
    root = Path(root).resolve()
    inputs = {path: read_pinned(root, path, digest) for path, digest in INPUT_PINS.items()}
    rows = analyze(calendar['rows'], calendar['excluded'], csv_rows(inputs[PRIOR]), inputs[D20])
    return dict(rows=rows, input_versions=dict(sorted(INPUT_PINS.items())))
