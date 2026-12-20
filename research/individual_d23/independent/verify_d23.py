from bisect import bisect_left, bisect_right
import csv
from fractions import Fraction
from itertools import combinations
import json
from pathlib import Path
import runpy

if not __debug__:
    raise RuntimeError('Assertions must be enabled')

OUT = Path('research/individual_d23')
HQ = Path('research/hq_reviews')
OLD = Path('research/individual_d22')
K = range(-3, 4)
DELAYS = (0, 1, 5, 20)

def read(folder, file, keys, size):
    with (folder / (file + '.csv')).open(newline='', encoding='utf-8-sig') as source:
        rows = list(csv.DictReader(source))
    result = {tuple(r[k] for k in keys.split()): r for r in rows}
    assert len(result) == len(rows) == size, file
    return result

def ticks(value):
    integer = Fraction(value) * 1000000
    assert integer.denominator == 1, value
    return int(integer)

def yes(value):
    return 'YES' if value else 'NO'

def expect(row, **fields):
    for name, value in fields.items():
        assert row[name] == str(value), (name, value, row)

def bounds(options):
    lows, highs = [0], [0]
    for choices in options.values():
        lo = [None] * (len(lows) + 1)
        hi = [None] * len(lo)
        for used in range(len(lows)):
            if lows[used] is None:
                continue
            for k, amount in choices.items():
                m = used + (k != 0)
                a, b = lows[used] + amount, highs[used] + amount
                lo[m] = a if lo[m] is None else min(lo[m], a)
                hi[m] = b if hi[m] is None else max(hi[m], b)
        lows, highs = lo, hi
    return [(min(x for x in lows[:i + 1] if x is not None),
             max(x for x in highs[:i + 1] if x is not None)) for i in range(len(lows))]

def witness(encoded, choices, budget, value):
    by_name = {'@'.join(k): v for k, v in choices.items()}
    given = json.loads(encoded)
    assert len(given) <= budget and set(given) <= set(by_name)
    assert all(type(k) is int and k != 0 for k in given.values())
    assert sum(v[given.get(k, 0)] for k, v in by_name.items()) == value

events = read(HQ / 'r17', 'events', 'security_id ex_date_queue', 30)
calendar = read(HQ / 'r17', 'calendar', 'date', 487)
scenarios = read(OLD, 'scenarios', 'security_id ex_date_queue series shift_sessions', 840)
pay = read(OLD, 'payment_calendar', 'security_id ex_date_queue', 30)
d22 = read(OLD, 'pair_bounds', 'series_left series_right', 6)
cash = read(HQ / 'r18', 'cash', 'series signal', 36)
out_dates = read(OUT, 'event_dates', 'security_id ex_date_queue shift_sessions', 210)
out_delay = read(OUT, 'delayed_openings', 'security_id ex_date_queue delay_sessions', 120)
pair_rows = read(OUT, 'pair_budgets', 'series_left series_right budget_at_most', 186)
p_summary = read(OUT, 'pair_summary', 'series_left series_right', 6)
p_singles = read(OUT, 'pair_single_shifts', 'series_left series_right security_id ex_date_queue shift_sessions', 1080)
p_flips = read(OUT, 'pair_sign_reversals', 'series_left series_right security_id ex_date_queue shift_sessions', 4)
cag = read(OUT, 'cag_cd', 'security_id ex_date_queue shift_sessions', 7)
ledger = read(OUT, 'cash_ledger', 'series signal security_id ex_date_queue delay_sessions', 4320)
variants = read(OUT, 'cash_variants', 'series signal scope delay_sessions budget_at_most', 8928)
envelope = read(OUT, 'cash_envelopes', 'series signal scope budget_at_most', 2232)
summary = read(OUT, 'cash_summary', 'series signal scope', 72)

trade = sorted(d for d, in calendar if calendar[d,]['xnys_trading_session'] == '1')
settle = sorted(d for d, in calendar if calendar[d,]['candidate_standard_equity_settlement_day'] == '1')
dates, admitted, opens, gross = {}, {}, {}, {}
for e, record in events.items():
    center = trade.index(e[1])
    scheduled, rec = record['scheduled_pay_date'], record['record_date']
    for k in K:
        assumed = trade[center + k]
        dates[e, k] = assumed
        admitted[e, k] = assumed <= min(rec, scheduled)
        expect(out_dates[(*e, str(k))], assumed_ex_date=assumed, record_date=rec,
               record_status=record['record_status'], ex_after_record=yes(assumed > rec),
               ex_after_conditional_pay=yes(assumed > scheduled), chronology_consistent=yes(admitted[e, k]))
        for s in 'ABCD':
            rr = scenarios[(*e, s, str(k))]
            expect(rr, assumed_ex_date=assumed, account_credit_time='UNKNOWN', account_available_amount='UNKNOWN')
            gross[e, s, k] = ticks(rr['conditional_gross_usd'])
            assert gross[e, s, k] == int(rr['units_before_assumed_ex']) * ticks(record['gross_usd_per_historical_share'])
    candidate = settle[bisect_left(settle, scheduled)]
    first = bisect_right(trade, candidate)
    expect(pay[e], first_settlement_on_or_after_scheduled=candidate, first_trade_open_after_settlement=trade[first],
           account_credit_time='UNKNOWN', account_available_time='UNKNOWN', account_available_amount='UNKNOWN')
    meaning = ('ASSUME_PAYMENT_ON_DEADLINE_NOT_EARLIEST' if record['scheduled_pay_qualifier'] == 'ON_OR_BEFORE'
               else 'ASSUME_PAYMENT_ON_PAYABLE_DATE')
    for delay in DELAYS:
        opens[e, delay] = trade[first + delay]
        expect(out_delay[(*e, str(delay))], first_settlement_date=candidate, base_first_open=trade[first],
               delayed_open=opens[e, delay], pay_qualifier=record['scheduled_pay_qualifier'], interpretation=meaning)

assert all(admitted[e, 0] for e in events) and sum(admitted.values()) == 151
by_symbol = {(row['symbol'], e[1]): e for e, row in events.items()}
assert [opens[by_symbol['FE', '2020-02-06'], d] for d in DELAYS] == ['2020-03-03', '2020-03-04', '2020-03-10', '2020-03-31']
assert [opens[by_symbol['D', '2020-12-03'], d] for d in DELAYS] == ['2020-12-22', '2020-12-23', '2020-12-30', '2021-01-22']
assert [opens[by_symbol['DG', f'2020-{month}-06'], 0] for month in ('01', '04', '07')] == ['2020-01-22', '2020-04-22', '2020-07-22']
assert opens[by_symbol['PAYX', '2020-01-31'], 5] == '2020-02-28'
ce = by_symbol['CAG', '2020-08-03']
assert dates[ce, -1] == '2020-07-31' < opens[ce, 0]
flips = set()
for l, r in combinations('ABCD', 2):
    opts = {e: {k: gross[e, l, k] - gross[e, r, k] for k in K} for e in events}
    ranges = bounds(opts)
    central = ranges[0][0]
    assert central < 0 and ranges[0] == (central, central)
    loss = reverse = 'NOT_WITHIN_0_30'
    for b, (low, high) in enumerate(ranges):
        row = pair_rows[l, r, str(b)]
        assert (ticks(row['minimum_difference_usd']), ticks(row['maximum_difference_usd'])) == (low, high)
        expect(row, strict_sign_lost=yes(high >= 0), strict_sign_reversed=yes(high > 0), status='COMPLETE')
        witness(row['minimum_shift_witness'], opts, b, low)
        witness(row['maximum_shift_witness'], opts, b, high)
        if high >= 0 and loss == 'NOT_WITHIN_0_30':
            loss = b
        if high > 0 and reverse == 'NOT_WITHIN_0_30':
            reverse = b
    old = d22[l, r]
    assert ranges[-1] == (ticks(old['minimum_difference_usd']), ticks(old['maximum_difference_usd']))
    count = 0
    for e, choices in opts.items():
        for k, value in choices.items():
            if k == 0:
                continue
            total = central + value - choices[0]
            key = (l, r, *e, str(k))
            row = p_singles[key]
            assert ticks(row['shifted_total_usd']) == total
            expect(row, assumed_ex_date=dates[e, k], record_status=events[e]['record_status'],
                   chronology_consistent=yes(admitted[e, k]), strict_sign_reversed=yes(total > 0))
            if total > 0:
                flips.add(key)
                count += 1
    expect(p_summary[l, r], first_budget_strict_sign_lost=loss, first_budget_strict_sign_reversed=reverse,
           single_shift_sign_reversals=count)

assert flips == set(p_flips) and all(p_flips[k] == p_singles[k] for k in flips)
for k in K:
    assert ticks(cag[(*ce, str(k))]['C_minus_D_usd']) == gross[ce, 'C', k] - gross[ce, 'D', k]
assert (cag[(*ce, '0')]['C_units'], cag[(*ce, '0')]['D_units']) == ('268', '307')
assert (cag[(*ce, '1')]['C_units'], cag[(*ce, '1')]['D_units']) == ('0', '0')
assert sum(ticks(p_flips[k]['shifted_total_usd']) == 6490000 for k in flips) == 3

negatives = {}
for (s, signal), reference in cash.items():
    initial = ticks(reference['cash_after_reserve_usd'])
    base = {e: gross[e, s, 0] if opens[e, 0] <= signal else 0 for e in events}
    base_sum = sum(base.values())
    delta = {}
    for d in DELAYS:
        for e in events:
            included = opens[e, d] <= signal
            row = ledger[(s, signal, *e, str(d))]
            expect(row, delayed_included_on_signal=yes(included), record_status=events[e]['record_status'])
            assert ticks(row['base_event_contribution_usd']) == base[e]
            for k in K:
                value = gross[e, s, k] if included else 0
                delta[e, d, k] = value - base[e]
                assert ticks(row[f'shift_{k}_delta_usd']) == delta[e, d, k]
                expect(row, **{f'shift_{k}_ex_after_signal': yes(dates[e, k] > signal)})
    for scope in ('ALL', 'CONSISTENT'):
        achieved, inputs = {}, {}
        for d in DELAYS:
            opts = {e: {k: delta[e, d, k] for k in K if scope == 'ALL' or admitted[e, k]} for e in events}
            inputs[d] = opts
            achieved[d] = bounds(opts)
            for b, (low, high) in enumerate(achieved[d]):
                row = variants[s, signal, scope, str(d), str(b)]
                for name, lo, hi in (('change_usd', low, high),
                                     ('conditional_reserve_usd', initial + low, initial + high),
                                     ('variant_accumulated_gross_usd', base_sum + low, base_sum + high)):
                    assert (ticks(row['minimum_' + name]), ticks(row['maximum_' + name])) == (lo, hi)
                assert ticks(row['base_accumulated_gross_usd']) == base_sum
                witness(row['minimum_shift_witness'], opts, b, low)
                witness(row['maximum_shift_witness'], opts, b, high)
        assert achieved[0][0] == (0, 0)
        first = 'NOT_WITHIN_0_30'
        for b in range(31):
            low = min(achieved[d][b][0] for d in DELAYS)
            high = max(achieved[d][b][1] for d in DELAYS)
            row = envelope[s, signal, scope, str(b)]
            assert (ticks(row['minimum_conditional_reserve_usd']), ticks(row['maximum_conditional_reserve_usd'])) == (initial + low, initial + high)
            for label, amount in (('minimum', low), ('maximum', high)):
                witness(row[label + '_shift_witness'], inputs[int(row[label + '_common_delay'])], b, amount)
            if initial + low < 0 and first == 'NOT_WITHIN_0_30':
                first = b
        row = summary[s, signal, scope]
        expect(row, first_budget_negative_for_any_delay=first, nonnegative_for_all_combinations=yes(first == 'NOT_WITHIN_0_30'),
               central_hypothesis_in_scope='YES')
        for label, b, delays in (('delay_only', 0, DELAYS), ('ex_only', 30, (0,)), ('combined', 30, DELAYS)):
            assert ticks(row[label + '_min_reserve_usd']) == initial + min(achieved[d][b][0] for d in delays)
            assert ticks(row[label + '_max_reserve_usd']) == initial + max(achieved[d][b][1] for d in delays)
        if first != 'NOT_WITHIN_0_30':
            negatives[s, signal, scope] = first, ticks(row['combined_min_reserve_usd'])

assert negatives == {('B', '2020-11-30', 'ALL'): (2, -50409580), ('B', '2020-11-30', 'CONSISTENT'): (3, -3629580)}
print('PASS: 186 pair bounds, 1080 single shifts, 4320 event contributions, 8928 fixed-delay bounds, 2232 envelopes, 72 summaries')
print('negative states', negatives)
module = runpy.run_path(str(OUT / 'run_d23.py'))
from decimal import Decimal
calendar_model = module['Calendar'](list(calendar.values()))
assert calendar_model.shifted(trade[0], -1) is None
assert calendar_model.availability(trade[-1], 20, trade[-1]) == (None, False, 'LATER_THAN_CALENDAR_HORIZON')
assert calendar_model.availability(trade[-1], 20, '2021-12-31') == (None, None, 'UNKNOWN_OUTSIDE_CALENDAR')
assert calendar_model.availability(None, 20, trade[-1]) == (None, None, 'UNKNOWN_FIRST_OPEN_OR_SIGNAL')
assert module['contribution'](Decimal(0), True) == 0
assert module['contribution'](None, True) is None
assert module['contribution'](Decimal(0), None) is None
assert module['contribution'](None, False) == 0
assert module['csv_bytes']([], ['a', 'b']) == b'a,b\n'
assert module['all_known']([True, None]) is None
assert module['all_known']([True, False, None]) is False
assert module['all_known']([True, True]) is True
assert module['first_budget_for_sign'](0, [], [], module['loss_of_sign']) == 'NO_STRICT_SIGN_AT_CENTER'
synthetic = {('X', '2020-08-03'): {0: Decimal(-1), 1: Decimal(0)},
             ('Y', '2020-08-03'): {0: Decimal(0), 1: Decimal(1)}}
mn = module['extrema_by_budget'](synthetic, 'min')
mx = module['extrema_by_budget'](synthetic, 'max')
assert module['first_budget_for_sign'](-1, mn, mx, module['loss_of_sign']) == 1
assert module['first_budget_for_sign'](-1, mn, mx, module['sign_reversed']) == 2
synthetic_sale = {'2020-08-03': -268}
assert [268 + sum(q for day, q in synthetic_sale.items() if day < ex)
        for ex in ('2020-08-03', '2020-08-04')] == [268, 0]
assert calendar_model.availability(opens[ce, 0], 0, '2020-07-31')[1] is False
assert calendar_model.availability(opens[by_symbol['FE', '2020-02-06'], 0], 20, '2020-03-31')[1] is True
print('PASS: calendar edge, zero and UNKNOWN, zero versus sign reversal, no initial strict sign, empty CSV, central chronology, sale on ex, opening on or after signal')
raw = module['load_inputs']()
source = module['prepare'](raw)
rows = list(source['scenarios'].values())
for row in rows:
    central = source['scenarios'][row['security_id'], row['ex_date_queue'], row['series'], '0']
    row['units_before_assumed_ex'] = central['units_before_assumed_ex']
    row['conditional_gross_usd'] = central['conditional_gross_usd']
    row['difference_from_central_usd'] = '0.0000'
for (left, right), row in source['pairs'].items():
    central = sum(module['decimal'](source['scenarios'][(*e, left, '0')]['conditional_gross_usd'])
                  - module['decimal'](source['scenarios'][(*e, right, '0')]['conditional_gross_usd']) for e in source['events'])
    row['minimum_difference_usd'] = row['maximum_difference_usd'] = str(central)
trial = dict(raw, **{'scenarios.csv': module['csv_bytes'](rows),
                     'pair_bounds.csv': module['csv_bytes'](list(source['pairs'].values()))})
result, numbers = module['calculate'](trial)
assert numbers['single_sign_reversals'] == 0 and not result['pair_sign_reversals.csv']
assert len(module['csv_bytes']([], list(result['pair_single_shifts.csv'][0])).splitlines()) == 1

data = module['prepare'](raw)
unknown_event = next(iter(data['events']))
data['dates'][unknown_event, 0]['valid'] = None
_, _, _, trial_summary = module['cash_analysis'](data)
assert sum(row['scope'] == 'CONSISTENT' and row['central_hypothesis_in_scope'] == 'UNKNOWN' for row in trial_summary) == 36
assert sum(row['scope'] == 'ALL' and row['central_hypothesis_in_scope'] == 'YES' for row in trial_summary) == 36
print('PASS: end-to-end no reversals and unknown center chronology')
