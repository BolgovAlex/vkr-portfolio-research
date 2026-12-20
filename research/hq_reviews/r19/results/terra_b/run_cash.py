#!/usr/bin/env python3
"""R19 Terra B: общая сетка условных кассовых запасов"""
import argparse
from collections import Counter
import csv
from decimal import Decimal, InvalidOperation
import hashlib
import io
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[5]
HERE = Path(__file__).resolve().parent
HQ = '3a10cbb6ce77641b5bd4973550cb4a222263ed6e'
SOURCE = '727361fafa4d591a7cccd5f6d6c50b38ee9994e1'
PROTOCOL_SHA = '50d503c1e3dcd251a02fce529dc2053ab4f4892811897a6bc97c1c3d04989e0d'
MANIFEST_SHA = 'd3f9dd6cf25d4a3244c02ef408dfa62f5ff911aed630dd00ca0f0bb3e546b82c'
INPUTS = {
    'HQ_REVIEW_R19.md': ('research/hq_reviews/r19/HQ_REVIEW_R19.md', 'ee5b1bde81d39c70925bf0394ba814ff5a754f5af789941cb5045a4717d8a28a'),
    'README.md': ('research/hq_reviews/r19/README.md', '5b3ecdb90d6825317ca71915ad2eddeaac09f3af9c57bd978a79471cf778d5dd'),
    'sources.csv': ('research/hq_reviews/r19/sources.csv', '087cc0b96467efd3980941ad20ef2b473d25e5bd4147e19d4b1cf2ce150d1d84'),
    'cash.csv': ('research/hq_reviews/r18/cash.csv', 'a0d36596b923faeafa8f387e7f026c29e4258c770239a5c332112194c22c916f'),
    'cash_ledger.csv': ('research/individual_d23/cash_ledger.csv', 'fd165f58514d102ddecb63376c73604fbe11151dc687f9b5984575ddf5c3041d'),
    'cash_variants.csv': ('research/individual_d23/cash_variants.csv', 'dac36fc53fd7c7583f78e23de59a20d349aff697e2e0e04224ab7bcfef6dd03d'),
}
UNKNOWN = 'UNKNOWN'
SERIES = ('B', 'C', 'D')
POLICY = {'B': 'B', 'C': 'H', 'D': 'M'}
DELAYS = (0, 1, 5, 20)
SCOPES = ('ALL', 'CONSISTENT')
BUDGETS = tuple(range(31))
SHIFTS = tuple(range(-3, 4))
UNIT = Decimal('0.000001')
SIGNALS = ('2019-12-31', '2020-01-31', '2020-02-28', '2020-03-31', '2020-04-30', '2020-05-29',
           '2020-06-30', '2020-07-31', '2020-08-31', '2020-09-30', '2020-10-30', '2020-11-30')


class StopError(Exception):
    def __init__(self, phase, key, field, expected, actual, checked=0):
        super().__init__(phase + ': ' + field)
        self.detail = {'phase': phase, 'key': list(key) if isinstance(key, tuple) else key,
                       'field': field, 'expected': str(expected), 'actual': str(actual), 'checked_before': checked}


def require_equal(expected, actual, phase, key, field, checked=0):
    if expected != actual:
        raise StopError(phase, key, field, expected, actual, checked)


def require_coverage(expected, actual, label):
    missing, extra = sorted(expected - actual), sorted(actual - expected)
    if missing:
        raise StopError('coverage', missing[0], label, 'present', 'missing')
    if extra:
        raise StopError('coverage', extra[0], label, 'absent', 'unexpected')


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def rows(raw):
    return list(csv.DictReader(io.StringIO(raw.decode('utf-8-sig'))))


def csv_bytes(records, fields=None):
    if not records and fields is None:
        raise StopError('output', '', 'empty CSV schema', 'explicit schema', 'missing')
    out = io.StringIO(newline='')
    writer = csv.DictWriter(out, fieldnames=list(records[0]) if records else fields, lineterminator='\n')
    writer.writeheader()
    writer.writerows(records)
    return out.getvalue().encode()


def usd(value):
    if value is None:
        return UNKNOWN
    if value == 0:
        value = abs(value)
    quantized = value.quantize(UNIT)
    require_equal(value, quantized, 'output', '', 'precision')
    return format(quantized, 'f')


def decimal(value):
    if value in ('', UNKNOWN, None):
        return None
    try:
        amount = Decimal(value)
    except InvalidOperation:
        raise StopError('input', '', 'decimal', 'finite number or UNKNOWN', value)
    if not amount.is_finite():
        raise StopError('input', '', 'decimal', 'finite number or UNKNOWN', value)
    return amount


def flag(value):
    return UNKNOWN if value is None else 'YES' if value else 'NO'


def unique(rows_in, fields, label):
    result = {}
    for i, row in enumerate(rows_in):
        key = tuple(row[name] for name in fields)
        if key in result:
            raise StopError('input', key, label + ' duplicate', 'unique', 'duplicate', i)
        result[key] = row
    return result


def load_inputs():
    manifest_bytes = (HERE / 'inputs.json').read_bytes()
    require_equal(MANIFEST_SHA, sha(manifest_bytes), 'hash', 'inputs.json', 'sha256')
    require_equal(PROTOCOL_SHA, sha((HERE / 'PROTOCOL.md').read_bytes()), 'hash', 'PROTOCOL.md', 'sha256')
    manifest = json.loads(manifest_bytes)
    require_equal(set(INPUTS), set(manifest), 'hash', 'inputs.json', 'names')
    result = {}
    try:
        for name, (path, expected_hash) in INPUTS.items():
            pin = manifest[name]
            require_equal(path, pin.get('path'), 'hash', name, 'path')
            require_equal(HQ, pin.get('revision'), 'hash', name, 'revision')
            if name in ('cash.csv', 'cash_ledger.csv', 'cash_variants.csv'):
                require_equal(SOURCE, pin.get('source_revision'), 'hash', name, 'source revision')
            try:
                raw = (ROOT / path).read_bytes()
            except FileNotFoundError:
                raise StopError('hash', name, 'file', 'present', 'missing')
            require_equal(expected_hash, sha(raw), 'hash', name, 'sha256')
            require_equal(expected_hash, pin.get('sha256'), 'hash', name, 'manifest sha256')
            require_equal(pin.get('bytes'), len(raw), 'hash', name, 'bytes')
            result[name] = raw
    except StopError as error:
        error.verified_raw = dict(result)
        raise
    try:
        selected = {row['path']: row for row in rows(result['sources.csv']) if row['chat'] == 'Terra B'}
        paths = {INPUTS[name][0] for name in ('cash.csv', 'cash_ledger.csv', 'cash_variants.csv')}
        require_equal(paths, set(selected), 'inventory', 'Terra B', 'source paths')
        for name in ('cash.csv', 'cash_ledger.csv', 'cash_variants.csv'):
            path, digest = INPUTS[name]
            require_equal(SOURCE, selected[path]['revision'], 'inventory', path, 'revision')
            require_equal(digest, selected[path]['sha256'], 'inventory', path, 'sha256')
    except StopError as error:
        error.verified_raw = dict(result)
        raise
    return result


def parse_vector(value, budget, known_events, phase, key, checked=0):
    if value in ('', UNKNOWN, None):
        return None
    def unique_pairs(pairs):
        result = {}
        for label, shift in pairs:
            if label in result:
                raise ValueError('duplicate event key')
            result[label] = shift
        return result
    try:
        vector = json.loads(value, object_pairs_hook=unique_pairs)
    except (ValueError, TypeError):
        raise StopError(phase, key, 'witness JSON', 'object with unique event keys', value, checked)
    if not isinstance(vector, dict):
        raise StopError(phase, key, 'witness type', 'object', type(vector).__name__, checked)
    parsed = {}
    for label, shift in vector.items():
        if not isinstance(label, str) or '@' not in label:
            raise StopError(phase, key, 'witness event key', 'CUSIP@central_ex', label, checked)
        event = tuple(label.rsplit('@', 1))
        if event not in known_events or type(shift) is not int or shift not in SHIFTS or shift == 0:
            raise StopError(phase, key, 'witness event or shift', 'known event and nonzero k in -3..3', (label, shift), checked)
        parsed[event] = shift
    if len(parsed) > budget:
        raise StopError(phase, key, 'witness budget', '<= ' + str(budget), len(parsed), checked)
    return parsed


def vector_text(vector):
    if vector is None:
        return UNKNOWN
    return json.dumps({sid + '@' + ex: k for (sid, ex), k in sorted(vector.items())}, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def total(values):
    return sum(values, Decimal(0)) if all(x is not None for x in values) else None


def prepare(raw):
    cash = unique(rows(raw['cash.csv']), ('series', 'signal'), 'cash')
    ledger = unique(rows(raw['cash_ledger.csv']), ('series', 'signal', 'security_id', 'ex_date_queue', 'delay_sessions'), 'ledger')
    variants = unique(rows(raw['cash_variants.csv']), ('series', 'signal', 'scope', 'delay_sessions', 'budget_at_most'), 'variants')
    signals = sorted({key[1] for key in cash})
    require_equal(SIGNALS, tuple(signals), 'coverage', 'cash', 'signal dates')
    require_coverage({(s, signal) for s in SERIES for signal in signals}, set(cash), 'cash keys')
    events = sorted({(key[2], key[3]) for key in ledger})
    require_equal(30, len(events), 'coverage', 'ledger', 'event count')
    expected_ledger = {(s, signal, sid, ex, str(delay)) for s in SERIES for signal in signals for sid, ex in events for delay in DELAYS}
    require_coverage(expected_ledger, set(ledger), 'ledger keys')
    expected_variants = {(s, signal, scope, str(delay), str(budget)) for s in SERIES for signal in signals for scope in SCOPES for delay in DELAYS for budget in BUDGETS}
    require_coverage(expected_variants, set(variants), 'variant keys')
    for signal in signals:
        for delay in DELAYS:
            for event in events:
                keys = [(s, signal, *event, str(delay)) for s in SERIES]
                fields = ('symbol', 'record_status', 'base_first_open', 'delayed_open', 'availability_status') + tuple('shift_' + str(k) + '_consistent' for k in SHIFTS)
                for field in fields:
                    known = None
                    for key in keys:
                        value = ledger[key][field]
                        if value == UNKNOWN:
                            continue
                        if known is None:
                            known = value
                        else:
                            require_equal(known, value, 'shared_event', key, field)
    baselines = []
    for series, signal in sorted(cash):
        value = decimal(cash[(series, signal)]['cash_after_reserve_usd'])
        base_values = []
        for event in events:
            first = ledger[(series, signal, *event, '0')]
            base_value = decimal(first['base_event_contribution_usd'])
            delta = decimal(first['shift_0_delta_usd'])
            if delta is not None:
                require_equal(Decimal(0), delta, 'baseline', (series, signal, *event), 'zero delay and shift')
            for delay in DELAYS:
                row = ledger[(series, signal, *event, str(delay))]
                candidate = decimal(row['base_event_contribution_usd'])
                if base_value is not None and candidate is not None:
                    require_equal(base_value, candidate, 'baseline', (series, signal, *event, str(delay)), 'base event contribution')
                else:
                    base_value = None
            base_values.append(base_value)
        coverage = sum(value is not None for value in base_values)
        base = total(base_values)
        baselines.append({'series': series, 'policy': POLICY[series], 'signal': signal,
                          'archive_cash_after_reserve_usd': usd(value), 'base_conditional_accumulated_usd': usd(base),
                          'base_events_known_numerator': coverage, 'base_events_required_denominator': len(events),
                          'reserved_purchase_requirement_usd': UNKNOWN, 'spendable_account_funds_usd': UNKNOWN,
                          'actual_account_credit_usd': UNKNOWN, 'status': 'COMPLETE' if value is not None and base is not None else UNKNOWN,
                          'reason': 'ARCHIVE_SLACK_AND_MODELLED_DIVIDENDS_NOT_REAL_ACCOUNT_CASH',
                          'unknown_reason': 'ONLY_POST_RESERVE_SLACK_AVAILABLE_NO_DATED_ACCOUNT_LEDGER_OR_REQUIREMENT',
                          'unlock_condition': 'DATED_ACCOUNT_FUNDS_RESERVE_REQUIREMENT_AND_CREDIT_RECORDS',
                          'source_cash': INPUTS['cash.csv'][0], 'source_ledger': INPUTS['cash_ledger.csv'][0], 'input_revision': SOURCE})
    return {'cash': cash, 'ledger': ledger, 'variants': variants, 'signals': signals, 'events': events,
            'baselines': baselines, 'baseline_map': {(r['series'], r['signal']): r for r in baselines}}


def apply_vector(data, series, signal, delay, scope, vector, key, checked=0):
    if vector is None:
        return None, 0
    values = []
    for event in data['events']:
        shift = vector.get(event, 0)
        row = data['ledger'][(series, signal, *event, str(delay))]
        if scope == 'CONSISTENT':
            consistent = row['shift_' + str(shift) + '_consistent']
            if consistent == UNKNOWN:
                values.append(None)
                continue
            require_equal('YES', consistent, 'witness', key, 'chronology ' + '@'.join(event) + ' k=' + str(shift), checked)
        values.append(decimal(row['shift_' + str(shift) + '_delta_usd']))
    return total(values), sum(value is not None for value in values)


def validate_variants(data):
    verified = {}
    complete_count = 0
    witness_count = 0
    lower_count = 0
    upper_count = 0
    for index, key in enumerate(sorted(data['variants'])):
        series, signal, scope, delay_text, budget_text = key
        delay, budget = int(delay_text), int(budget_text)
        row = data['variants'][key]
        base_row = data['baseline_map'][(series, signal)]
        initial = decimal(base_row['archive_cash_after_reserve_usd'])
        base = decimal(base_row['base_conditional_accumulated_usd'])
        reported_initial = decimal(row['initial_cash_after_reserve_usd'])
        reported_base = decimal(row['base_accumulated_gross_usd'])
        if initial is not None and reported_initial is not None:
            require_equal(initial, reported_initial, 'variants', key, 'initial cash', index)
        if base is not None and reported_base is not None:
            require_equal(base, reported_base, 'variants', key, 'base accumulated', index)
        require_equal('COMPLETE' if row['status'] == 'COMPLETE' else UNKNOWN, row['status'], 'variants', key, 'status', index)
        lower, upper = None, None
        common_valid = row['status'] == 'COMPLETE' and None not in (initial, base, reported_initial, reported_base)
        decoded = {}
        for name in ('minimum', 'maximum'):
            vector = parse_vector(row[name + '_shift_witness'], budget, set(data['events']), 'variants', key, index)
            delta, known_events = apply_vector(data, series, signal, delay, scope, vector, key, index)
            decoded[name] = vector
            reported_delta = decimal(row[name + '_change_usd'])
            reported_reserve = decimal(row[name + '_conditional_reserve_usd'])
            reported_variant = decimal(row[name + '_variant_accumulated_gross_usd'])
            if not common_valid or delta is None or any(x is None for x in (reported_delta, reported_reserve, reported_variant)):
                continue
            require_equal(30, known_events, 'variants', key, name + ' known events', index)
            require_equal(reported_delta, delta, 'variants', key, name + ' change', index)
            require_equal(reported_reserve, initial + delta, 'variants', key, name + ' conditional reserve', index)
            require_equal(reported_variant, base + delta, 'variants', key, name + ' accumulated variant', index)
            if budget == 0 and delay == 0:
                require_equal(Decimal(0), delta, 'variants', key, name + ' zero baseline delta', index)
                require_equal(initial, reported_reserve, 'variants', key, name + ' zero baseline reserve', index)
            if name == 'minimum':
                lower = reported_reserve
                lower_count += 1
            else:
                upper = reported_reserve
                upper_count += 1
            witness_count += 1
        if lower is not None:
            require_equal(flag(lower < 0), row['negative_reserve_possible'], 'variants', key, 'negative possible', index)
        if lower is not None and upper is not None:
            if lower > upper:
                raise StopError('variants', key, 'minimum <= maximum', '<=', str(lower) + ' > ' + str(upper), index)
            complete_count += 1
        verified[key] = {'lower': lower, 'upper': upper,
                         'min_vector': decoded.get('minimum'), 'max_vector': decoded.get('maximum'),
                         'lower_status': 'COMPLETE' if lower is not None else UNKNOWN,
                         'upper_status': 'COMPLETE' if upper is not None else UNKNOWN,
                         'status': 'COMPLETE' if lower is not None and upper is not None else 'PARTIAL' if lower is not None or upper is not None else UNKNOWN}
    return verified, {'variant_rows_checked': len(data['variants']), 'variant_rows_complete': complete_count,
                      'lower_bounds_verified': lower_count, 'upper_bounds_verified': upper_count,
                      'witnesses_reconstructed': witness_count, 'baseline_keys': len(data['baselines']),
                      'event_keys_per_book_signal': len(data['events'])}


def deficit_flag(values):
    known = [value for value in values if value is not None]
    if any(value < 0 for value in known):
        return True
    if len(known) < len(values):
        return None
    return False


def first_deficit(states):
    uncertain_before = False
    for budget, state in enumerate(states):
        if state is True:
            if uncertain_before:
                return UNKNOWN, budget, 'UNKNOWN', 'EARLIER_BUDGET_HAS_UNKNOWN_BOOK_MINIMUM'
            return budget, budget, 'DEFICIT_POSSIBLE', 'STRICT_NEGATIVE_BOOK_MINIMUM'
        if state is None:
            uncertain_before = True
    if uncertain_before:
        return UNKNOWN, UNKNOWN, 'UNKNOWN', 'AT_LEAST_ONE_BUDGET_HAS_UNKNOWN_BOOK_MINIMUM'
    return 'NO_DEFICIT_THROUGH_30', 'NO_DEFICIT_THROUGH_30', 'NO_DEFICIT_THROUGH_30', 'ALL_31_BUDGETS_AND_3_BOOKS_KNOWN'


def grid_analysis(data, verified):
    budget_rows, cells, witness_books, witness_events = [], [], [], []
    control = []
    for signal in data['signals']:
        for delay in DELAYS:
            for scope in SCOPES:
                states = []
                per_budget = []
                for budget in BUDGETS:
                    entries = {s: verified[(s, signal, scope, str(delay), str(budget))] for s in SERIES}
                    values = {s: entries[s]['lower'] for s in SERIES}
                    known = [s for s in SERIES if values[s] is not None]
                    known_low = min((values[s] for s in known), default=None)
                    known_book = next((s for s in SERIES if s in known and values[s] == known_low), None)
                    complete = len(known) == len(SERIES)
                    state = deficit_flag(list(values.values()))
                    row = {'signal': signal, 'delay_sessions': delay, 'scope': scope, 'budget_at_most': budget,
                           'B_lower_reserve_usd': usd(values['B']), 'H_C_lower_reserve_usd': usd(values['C']),
                           'M_D_lower_reserve_usd': usd(values['D']), 'book_minima_known_numerator': len(known),
                           'book_minima_required_denominator': 3,
                           'individual_negative_minima_numerator': sum(values[s] < 0 for s in known),
                           'individual_negative_minima_denominator': 3,
                           'worst_lower_reserve_usd': usd(known_low if complete else None),
                           'worst_series': known_book if complete else UNKNOWN,
                           'worst_policy': POLICY[known_book] if complete else UNKNOWN,
                           'minimum_known_lower_reserve_usd': usd(known_low),
                           'at_least_one_book_deficit_possible': flag(state),
                           'status': 'COMPLETE' if complete else UNKNOWN,
                           'reason': 'INDIVIDUAL_MINIMA_MAY_REQUIRE_DIFFERENT_VECTORS' if complete else 'AT_LEAST_ONE_BOOK_MINIMUM_UNKNOWN',
                           'source': INPUTS['cash_variants.csv'][0], 'input_revision': SOURCE}
                    budget_rows.append(row)
                    per_budget.append((entries, values, known_book, state))
                    states.append(state)
                    if signal == '2020-11-30' and budget in (0, 1, 2, 3):
                        b = data['variants'][('B', signal, scope, str(delay), str(budget))]
                        control.append({'signal': signal, 'policy': 'B', 'series': 'B', 'delay_sessions': delay,
                                        'scope': scope, 'budget_at_most': budget,
                                        'archive_cash_after_reserve_usd': b['initial_cash_after_reserve_usd'],
                                        'base_conditional_accumulated_usd': b['base_accumulated_gross_usd'],
                                        'minimum_variant_accumulated_usd': b['minimum_variant_accumulated_gross_usd'],
                                        'minimum_change_usd': b['minimum_change_usd'],
                                        'minimum_conditional_reserve_usd': usd(values['B']),
                                        'books_known_numerator': int(values['B'] is not None), 'books_required_denominator': 1,
                                        'status': entries['B']['lower_status'], 'source': INPUTS['cash_variants.csv'][0], 'input_revision': SOURCE})
                exact, known_upper, status, reason = first_deficit(states)
                selected_budget = exact if isinstance(exact, int) else known_upper if isinstance(known_upper, int) else None
                selected = per_budget[selected_budget] if selected_budget is not None else None
                book = selected[2] if selected else None
                vector = selected[0][book]['min_vector'] if selected and book else None
                cell = {'signal': signal, 'delay_sessions': delay, 'scope': scope,
                        'first_deficit_budget': exact, 'known_upper_bound_on_first': known_upper,
                        'books_known_at_budget_zero_numerator': sum(per_budget[0][1][s] is not None for s in SERIES),
                        'books_known_at_reported_budget_numerator': sum((selected if selected else per_budget[30])[1][s] is not None for s in SERIES),
                        'books_expected_denominator': 3,
                        'B_budget_zero_lower_usd': usd(per_budget[0][1]['B']),
                        'H_C_budget_zero_lower_usd': usd(per_budget[0][1]['C']),
                        'M_D_budget_zero_lower_usd': usd(per_budget[0][1]['D']),
                        'first_deficit_witness_budget': selected_budget if selected_budget is not None else 'NOT_APPLICABLE',
                        'first_deficit_witness_series': book if book else 'NOT_APPLICABLE',
                        'first_deficit_witness_policy': POLICY[book] if book else 'NOT_APPLICABLE',
                        'witness_vector': vector_text(vector) if book else 'NOT_APPLICABLE',
                        'status': status, 'reason': reason, 'source': INPUTS['cash_variants.csv'][0], 'input_revision': SOURCE}
                cells.append(cell)
                if selected is None:
                    continue
                if vector is None:
                    raise StopError('grid', (signal, delay, scope, selected_budget), 'known deficit witness', 'vector', UNKNOWN)
                for series in SERIES:
                    initial = decimal(data['cash'][(series, signal)]['cash_after_reserve_usd'])
                    delta, covered = apply_vector(data, series, signal, delay, scope, vector, (series, signal, scope, delay, selected_budget))
                    reserve = initial + delta if initial is not None and delta is not None else None
                    own_lower = selected[1][series]
                    if series == book and reserve is not None and own_lower is not None:
                        require_equal(own_lower, reserve, 'grid', (series, signal, scope, delay, selected_budget), 'selected common witness')
                    witness_books.append({'signal': signal, 'delay_sessions': delay, 'scope': scope,
                                          'budget_at_most': selected_budget, 'witness_origin_series': book,
                                          'witness_origin_policy': POLICY[book], 'series': series, 'policy': POLICY[series],
                                          'same_shared_vector': vector_text(vector), 'archive_cash_after_reserve_usd': usd(initial),
                                          'base_conditional_accumulated_usd': data['baseline_map'][(series, signal)]['base_conditional_accumulated_usd'],
                                          'shared_vector_change_usd': usd(delta), 'shared_vector_reserve_usd': usd(reserve),
                                          'own_individual_minimum_usd': usd(own_lower),
                                          'attains_own_individual_minimum': flag(reserve == own_lower if reserve is not None and own_lower is not None else None),
                                          'shared_vector_deficit': flag(reserve < 0 if reserve is not None else None),
                                          'known_event_contributions_numerator': covered, 'event_contributions_denominator': 30,
                                          'spendable_account_funds_usd': UNKNOWN, 'reserved_purchase_requirement_usd': UNKNOWN,
                                          'status': 'COMPLETE' if reserve is not None else UNKNOWN,
                                          'reason': 'ONE_VECTOR_APPLIED_SEPARATELY_TO_THREE_BOOKS',
                                          'source_cash': INPUTS['cash.csv'][0], 'source_ledger': INPUTS['cash_ledger.csv'][0],
                                          'source_variants': INPUTS['cash_variants.csv'][0], 'input_revision': SOURCE})
                for event, k in sorted(vector.items()):
                    book_rows = {s: data['ledger'][(s, signal, *event, str(delay))] for s in SERIES}
                    selected_row = book_rows[book]
                    delta_values = {s: decimal(book_rows[s]['shift_' + str(k) + '_delta_usd']) for s in SERIES}
                    known_count = sum(delta_values[s] is not None for s in SERIES)
                    witness_events.append({'signal': signal, 'delay_sessions': delay, 'scope': scope, 'budget_at_most': selected_budget,
                                           'witness_origin_series': book, 'security_id': event[0], 'symbol': selected_row['symbol'],
                                           'ex_date_queue': event[1], 'shift_sessions': k, 'record_status': selected_row['record_status'],
                                           'chronology_consistent': selected_row['shift_' + str(k) + '_consistent'],
                                           'B_event_delta_usd': usd(delta_values['B']),
                                           'H_C_event_delta_usd': usd(delta_values['C']),
                                           'M_D_event_delta_usd': usd(delta_values['D']),
                                           'book_deltas_known_numerator': known_count, 'book_deltas_required_denominator': 3,
                                           'status': 'COMPLETE' if known_count == 3 else UNKNOWN,
                                           'reason': 'ONE_EVENT_SHIFT_APPLIED_TO_ALL_BOOKS' if known_count == 3 else 'EVENT_CONTRIBUTION_UNKNOWN',
                                           'source': INPUTS['cash_ledger.csv'][0], 'input_revision': SOURCE})
    require_equal(2976, len(budget_rows), 'output', 'grid', 'budget rows')
    require_equal(96, len(cells), 'output', 'grid', 'cells')
    return budget_rows, cells, witness_books, witness_events, control


def independent_cash(raw):
    cash = unique(rows(raw['cash.csv']), ('series', 'signal'), 'cash')
    result = []
    for (series, signal), row in sorted(cash.items()):
        if series not in POLICY:
            raise StopError('input', (series, signal), 'series', SERIES, series)
        result.append({'series': series, 'policy': POLICY[series], 'signal': signal,
                       'archive_cash_after_reserve_usd': usd(decimal(row['cash_after_reserve_usd'])),
                       'base_conditional_accumulated_usd': UNKNOWN,
                       'base_events_known_numerator': 0, 'base_events_required_denominator': 30,
                       'reserved_purchase_requirement_usd': UNKNOWN, 'spendable_account_funds_usd': UNKNOWN,
                       'actual_account_credit_usd': UNKNOWN, 'status': 'PARTIAL',
                       'reason': 'BASE_NOT_VERIFIED_AFTER_STOP',
                       'unknown_reason': 'ONLY_POST_RESERVE_SLACK_AVAILABLE_NO_DATED_ACCOUNT_LEDGER_OR_REQUIREMENT',
                       'unlock_condition': 'DATED_ACCOUNT_FUNDS_RESERVE_REQUIREMENT_AND_CREDIT_RECORDS',
                       'source_cash': INPUTS['cash.csv'][0], 'source_ledger': INPUTS['cash_ledger.csv'][0], 'input_revision': SOURCE})
    return result


def calculate(raw):
    baselines = independent_cash(raw)
    audit = {}
    try:
        data = prepare(raw)
        baselines = data['baselines']
        verified, audit = validate_variants(data)
        budget_rows, cells, witness_books, witness_events, control = grid_analysis(data, verified)
    except StopError as error:
        return {'book_baselines.csv': baselines}, {'status': 'STOP', 'first_difference': error.detail,
                                                   'dependent_grid': 'NOT_COMPUTED',
                                                   'independent_cash_rows_saved': len(baselines),
                                                   'previous_outputs_policy': 'BYTE_PRESERVED_IN_retained_on_stop_IF_PRESENT',
                                                   'source_revision': SOURCE, 'input_revision': HQ}
    grid_control = ''.join(str(r['signal']) + ',' + str(r['delay_sessions']) + ',' + str(r['scope']) + ',' + str(r['first_deficit_budget']) + '\n' for r in cells)
    deficit = [{'signal': r['signal'], 'delay_sessions': r['delay_sessions'], 'scope': r['scope'],
                'first_deficit_budget': r['first_deficit_budget'], 'witness_policy': r['first_deficit_witness_policy']}
               for r in cells if r['status'] == 'DEFICIT_POSSIBLE']
    summary = {'status': 'UNKNOWN' if any(r['status'] == UNKNOWN for r in cells) else 'PASS',
               'scope': 'US_DEVELOPMENT_CONDITIONAL_SEPARATE_BOOKS_NOT_ACTUAL_SPENDABLE_FUNDS',
               'source_revision': SOURCE, 'input_revision': HQ, 'cash_keys': len(baselines),
               'grid_cells': len(cells), 'grid_budget_rows': len(budget_rows), 'witness_book_rows': len(witness_books),
               'witness_event_rows': len(witness_events), 'B_november_control_rows': len(control),
               'no_deficit_through_30': sum(r['status'] == 'NO_DEFICIT_THROUGH_30' for r in cells),
               'deficit_possible_cells': len(deficit), 'unknown_cells': sum(r['status'] == UNKNOWN for r in cells),
               'first_deficits': deficit, 'grid_control_sha256': sha(grid_control.encode()),
               'source_validation': audit, 'reserved_purchase_requirement_usd': UNKNOWN,
               'spendable_account_funds_usd': UNKNOWN, 'actual_account_credit_usd': UNKNOWN}
    return {'book_baselines.csv': baselines, 'budget_grid.csv': budget_rows, 'first_deficit.csv': cells,
            'shared_witness_books.csv': witness_books, 'shared_witness_events.csv': witness_events,
            'control_B_2020_11_30.csv': control}, summary


WITNESS_BOOK_FIELDS = ['signal', 'delay_sessions', 'scope', 'budget_at_most', 'witness_origin_series', 'witness_origin_policy',
                       'series', 'policy', 'same_shared_vector', 'archive_cash_after_reserve_usd', 'base_conditional_accumulated_usd',
                       'shared_vector_change_usd', 'shared_vector_reserve_usd', 'own_individual_minimum_usd',
                       'attains_own_individual_minimum', 'shared_vector_deficit', 'known_event_contributions_numerator',
                       'event_contributions_denominator', 'spendable_account_funds_usd', 'reserved_purchase_requirement_usd',
                       'status', 'reason', 'source_cash', 'source_ledger', 'source_variants', 'input_revision']
WITNESS_EVENT_FIELDS = ['signal', 'delay_sessions', 'scope', 'budget_at_most', 'witness_origin_series', 'security_id', 'symbol',
                        'ex_date_queue', 'shift_sessions', 'record_status', 'chronology_consistent', 'B_event_delta_usd',
                        'H_C_event_delta_usd', 'M_D_event_delta_usd', 'book_deltas_known_numerator',
                        'book_deltas_required_denominator', 'status', 'reason', 'source', 'input_revision']
OUTPUT_NAMES = ('book_baselines.csv', 'budget_grid.csv', 'first_deficit.csv', 'shared_witness_books.csv',
                'shared_witness_events.csv', 'control_B_2020_11_30.csv', 'status.json')


def archive_previous_outputs():
    saved = {name: (HERE / name).read_bytes() for name in OUTPUT_NAMES if (HERE / name).is_file()}
    if not saved:
        return None
    digest = hashlib.sha256()
    for name, payload in sorted(saved.items()):
        encoded = name.encode()
        digest.update(len(encoded).to_bytes(4, 'big'))
        digest.update(encoded)
        digest.update(len(payload).to_bytes(8, 'big'))
        digest.update(payload)
    snapshot = digest.hexdigest()
    target = HERE / 'retained_on_stop' / snapshot
    target.mkdir(parents=True, exist_ok=True)
    for name, payload in saved.items():
        destination = target / name
        if destination.exists():
            require_equal(payload, destination.read_bytes(), 'archive', name, 'existing snapshot bytes')
        else:
            destination.write_bytes(payload)
        require_equal(payload, destination.read_bytes(), 'archive', name, 'snapshot bytes')
    metadata = {'status': 'PREVIOUS_OUTPUTS_RETAINED_NOT_CURRENT', 'snapshot_sha256': snapshot,
                'files': {name: sha(payload) for name, payload in sorted(saved.items())}}
    meta = (json.dumps(metadata, ensure_ascii=False, indent=2, sort_keys=True) + '\n').encode()
    manifest = target / 'manifest.json'
    if manifest.exists():
        require_equal(meta, manifest.read_bytes(), 'archive', snapshot, 'manifest bytes')
    else:
        manifest.write_bytes(meta)
    for name in saved:
        (HERE / name).unlink()
    return str(target.relative_to(HERE))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--write', action='store_true')
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    if args.write == args.check:
        raise StopError('arguments', '', 'mode', 'exactly one of --write or --check', 'invalid')
    try:
        raw = load_inputs()
        records, status = calculate(raw)
    except StopError as error:
        verified_raw = getattr(error, 'verified_raw', {})
        baselines = independent_cash(verified_raw) if 'cash.csv' in verified_raw else []
        records = {'book_baselines.csv': baselines} if baselines else {}
        status = {'status': 'STOP', 'first_difference': error.detail, 'dependent_grid': 'NOT_COMPUTED',
                  'independent_cash_rows_saved': len(baselines),
                  'previous_outputs_policy': 'BYTE_PRESERVED_IN_retained_on_stop_IF_PRESENT',
                  'source_revision': SOURCE, 'input_revision': HQ}
    except (FileNotFoundError, KeyError, json.JSONDecodeError) as error:
        records, status = {}, {'status': 'STOP', 'first_difference': {'phase': 'input', 'field': type(error).__name__,
                                                                       'expected': 'pinned available input', 'actual': str(error)},
                               'dependent_grid': 'NOT_COMPUTED', 'independent_cash_rows_saved': 0,
                               'previous_outputs_policy': 'BYTE_PRESERVED_IN_retained_on_stop_IF_PRESENT',
                               'source_revision': SOURCE, 'input_revision': HQ}
    artifacts = {}
    for name, content in records.items():
        fields = WITNESS_BOOK_FIELDS if name == 'shared_witness_books.csv' else WITNESS_EVENT_FIELDS if name == 'shared_witness_events.csv' else None
        artifacts[name] = csv_bytes(content, fields)
    artifacts['status.json'] = (json.dumps(status, ensure_ascii=False, indent=2, sort_keys=True) + '\n').encode()
    if args.write and status['status'] == 'STOP':
        archive_previous_outputs()
    for name, payload in artifacts.items():
        target = HERE / name
        if args.write:
            target.write_bytes(payload)
        else:
            require_equal(payload, target.read_bytes(), 'output', name, 'bytes')
    print(json.dumps(status, ensure_ascii=False, sort_keys=True))
    if status['status'] == 'STOP':
        sys.exit(2)


if __name__ == '__main__':
    try:
        main()
    except StopError as error:
        print(json.dumps({'status': 'STOP', 'first_difference': error.detail}, ensure_ascii=False, sort_keys=True), file=sys.stderr)
        sys.exit(2)
