from collections import Counter
import csv
from datetime import date, timedelta
from fractions import Fraction
from itertools import combinations
import json
from pathlib import Path
import runpy

if not __debug__:
    raise RuntimeError('Assertions must be enabled')

HQ = Path('research/hq_reviews/r17')
OUT = Path('research/individual_d22')
UNKNOWN = 'UNKNOWN'
SHIFTS = range(-3, 4)
SERIES = 'ABCD'
CHANGES = 'm3 m2 m1 ex p1 p2 p3'.split()


def read(folder, name, key, size):
    with (folder / (name + '.csv')).open(newline='', encoding='utf-8-sig') as file:
        rows = list(csv.DictReader(file))
    lookup = {tuple(row[c] for c in key.split()): row for row in rows}
    assert len(lookup) == len(rows) == size, name
    return lookup


def check(row, **expected):
    for key, value in expected.items():
        assert row[key] == str(value), (key, value, row)


def yes(flag):
    return 'YES' if flag else 'NO'


def usd(ticks):
    whole, remainder = divmod(abs(ticks), 10000)
    return ('-' if ticks < 0 else '') + f'{whole}.{remainder:04}'


def check_account(row):
    check(row, **{c: UNKNOWN for c in ('account_credit_time', 'account_available_time',
                                      'account_available_amount', 'timezone') if c in row})


def rejects(operation, error):
    try:
        operation()
    except error as exc:
        return str(exc)
    raise AssertionError('Expected rejection was missing')


events = read(HQ, 'events', 'security_id ex_date_queue', 30)
windows = read(HQ, 'windows', 'security_id ex_date series', 120)
calendar = read(HQ, 'calendar', 'date', 487)
calculated = read(OUT, 'calendar_comparison', 'security_id ex_date_queue', 30)
payments = read(OUT, 'payment_calendar', 'security_id ex_date_queue', 30)
results = read(OUT, 'windows_result', 'security_id ex_date_queue series', 120)
scenarios = read(OUT, 'scenarios', 'security_id ex_date_queue series shift_sessions', 840)
uniform = read(OUT, 'uniform_totals', 'series shift_sessions', 28)
series_bounds = read(OUT, 'series_summary', 'series', 4)
pairs = read(OUT, 'pair_bounds', 'series_left series_right', 6)
witnesses = read(OUT, 'pair_witnesses', 'series_left series_right security_id ex_date_queue', 180)

days = sorted(d for d, in calendar)
assert days == [(date(2019, 12, 1) + timedelta(days=n)).isoformat() for n in range(487)]
trading = [d for d in days if calendar[d,]['xnys_trading_session'] == '1']
settlement = [d for d in days if calendar[d,]['candidate_standard_equity_settlement_day'] == '1']
assert (len(trading), len(settlement)) == (335, 333)
assert set(trading) - set(settlement) == {'2020-10-12', '2020-11-11'}
t2 = {}
for d in trading:
    later = [s for s in settlement if s > d]
    if len(later) >= 2:
        t2[d] = later[1]
        check(calendar[d,], candidate_settlement_date=later[1])
        following = [t for t in trading if t > later[1]]
        if following:
            check(calendar[d,], candidate_first_open_with_proceeds=following[0])

mismatches = {}
other_unknown = []
deadlines = {}
payment_dates = {}
for key, event in events.items():
    sid, ex = key
    record = event['record_date']
    last = max(t for t, settled in t2.items() if settled <= record)
    standard = min(t for t in trading if t > last)
    simple = max(t for t in trading if t < record)
    other = event['prior_other_venue_ex']
    assert standard == ex
    if simple != ex:
        mismatches[event['symbol']] = (record, standard, simple)
    if other == UNKNOWN:
        other_unknown.append((event['symbol'], ex))
    else:
        assert other == standard
    kind = ('TRADING_AND_SETTLEMENT' if record in settlement and record in trading else
            'TRADING_NOT_SETTLEMENT' if record in trading else 'NONTRADING')
    check(calculated[key], last_trade_settling_by_record=last, settlement_for_last_trade=t2[last],
          conditional_standard_ex=standard, simple_trade_before_record=simple, other_venue_ex=other,
          standard_matches_queue='YES', simple_matches_queue=yes(simple == ex), standard_matches_simple=yes(simple == standard),
          standard_matches_other=UNKNOWN if other == UNKNOWN else yes(other == standard),
          other_matches_queue=UNKNOWN if other == UNKNOWN else yes(other == ex), record_calendar_kind=kind,
          record_date=record, record_status=event['record_status'], primary_exchange_ex_status=event['primary_exchange_ex_status'])
    scheduled = event['scheduled_pay_date']
    related_settlement = min(s for s in settlement if s >= scheduled)
    following_open = min(t for t in trading if t > related_settlement)
    payment_dates[event['symbol'], ex] = (scheduled, related_settlement, following_open)
    qualifier = event['scheduled_pay_qualifier']
    if qualifier == 'ON_OR_BEFORE':
        deadlines[event['symbol'], ex] = (scheduled, related_settlement, following_open)
    check(payments[key], scheduled_pay_date=scheduled, first_settlement_on_or_after_scheduled=related_settlement,
          first_trade_open_after_settlement=following_open, scheduled_pay_qualifier=qualifier,
          payment_interpretation='ASSUME_PAYMENT_ON_DEADLINE_NOT_EARLIEST' if qualifier == 'ON_OR_BEFORE' else 'ASSUME_PAYMENT_ON_PAYABLE_DATE',
          issuer_reported_paid_date=event['issuer_paid_date'], issuer_reported_paid_period=event['issuer_paid_period'],
          record_status=event['record_status'], account_status=event['account_status'])
    check_account(payments[key])

assert mismatches == {'GIS': ('2020-04-10', '2020-04-08', '2020-04-09'), 'T': ('2020-10-12', '2020-10-08', '2020-10-09')}
assert set(other_unknown) == {('DG', '2020-01-06'), ('BR', '2020-09-14'), ('ATO', '2020-11-27'), ('AJG', '2020-12-03')}
assert payment_dates['FE', '2020-02-06'] == ('2020-03-01', '2020-03-02', '2020-03-03')
assert payment_dates['D', '2020-12-03'] == ('2020-12-20', '2020-12-21', '2020-12-22')
assert set(deadlines) == {('DG', '2020-01-06'), ('DG', '2020-04-06'), ('DG', '2020-07-06')}
assert sorted(deadlines.values()) == [('2020-01-21', '2020-01-21', '2020-01-22'),
                                     ('2020-04-21', '2020-04-21', '2020-04-22'),
                                     ('2020-07-21', '2020-07-21', '2020-07-22')]
assert payment_dates['RSG', '2020-12-31'] == ('2021-01-15', '2021-01-15', '2021-01-19')
check(calculated['CUSIP.760759100', '2020-12-31'], record_date='2021-01-04', last_trade_settling_by_record='2020-12-30')

assert set(windows) == {(*k, s) for k in events for s in SERIES} == set(results)
amounts = {}
counts = Counter()
for key, window in windows.items():
    event = events[key[:2]]
    center = trading.index(key[1])
    dated_changes = {trading[center + j]: int(window[c]) for j, c in zip(SHIFTS, CHANGES)}
    opening = int(window['opening_units'])
    rate = Fraction(event['gross_usd_per_historical_share']) * 10000
    assert rate.denominator == 1
    units = {j: opening + sum(q for d, q in dated_changes.items() if d < trading[center + j]) for j in SHIFTS}
    gross = {j: units[j] * int(rate) for j in SHIFTS}
    amounts[key] = gross
    for j in SHIFTS:
        row = scenarios[(*key, str(j))]
        check(row, assumed_ex_date=trading[center + j], units_before_assumed_ex=units[j],
              conditional_gross_usd=usd(gross[j]), difference_from_central_usd=usd(gross[j] - gross[0]),
              unknown_reason='NONE', record_status=event['record_status'])
        assert Fraction(row['gross_usd_per_historical_share']) * 10000 == rate
        assert units[j] >= 0
        check_account(row)
        counts['zero'] += units[j] == 0
    delta_minus, delta_plus = gross[-1] != gross[0], gross[1] != gross[0]
    lo, hi = min(gross.values()), max(gross.values())
    result = results[key]
    check(result, opening_units=opening, **{c: window[c] for c in CHANGES},
          **{f'units_shift_{j}': units[j] for j in SHIFTS}, **{f'gross_shift_{j}': usd(gross[j]) for j in SHIFTS},
          units_after_p3=opening + sum(dated_changes.values()), min_gross_usd=usd(lo), max_gross_usd=usd(hi),
          minus_one_changes_amount=yes(delta_minus), plus_one_changes_amount=yes(delta_plus),
          any_one_day_changes_amount=yes(delta_minus or delta_plus), constant_all_seven=yes(lo == hi),
          record_status=event['record_status'], status='COMPLETE')
    assert gross[int(result['min_shift'])] == lo and gross[int(result['max_shift'])] == hi
    s = key[-1]
    counts[s, 'minus'] += delta_minus
    counts[s, 'plus'] += delta_plus
    counts[s, 'either'] += delta_minus or delta_plus
    counts[s, 'constant'] += lo == hi

assert counts['zero'] == 283
assert sum(counts[s, 'either'] for s in SERIES) == 8
assert sum(counts[s, 'constant'] for s in SERIES) == 79
cag = amounts['CUSIP.205887102', '2020-08-03', 'C']
assert (usd(cag[0]), usd(cag[1])) == ('56.9500', '0.0000')

bounds = {}
for s in SERIES:
    by_event = [amounts[(*e, s)] for e in events]
    totals = {j: sum(gross[j] for gross in by_event) for j in SHIFTS}
    for j, total in totals.items():
        check(uniform[s, str(j)], conditional_total_gross_usd=usd(total), events=30)
    lo, hi = min(totals.values()), max(totals.values())
    individual_lo = sum(min(gross.values()) for gross in by_event)
    individual_hi = sum(max(gross.values()) for gross in by_event)
    check(series_bounds[s,], events=30, central_gross_usd=usd(totals[0]), uniform_min_usd=usd(lo), uniform_max_usd=usd(hi),
          individual_min_usd=usd(individual_lo), individual_max_usd=usd(individual_hi),
          uniform_min_shifts='|'.join(str(j) for j in SHIFTS if totals[j] == lo),
          uniform_max_shifts='|'.join(str(j) for j in SHIFTS if totals[j] == hi),
          minus_one_changes_windows=counts[s, 'minus'], plus_one_changes_windows=counts[s, 'plus'],
          either_one_day_changes_windows=counts[s, 'either'], constant_all_seven_windows=counts[s, 'constant'], status='COMPLETE')
    bounds[s] = [usd(v) for v in (lo, hi, individual_lo, individual_hi)]

pair_values = {}
for a, b in combinations(SERIES, 2):
    minimum = maximum = 0
    for event in events:
        differences = {j: amounts[(*event, a)][j] - amounts[(*event, b)][j] for j in SHIFTS}
        witness = witnesses[(a, b, *event)]
        low, high = min(differences.values()), max(differences.values())
        check(witness, minimum_difference_usd=usd(low), maximum_difference_usd=usd(high), status='COMPLETE')
        assert differences[int(witness['minimum_shift'])] == low
        assert differences[int(witness['maximum_shift'])] == high
        minimum += low
        maximum += high
    check(pairs[a, b], minimum_difference_usd=usd(minimum), maximum_difference_usd=usd(maximum), events=30,
          assumption='ONE_SHARED_SHIFT_PER_EVENT_FOR_BOTH_SERIES', status='COMPLETE')
    pair_values[a+'-'+b] = [usd(minimum), usd(maximum)]

fixed_payment = next(iter(payments.values()))
for field, value in [('account_available_amount', '0'), ('account_available_amount', '56.9500'),
                     ('account_credit_time', fixed_payment['scheduled_pay_date'])]:
    rejects(lambda: check_account(dict(fixed_payment, **{field: value})), AssertionError)

module = runpy.run_path(str(OUT / 'run_d22.py'))
model = module['Calendar'](list(calendar.values()))
assert model.shifted(trading[0], -1) is None and model.shifted(trading[-1], 1) is None
missing = [r for (d,), r in calendar.items() if d != '2020-04-10']
assert rejects(lambda: module['Calendar'](missing), ValueError) == 'calendar gap'
assert module['positions'](0, [4, -1, 2, -3, 5, -1, 999]) == (dict(zip(SHIFTS, (0, 4, 3, 5, 2, 7, 6))), 1005)
assert module['positions'](0, [None, 1, 2, 3, 4, 5, 6]) == ({-3: 0, **{j: None for j in range(-2, 4)}}, None)
dg = events['CUSIP.256677105', '2020-01-06']
comparison, _ = module['calendar_outputs']([dict(dg, ex_date_queue='2020-01-03', prior_other_venue_ex='2020-01-06')], model)
check(comparison[0], standard_matches_queue='NO', other_matches_queue='NO', standard_matches_simple='YES', standard_matches_other='YES')
comparison, payment = module['calendar_outputs']([dict(dg, record_date=UNKNOWN, scheduled_pay_date=UNKNOWN)], model)
check(comparison[0], conditional_standard_ex=UNKNOWN, standard_matches_simple=UNKNOWN, standard_matches_other=UNKNOWN)
check(payment[0], first_settlement_on_or_after_scheduled=UNKNOWN, first_trade_open_after_settlement=UNKNOWN,
      issuer_reported_paid_date=UNKNOWN)
check_account(payment[0])

key_with_missing = ('CUSIP.256677105', '2020-01-06', 'A')
modified = [dict(w, opening_units='0', m3=UNKNOWN) if k == key_with_missing else w for k, w in windows.items()]
tested_windows, tested_scenarios, tested_amounts = module['assess_windows'](list(events.values()), modified, model)
for row in tested_scenarios:
    if (row['security_id'], row['ex_date_queue'], row['series']) == key_with_missing:
        is_zero = row['shift_sessions'] == -3
        check(row, units_before_assumed_ex='0' if is_zero else UNKNOWN, conditional_gross_usd='0.0000' if is_zero else UNKNOWN,
              difference_from_central_usd=UNKNOWN, unknown_reason='NONE' if is_zero else 'INPUT_UNKNOWN')
_, tested_series, tested_pairs, _ = module['aggregates'](list(events.values()), tested_windows, tested_amounts)
check(next(r for r in tested_series if r['series'] == 'A'), individual_min_usd=UNKNOWN, uniform_min_usd=UNKNOWN, status=UNKNOWN)
for row in tested_pairs:
    check(row, status=UNKNOWN if row['series_left'] == 'A' else 'COMPLETE')

summary = json.loads((OUT / 'summary.json').read_text())
assert sum(r['issuer_paid_date'] != UNKNOWN for r in events.values()) == 4
assert summary['account_credit_known'] == 0 and summary['unknown_scenarios'] == 0
print(json.dumps({'status': 'PASS', 'calendar': 30, 'payments': 30, 'windows': 120,
                  'scenarios': 840, 'witnesses': 180, 'series_bounds': bounds, 'pair_bounds': pair_values,
                  'negative_controls': ['calendar_gap', 'calendar_edge', 'same_day_ex_and_both_shifts',
                       'zero_and_unknown', 'three_cash_substitutions', 'unknown_aggregates',
                       'unknown_payment', 'direct_ex_comparisons']}, sort_keys=True))
