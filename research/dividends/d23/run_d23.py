#!/usr/bin/env python3
"""D23: условные права и стресс заданного запаса кассы"""
import argparse
from bisect import bisect_left, bisect_right
from collections import Counter
import csv
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
import hashlib
import io
from itertools import combinations
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent
HQ = '542dd11e9d8fb2917e6028e9492f7c423458be56'
HQ_CALC = '89e4d1c66c03e9de0a73ea8fcb5be49711bb528d'
PROTOCOL_SHA = '44b9b90e1f506f78ac23c8d37e9e421b33964270275eaed072f2f6273f2361c0'
MANIFEST_SHA = '42ccdd08aec0d5f5661a23c3238174c4d5a4030509fdde42b460971d58c78782'
INPUTS = {
    'HQ_REVIEW_R18.md': ('research/hq_reviews/r18/HQ_REVIEW_R18.md', 'fbcfec652004e24b584212739069c00c88867b261e543ad17938bb72bb991bb4'),
    'events.csv': ('research/hq_reviews/r17/events.csv', 'bd82854acb88889f8a90aacb727191d8c87efa82209b21850a937e17baa82e35'),
    'calendar.csv': ('research/hq_reviews/r17/calendar.csv', 'a0a1ddec3ba9daeb0b59ac9d701b0119f571fdc9c33b627b1db0f0fdc3a8c90b'),
    'scenarios.csv': ('research/individual_d22/scenarios.csv', '5ff039aeb467bfda98685c3340594925815f1746fe51202ebc02635a38302fe4'),
    'payment_calendar.csv': ('research/individual_d22/payment_calendar.csv', 'e34a4725676478ca02816e7559d19b8b6aaf2e4a2bf03294162027ac113b8db9'),
    'pair_bounds.csv': ('research/individual_d22/pair_bounds.csv', '90246f513f113692291a61d13f56e5d9538f24e1fd0fd8d3d6b3dd86bf948c97'),
    'cash.csv': ('research/hq_reviews/r18/cash.csv', 'a0d36596b923faeafa8f387e7f026c29e4258c770239a5c332112194c22c916f'),
}
UNKNOWN = 'UNKNOWN'
SERIES = 'ABCD'
CASH_SERIES = 'BCD'
SHIFTS = tuple(range(-3, 4))
DELAYS = (0, 1, 5, 20)
BUDGETS = tuple(range(31))
CENT = Decimal('0.0001')
MICRO = Decimal('0.000001')


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def csv_rows(raw):
    return list(csv.DictReader(io.StringIO(raw.decode('utf-8-sig'))))


def csv_bytes(records, fields=None):
    require(bool(records) or fields is not None, 'empty output without schema')
    out = io.StringIO(newline='')
    writer = csv.DictWriter(out, fieldnames=list(records[0]) if records else fields, lineterminator='\n')
    writer.writeheader()
    writer.writerows(records)
    return out.getvalue().encode('utf-8')


def number(value, quantum=MICRO):
    if value is None:
        return UNKNOWN
    if value == 0:
        value = abs(value)
    quantized = value.quantize(quantum)
    require(quantized == value, 'inexact decimal output')
    return format(quantized, 'f')


def decimal(value):
    if value in ('', UNKNOWN, None):
        return None
    try:
        result = Decimal(value)
    except InvalidOperation:
        raise ValueError('invalid decimal')
    require(result.is_finite(), 'non-finite decimal')
    return result


def day(value):
    if value in ('', UNKNOWN, None):
        return None
    try:
        result = date.fromisoformat(value)
    except (ValueError, TypeError):
        raise ValueError('invalid calendar date')
    require(2019 <= result.year <= 2021, 'date outside permitted period')
    return result.isoformat()


def tag(value):
    return UNKNOWN if value is None else str(value)


def flag(value):
    return UNKNOWN if value is None else ('YES' if value else 'NO')


def all_known(values):
    values = list(values)
    if any(value is False for value in values):
        return False
    return None if any(value is None for value in values) else True


def unique(rows, fields, count, label):
    result = {}
    for row in rows:
        key = tuple(row[field] for field in fields)
        require(key not in result, 'duplicate ' + label)
        result[key] = row
    require(len(result) == len(rows) == count, 'cardinality ' + label)
    return result


def input_file(name, path):
    if name == 'HQ_REVIEW_R18.md':
        return HERE / 'task.txt'
    return ROOT / path.replace('research/individual_d22/', 'research/dividends/d22/', 1)


def load_inputs():
    manifest_raw = (HERE / 'inputs.json').read_bytes()
    require(sha(manifest_raw) == MANIFEST_SHA, 'manifest hash')
    require(sha((HERE / 'PROTOCOL.md').read_bytes()) == PROTOCOL_SHA, 'protocol hash')
    manifest = json.loads(manifest_raw)
    require(set(manifest) == set(INPUTS), 'manifest names')
    result = {}
    for name, (path, expected_hash) in INPUTS.items():
        pin = manifest[name]
        require(pin.get('path') == path and pin.get('revision') == HQ, 'input path or revision ' + name)
        if name != 'HQ_REVIEW_R18.md':
            require(pin.get('hq_calculation_revision') == HQ_CALC, 'calculation revision ' + name)
        raw = input_file(name, path).read_bytes()
        require(len(raw) == pin.get('bytes') and sha(raw) == expected_hash == pin.get('sha256'), 'input hash or size ' + name)
        result[name] = raw
    return result


class Calendar:
    def __init__(self, rows):
        self.by_day = {}
        for row in rows:
            date_text = day(row['date'])
            require(date_text is not None and date_text not in self.by_day, 'duplicate calendar date')
            require(row['xnys_trading_session'] in ('0', '1') and row['candidate_standard_equity_settlement_day'] in ('0', '1'), 'calendar flag')
            self.by_day[date_text] = row
        self.days = sorted(self.by_day)
        require(all(date.fromisoformat(b) - date.fromisoformat(a) == timedelta(days=1) for a, b in zip(self.days, self.days[1:])), 'calendar gap')
        require(len(self.days) == 487, 'calendar size')
        self.trade = [d for d in self.days if self.by_day[d]['xnys_trading_session'] == '1']
        self.settle = [d for d in self.days if self.by_day[d]['candidate_standard_equity_settlement_day'] == '1']
        self.trade_index = {d: i for i, d in enumerate(self.trade)}

    def shifted(self, start, count):
        i = self.trade_index.get(start)
        if i is None or not 0 <= i + count < len(self.trade):
            return None
        return self.trade[i + count]

    def payment_model(self, scheduled):
        scheduled = day(scheduled)
        if scheduled is None or scheduled < self.days[0] or scheduled > self.days[-1]:
            return None, None
        index = bisect_left(self.settle, scheduled)
        if index == len(self.settle):
            return None, None
        settlement = self.settle[index]
        index = bisect_right(self.trade, settlement)
        return settlement, self.trade[index] if index < len(self.trade) else None

    def availability(self, first_open, delay, signal):
        """Дата и включение без предположения о платеже вне календаря"""
        signal = day(signal)
        if first_open is None or first_open not in self.trade_index or signal is None:
            return None, None, 'UNKNOWN_FIRST_OPEN_OR_SIGNAL'
        i = self.trade_index[first_open] + delay
        if i >= len(self.trade):
            if signal <= self.days[-1]:
                return None, False, 'LATER_THAN_CALENDAR_HORIZON'
            return None, None, 'UNKNOWN_OUTSIDE_CALENDAR'
        opening = self.trade[i]
        return opening, opening <= signal, 'KNOWN'


def prepare(raw):
    events = unique(csv_rows(raw['events.csv']), ('security_id', 'ex_date_queue'), 30, 'events')
    scenarios = unique(csv_rows(raw['scenarios.csv']), ('security_id', 'ex_date_queue', 'series', 'shift_sessions'), 840, 'scenarios')
    payments = unique(csv_rows(raw['payment_calendar.csv']), ('security_id', 'ex_date_queue'), 30, 'payments')
    pairs = unique(csv_rows(raw['pair_bounds.csv']), ('series_left', 'series_right'), 6, 'D22 pairs')
    cash = unique(csv_rows(raw['cash.csv']), ('series', 'signal'), 36, 'cash')
    calendar = Calendar(csv_rows(raw['calendar.csv']))
    require(set(payments) == set(events), 'payment event coverage')
    require(set(pairs) == set(combinations(SERIES, 2)), 'pair coverage')
    require(set(scenarios) == {(*key, series, str(k)) for key in events for series in SERIES for k in SHIFTS}, 'scenario coverage')
    signals = sorted({signal for _, signal in cash})
    require(len(signals) == 12 and set(cash) == {(s, date_text) for s in CASH_SERIES for date_text in signals}, 'cash coverage')
    for (series, signal), row in cash.items():
        require(day(signal) == signal and signal in calendar.trade_index and decimal(row['cash_after_reserve_usd']) is not None, 'cash value or signal')
    date_rows = []
    dates = {}
    delay_rows = []
    delays = {}
    for key in sorted(events):
        event = events[key]
        payment = payments[key]
        sid, ex = key
        record = day(event['record_date'])
        scheduled = day(event['scheduled_pay_date'])
        require(day(ex) == ex and ex in calendar.trade_index, 'central ex outside trading calendar')
        require(event['scheduled_pay_qualifier'] in ('PAYABLE', 'ON_OR_BEFORE'), 'payment qualifier')
        require(payment['symbol'] == event['symbol'] and payment['record_status'] == event['record_status'], 'payment identity')
        require(day(payment['scheduled_pay_date']) == scheduled and payment['scheduled_pay_qualifier'] == event['scheduled_pay_qualifier'], 'payment terms')
        expected_interpretation = 'ASSUME_PAYMENT_ON_DEADLINE_NOT_EARLIEST' if event['scheduled_pay_qualifier'] == 'ON_OR_BEFORE' else 'ASSUME_PAYMENT_ON_PAYABLE_DATE'
        require(payment['payment_interpretation'] == expected_interpretation, 'payment interpretation')
        settle, first_open = calendar.payment_model(scheduled)
        require(day(payment['first_settlement_on_or_after_scheduled']) == settle and day(payment['first_trade_open_after_settlement']) == first_open, 'payment model')
        require(payment['account_credit_time'] == payment['account_available_time'] == payment['account_available_amount'] == UNKNOWN, 'unsupported account fact')
        rate = decimal(event['gross_usd_per_historical_share'])
        require(rate is not None and rate >= 0, 'event rate')
        for k in SHIFTS:
            assumed = calendar.shifted(ex, k)
            after_record = assumed > record if assumed is not None and record is not None else None
            after_pay = assumed > scheduled if assumed is not None and scheduled is not None else None
            valid = not (after_record or after_pay) if after_record is not None and after_pay is not None else None
            dates[(key, k)] = {'assumed': assumed, 'after_record': after_record, 'after_pay': after_pay, 'valid': valid}
            date_rows.append({'security_id': sid, 'symbol': event['symbol'], 'ex_date_queue': ex, 'shift_sessions': k,
                              'assumed_ex_date': tag(assumed), 'record_date': tag(record), 'record_status': event['record_status'],
                              'conditional_pay_date': tag(scheduled), 'pay_qualifier': event['scheduled_pay_qualifier'],
                              'ex_after_record': flag(after_record), 'ex_after_conditional_pay': flag(after_pay), 'chronology_consistent': flag(valid)})
            for series in SERIES:
                row = scenarios[(*key, series, str(k))]
                require(row['symbol'] == event['symbol'] and row['record_status'] == event['record_status'], 'scenario identity')
                require(day(row['assumed_ex_date']) == assumed, 'scenario date disagrees with calendar')
                require(decimal(row['gross_usd_per_historical_share']) == rate, 'scenario rate')
                require(row['account_credit_time'] == row['account_available_amount'] == UNKNOWN, 'unsupported account fact in scenario')
                units, gross = decimal(row['units_before_assumed_ex']), decimal(row['conditional_gross_usd'])
                if units is not None:
                    require(units >= 0 and units == units.to_integral_value(), 'scenario units')
                if units is not None and gross is not None:
                    require(units * rate == gross, 'scenario units times rate')
        for series in SERIES:
            center = decimal(scenarios[(*key, series, '0')]['conditional_gross_usd'])
            for k in SHIFTS:
                row = scenarios[(*key, series, str(k))]
                gross = decimal(row['conditional_gross_usd'])
                reported = decimal(row['difference_from_central_usd'])
                require((gross - center if gross is not None and center is not None else None) == reported, 'D22 central difference')
        for delay in DELAYS:
            opening, _, status = calendar.availability(first_open, delay, calendar.days[-1])
            delays[(key, delay)] = (opening, status)
            delay_rows.append({'security_id': sid, 'symbol': event['symbol'], 'ex_date_queue': ex,
                               'record_status': event['record_status'], 'conditional_pay_date': tag(scheduled),
                               'pay_qualifier': event['scheduled_pay_qualifier'], 'first_settlement_date': tag(settle),
                               'base_first_open': tag(first_open), 'delay_sessions': delay, 'delayed_open': tag(opening),
                               'calendar_status': status, 'interpretation': expected_interpretation})
    return {'events': events, 'scenarios': scenarios, 'payments': payments, 'pairs': pairs, 'cash': cash,
            'calendar': calendar, 'signals': signals, 'dates': dates, 'date_rows': date_rows,
            'delays': delays, 'delay_rows': delay_rows}


def extrema_by_budget(options, direction):
    """Точные края при общем числе измененных событий не более бюджета"""
    require(direction in ('min', 'max'), 'unknown optimization direction')
    base = Decimal(0)
    improvements = []
    unknown_noncentral = False
    for key in sorted(options):
        row = options[key]
        if 0 not in row or row[0] is None:
            return [(None, None)] * len(BUDGETS)
        base += row[0]
        known = {k: value for k, value in row.items() if value is not None}
        if any(value is None for value in row.values()):
            unknown_noncentral = True
        best = min(known.values()) if direction == 'min' else max(known.values())
        chosen = min((k for k, value in known.items() if value == best), key=lambda k: (abs(k), k))
        gain = row[0] - best if direction == 'min' else best - row[0]
        require(gain >= 0, 'negative improvement')
        if gain > 0:
            improvements.append((gain, key, chosen))
    improvements.sort(key=lambda item: (-item[0], item[1]))
    result = []
    current = base
    witness = {}
    for budget in BUDGETS:
        if budget > 0 and budget <= len(improvements):
            gain, key, selected = improvements[budget - 1]
            current += -gain if direction == 'min' else gain
            witness[key] = selected
        result.append((None, None) if unknown_noncentral and budget > 0 else (current, dict(witness)))
    return result


def witness_text(witness):
    if witness is None:
        return UNKNOWN
    return json.dumps({sid + '@' + ex: k for (sid, ex), k in sorted(witness.items())}, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def verify_witness(options, witness, expected, budget):
    if expected is None:
        require(witness is None, 'unknown extremum has witness')
        return
    require(witness is not None and len(witness) <= budget and set(witness) <= set(options), 'witness budget or key')
    require(all(k != 0 for k in witness.values()), 'zero shift in witness')
    selected = []
    for key, row in options.items():
        chosen = witness.get(key, 0)
        require(chosen in row and row[chosen] is not None, 'witness uses inadmissible option')
        selected.append(row[chosen])
    require(sum(selected, Decimal(0)) == expected, 'witness does not attain extremum')


def sign(value):
    if value is None:
        return UNKNOWN
    return 'POS' if value > 0 else 'NEG' if value < 0 else 'ZERO'


def loss_of_sign(center, low, high):
    if center is None or low is None or high is None:
        return None
    if center < 0:
        return high >= 0
    if center > 0:
        return low <= 0
    return None


def sign_reversed(center, low, high):
    if center is None or low is None or high is None:
        return None
    if center < 0:
        return high > 0
    if center > 0:
        return low < 0
    return None


def first_budget_for_sign(center, minima, maxima, predicate):
    if center == 0:
        return 'NO_STRICT_SIGN_AT_CENTER'
    for budget in BUDGETS:
        outcome = predicate(center, minima[budget][0], maxima[budget][0])
        if outcome is None:
            return UNKNOWN
        if outcome:
            return budget
    return 'NOT_WITHIN_0_30'


def pair_analysis(data):
    events, scenarios, dates = data['events'], data['scenarios'], data['dates']
    all_budgets, summaries, singles = [], [], []
    for left, right in combinations(SERIES, 2):
        options = {}
        for key in sorted(events):
            options[key] = {}
            for k in SHIFTS:
                x = decimal(scenarios[(*key, left, str(k))]['conditional_gross_usd'])
                y = decimal(scenarios[(*key, right, str(k))]['conditional_gross_usd'])
                options[key][k] = x - y if x is not None and y is not None else None
        minima = extrema_by_budget(options, 'min')
        maxima = extrema_by_budget(options, 'max')
        center = minima[0][0]
        require(center == maxima[0][0], 'central pair discrepancy')
        first_loss = first_budget_for_sign(center, minima, maxima, loss_of_sign)
        first_flip = first_budget_for_sign(center, minima, maxima, sign_reversed)
        for budget in BUDGETS:
            low, low_witness = minima[budget]
            high, high_witness = maxima[budget]
            verify_witness(options, low_witness, low, budget)
            verify_witness(options, high_witness, high, budget)
            all_budgets.append({'series_left': left, 'series_right': right, 'budget_at_most': budget,
                                'central_difference_usd': number(center, CENT), 'minimum_difference_usd': number(low, CENT),
                                'maximum_difference_usd': number(high, CENT), 'strict_sign_lost': flag(loss_of_sign(center, low, high)),
                                'strict_sign_reversed': flag(sign_reversed(center, low, high)),
                                'minimum_shift_witness': witness_text(low_witness), 'maximum_shift_witness': witness_text(high_witness),
                                'status': 'COMPLETE' if low is not None and high is not None else UNKNOWN})
        for key in sorted(events):
            event = events[key]
            old = options[key][0]
            for k in SHIFTS:
                if k == 0:
                    continue
                candidate = options[key][k]
                total = center - old + candidate if center is not None and old is not None and candidate is not None else None
                info = dates[(key, k)]
                singles.append({'series_left': left, 'series_right': right, 'security_id': key[0], 'symbol': event['symbol'],
                                'ex_date_queue': key[1], 'shift_sessions': k, 'assumed_ex_date': tag(info['assumed']),
                                'record_date': tag(day(event['record_date'])), 'record_status': event['record_status'],
                                'conditional_pay_date': tag(day(event['scheduled_pay_date'])), 'ex_after_record': flag(info['after_record']),
                                'ex_after_conditional_pay': flag(info['after_pay']), 'chronology_consistent': flag(info['valid']),
                                'central_total_usd': number(center, CENT), 'event_central_difference_usd': number(old, CENT),
                                'event_shifted_difference_usd': number(candidate, CENT), 'shifted_total_usd': number(total, CENT),
                                'original_sign': sign(center), 'shifted_sign': sign(total),
                                'strict_sign_lost': flag(loss_of_sign(center, total, total)),
                                'strict_sign_reversed': flag(sign_reversed(center, total, total))})
        d22 = data['pairs'][(left, right)]
        require(d22['status'] == 'COMPLETE' and d22['assumption'] == 'ONE_SHARED_SHIFT_PER_EVENT_FOR_BOTH_SERIES', 'D22 pair status')
        require(minima[30][0] == decimal(d22['minimum_difference_usd']) and maxima[30][0] == decimal(d22['maximum_difference_usd']), 'D22 bound mismatch')
        count_flips = sum(r['strict_sign_reversed'] == 'YES' for r in singles if r['series_left'] == left and r['series_right'] == right)
        complete = all(v is not None for vals in options.values() for v in vals.values())
        summaries.append({'series_left': left, 'series_right': right, 'central_difference_usd': number(center, CENT),
                          'full_minimum_usd': number(minima[30][0], CENT), 'full_maximum_usd': number(maxima[30][0], CENT),
                          'first_budget_strict_sign_lost': first_loss,
                          'first_budget_strict_sign_reversed': first_flip,
                          'single_shift_sign_reversals': count_flips if complete else UNKNOWN, 'D22_full_bounds_match': 'YES',
                          'status': 'COMPLETE' if complete else UNKNOWN})
    cag = []
    cag_keys = [key for key, event in events.items() if event['symbol'] == 'CAG' and key[1] == '2020-08-03']
    require(len(cag_keys) == 1, 'CAG key')
    cag_key = cag_keys[0]
    for k in SHIFTS:
        event = events[cag_key]
        c = decimal(scenarios[(*cag_key, 'C', str(k))]['conditional_gross_usd'])
        d = decimal(scenarios[(*cag_key, 'D', str(k))]['conditional_gross_usd'])
        info = dates[(cag_key, k)]
        cag.append({'security_id': cag_key[0], 'symbol': 'CAG', 'ex_date_queue': cag_key[1], 'shift_sessions': k,
                    'assumed_ex_date': tag(info['assumed']), 'record_date': tag(day(event['record_date'])),
                    'record_status': event['record_status'], 'chronology_consistent': flag(info['valid']),
                    'C_units': scenarios[(*cag_key, 'C', str(k))]['units_before_assumed_ex'],
                    'D_units': scenarios[(*cag_key, 'D', str(k))]['units_before_assumed_ex'],
                    'C_gross_usd': number(c, CENT), 'D_gross_usd': number(d, CENT),
                    'C_minus_D_usd': number(c - d if c is not None and d is not None else None, CENT)})
    require(len(all_budgets) == 186 and len(summaries) == 6 and len(singles) == 1080, 'pair output cardinality')
    return all_budgets, summaries, singles, cag


def contribution(gross, included):
    """До модельного открытия вклад известен как нулевой, а не как выплата"""
    if included is False:
        return Decimal(0)
    if included is True and gross is not None:
        return gross
    return None


def add_or_unknown(values):
    return sum(values, Decimal(0)) if all(value is not None for value in values) else None


def cash_analysis(data):
    events, scenarios, cash = data['events'], data['scenarios'], data['cash']
    calendar, dates, payments = data['calendar'], data['dates'], data['payments']
    variants, ledger = [], []
    for (series, signal), cash_row in sorted(cash.items()):
        initial = decimal(cash_row['cash_after_reserve_usd'])
        base_by_event = {}
        for key in sorted(events):
            first_open = day(payments[key]['first_trade_open_after_settlement'])
            _, base_included, _ = calendar.availability(first_open, 0, signal)
            central_gross = decimal(scenarios[(*key, series, '0')]['conditional_gross_usd'])
            base_by_event[key] = contribution(central_gross, base_included)
        base = add_or_unknown(list(base_by_event.values()))
        for delay in DELAYS:
            all_options = {}
            for key in sorted(events):
                event = events[key]
                first_open = day(payments[key]['first_trade_open_after_settlement'])
                delayed_open, included, availability_status = calendar.availability(first_open, delay, signal)
                original_gross = decimal(scenarios[(*key, series, '0')]['conditional_gross_usd'])
                deltas = {}
                shifted_grosses = {}
                for k in SHIFTS:
                    gross = decimal(scenarios[(*key, series, str(k))]['conditional_gross_usd'])
                    shifted_grosses[k] = gross
                    alt = contribution(gross, included)
                    before = base_by_event[key]
                    deltas[k] = alt - before if alt is not None and before is not None else None
                all_options[key] = deltas
                ledger.append({'series': series, 'signal': signal, 'security_id': key[0], 'symbol': event['symbol'],
                               'ex_date_queue': key[1], 'record_status': event['record_status'], 'delay_sessions': delay,
                               'base_first_open': tag(first_open), 'delayed_open': tag(delayed_open),
                               'availability_status': availability_status, 'delayed_included_on_signal': flag(included),
                               'central_gross_usd': number(original_gross, CENT), 'base_event_contribution_usd': number(base_by_event[key]),
                               **{'shift_' + str(k) + '_gross_usd': number(shifted_grosses[k], CENT) for k in SHIFTS},
                               **{'shift_' + str(k) + '_delta_usd': number(deltas[k]) for k in SHIFTS},
                               **{'shift_' + str(k) + '_consistent': flag(dates[(key, k)]['valid']) for k in SHIFTS},
                               **{'shift_' + str(k) + '_ex_after_signal': flag(dates[(key, k)]['assumed'] > signal if dates[(key, k)]['assumed'] is not None else None) for k in SHIFTS}})
            for scope in ('ALL', 'CONSISTENT'):
                options = {}
                for key in sorted(events):
                    options[key] = {}
                    for k in SHIFTS:
                        valid = dates[(key, k)]['valid']
                        if scope == 'ALL' or valid is True:
                            options[key][k] = all_options[key][k]
                        elif valid is None:
                            options[key][k] = None
                low = extrema_by_budget(options, 'min')
                high = extrema_by_budget(options, 'max')
                for budget in BUDGETS:
                    minimum, min_witness = low[budget]
                    maximum, max_witness = high[budget]
                    verify_witness(options, min_witness, minimum, budget)
                    verify_witness(options, max_witness, maximum, budget)
                    min_reserve = initial + minimum if initial is not None and minimum is not None else None
                    max_reserve = initial + maximum if initial is not None and maximum is not None else None
                    min_alt = base + minimum if base is not None and minimum is not None else None
                    max_alt = base + maximum if base is not None and maximum is not None else None
                    variants.append({'series': series, 'signal': signal, 'scope': scope, 'delay_sessions': delay, 'budget_at_most': budget,
                                     'initial_cash_after_reserve_usd': number(initial), 'base_accumulated_gross_usd': number(base),
                                     'minimum_variant_accumulated_gross_usd': number(min_alt), 'maximum_variant_accumulated_gross_usd': number(max_alt),
                                     'minimum_change_usd': number(minimum), 'maximum_change_usd': number(maximum),
                                     'minimum_conditional_reserve_usd': number(min_reserve), 'maximum_conditional_reserve_usd': number(max_reserve),
                                     'minimum_shift_witness': witness_text(min_witness), 'maximum_shift_witness': witness_text(max_witness),
                                     'negative_reserve_possible': flag(min_reserve < 0 if min_reserve is not None else None),
                                     'status': 'COMPLETE' if min_reserve is not None and max_reserve is not None else UNKNOWN})
                    if delay == 0 and budget == 0 and min_reserve is not None:
                        require(min_reserve == max_reserve == initial, 'baseline double-counted')
    require(len(ledger) == 4320 and len(variants) == 8928, 'cash output cardinality')
    index = {(r['series'], r['signal'], r['scope'], r['delay_sessions'], r['budget_at_most']): r for r in variants}
    envelopes, summaries = [], []
    for (series, signal), cash_row in sorted(cash.items()):
        initial = decimal(cash_row['cash_after_reserve_usd'])
        for scope in ('ALL', 'CONSISTENT'):
            env_rows = []
            for budget in BUDGETS:
                rows = [index[(series, signal, scope, delay, budget)] for delay in DELAYS]
                complete = all(r['status'] == 'COMPLETE' for r in rows)
                if complete:
                    low = min(rows, key=lambda row: (decimal(row['minimum_conditional_reserve_usd']), row['delay_sessions']))
                    high = min(rows, key=lambda row: (-decimal(row['maximum_conditional_reserve_usd']), row['delay_sessions']))
                    low_reserve = decimal(low['minimum_conditional_reserve_usd'])
                    high_reserve = decimal(high['maximum_conditional_reserve_usd'])
                else:
                    low = high = None
                    low_reserve = high_reserve = None
                row = {'series': series, 'signal': signal, 'scope': scope, 'budget_at_most': budget,
                       'minimum_change_usd': number(low_reserve - initial if low_reserve is not None else None),
                       'maximum_change_usd': number(high_reserve - initial if high_reserve is not None else None),
                       'minimum_conditional_reserve_usd': number(low_reserve), 'maximum_conditional_reserve_usd': number(high_reserve),
                       'minimum_common_delay': low['delay_sessions'] if low else UNKNOWN,
                       'maximum_common_delay': high['delay_sessions'] if high else UNKNOWN,
                       'minimum_shift_witness': low['minimum_shift_witness'] if low else UNKNOWN,
                       'maximum_shift_witness': high['maximum_shift_witness'] if high else UNKNOWN,
                       'negative_reserve_possible': flag(low_reserve < 0 if low_reserve is not None else None),
                       'status': 'COMPLETE' if complete else UNKNOWN}
                envelopes.append(row)
                env_rows.append(row)
            first_negative = next((r['budget_at_most'] for r in env_rows if r['negative_reserve_possible'] == 'YES'), None)
            overall = env_rows[-1]
            ex_only = index[(series, signal, scope, 0, 30)]
            delay_only = env_rows[0]
            complete = all(row['status'] == 'COMPLETE' for row in env_rows)
            summaries.append({'series': series, 'signal': signal, 'scope': scope, 'initial_cash_after_reserve_usd': number(initial),
                              'base_accumulated_gross_usd': index[(series, signal, scope, 0, 0)]['base_accumulated_gross_usd'],
                              'delay_only_min_reserve_usd': delay_only['minimum_conditional_reserve_usd'],
                              'delay_only_max_reserve_usd': delay_only['maximum_conditional_reserve_usd'],
                              'ex_only_min_reserve_usd': ex_only['minimum_conditional_reserve_usd'],
                              'ex_only_max_reserve_usd': ex_only['maximum_conditional_reserve_usd'],
                              'combined_min_reserve_usd': overall['minimum_conditional_reserve_usd'],
                              'combined_max_reserve_usd': overall['maximum_conditional_reserve_usd'],
                              'combined_min_delay_sessions': overall['minimum_common_delay'],
                              'combined_min_shift_witness': overall['minimum_shift_witness'],
                              'first_budget_negative_for_any_delay': first_negative if first_negative is not None else ('NOT_WITHIN_0_30' if complete else UNKNOWN),
                              'nonnegative_for_all_combinations': flag(decimal(overall['minimum_conditional_reserve_usd']) >= 0 if complete else None),
                              'central_hypothesis_in_scope': flag(all_known(dates[(key, 0)]['valid'] for key in events) if scope == 'CONSISTENT' else True),
                              'status': 'COMPLETE' if complete else UNKNOWN})
    require(len(envelopes) == 2232 and len(summaries) == 72, 'cash summary cardinality')
    return ledger, variants, envelopes, summaries


def calculate(raw):
    data = prepare(raw)
    pair_budgets, pair_summary, singles, cag = pair_analysis(data)
    ledger, cash_variants, envelopes, cash_summary = cash_analysis(data)
    flips = [row for row in singles if row['strict_sign_reversed'] == 'YES']
    pair_control = ''.join(row['series_left'] + row['series_right'] + ',' + str(row['budget_at_most']) + ',' + row['minimum_difference_usd'] + ',' + row['maximum_difference_usd'] + '\n' for row in pair_budgets)
    negative = [{'series': row['series'], 'signal': row['signal'], 'scope': row['scope'],
                 'first_budget': row['first_budget_negative_for_any_delay'], 'minimum_usd': row['combined_min_reserve_usd']}
                for row in cash_summary if row['nonnegative_for_all_combinations'] == 'NO']
    def min_by(scope, field):
        values = [decimal(row[field]) for row in cash_summary if row['scope'] == scope]
        return number(min(values) if all(value is not None for value in values) else None)
    summary = {
        'scope': 'CONDITIONAL_GROSS_RIGHTS_AND_CASH_STRESS_NOT_ACCOUNT_FACTS_OR_RETURNS',
        'events': len(data['events']), 'input_scenarios': len(data['scenarios']), 'cash_states': len(data['cash']),
        'pair_budgets': len(pair_budgets), 'pair_single_shifts': len(singles), 'single_sign_reversals': len(flips),
        'cash_ledger_rows': len(ledger), 'cash_variant_rows': len(cash_variants), 'cash_envelope_rows': len(envelopes),
        'cash_summary_rows': len(cash_summary), 'event_date_rows': len(data['date_rows']), 'delayed_open_rows': len(data['delay_rows']),
        'central_dates_consistent': sum(row['chronology_consistent'] == 'YES' for row in data['date_rows'] if row['shift_sessions'] == 0),
        'all_dates_consistent': sum(row['chronology_consistent'] == 'YES' for row in data['date_rows']),
        'dates_after_record': sum(row['ex_after_record'] == 'YES' for row in data['date_rows']),
        'dates_after_conditional_pay': sum(row['ex_after_conditional_pay'] == 'YES' for row in data['date_rows']),
        'delay_dates_unknown_or_outside': sum(row['calendar_status'] != 'KNOWN' for row in data['delay_rows']),
        'pair_full_bounds_equal_D22': sum(row['D22_full_bounds_match'] == 'YES' for row in pair_summary),
        'pair_budget_control_sha256': sha(pair_control.encode()),
        'negative_cash_states': negative,
        'global_minimums_usd': {scope: {'delay_only': min_by(scope, 'delay_only_min_reserve_usd'),
                                       'ex_only': min_by(scope, 'ex_only_min_reserve_usd'),
                                       'combined': min_by(scope, 'combined_min_reserve_usd')} for scope in ('ALL', 'CONSISTENT')},
        'unknown_pair_budgets': sum(row['status'] != 'COMPLETE' for row in pair_budgets),
        'unknown_cash_variants': sum(row['status'] != 'COMPLETE' for row in cash_variants),
        'account_credit_and_spendability': UNKNOWN,
    }
    artifacts = {'event_dates.csv': data['date_rows'], 'delayed_openings.csv': data['delay_rows'],
                 'pair_budgets.csv': pair_budgets, 'pair_summary.csv': pair_summary,
                 'pair_single_shifts.csv': singles, 'pair_sign_reversals.csv': flips, 'cag_cd.csv': cag,
                 'cash_ledger.csv': ledger, 'cash_variants.csv': cash_variants,
                 'cash_envelopes.csv': envelopes, 'cash_summary.csv': cash_summary}
    return artifacts, summary


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--write', action='store_true')
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    require(args.write != args.check, 'choose exactly one of --write or --check')
    raw = load_inputs()
    records, summary = calculate(raw)
    single_schema = list(records['pair_single_shifts.csv'][0])
    artifacts = {name: csv_bytes(rows, single_schema if name == 'pair_sign_reversals.csv' else None) for name, rows in records.items()}
    artifacts['summary.json'] = (json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + '\n').encode()
    for name, payload in artifacts.items():
        target = HERE / name
        if args.write:
            target.write_bytes(payload)
        else:
            require(target.read_bytes() == payload, 'output mismatch ' + name)
    print(json.dumps({'status': 'PASS', **summary}, ensure_ascii=False, sort_keys=True))


if __name__ == '__main__':
    try:
        main()
    except (ValueError, KeyError, FileNotFoundError, json.JSONDecodeError) as error:
        print('STOP', str(error), file=sys.stderr)
        sys.exit(1)
