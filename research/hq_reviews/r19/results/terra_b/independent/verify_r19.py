import csv
from collections import Counter
from fractions import Fraction
from hashlib import sha256
from itertools import product
import json
from pathlib import Path

if not __debug__:
    raise RuntimeError('Assertions must be enabled')

OUT = Path('research/hq_reviews/r19/results/terra_b')
SERIES = 'BCD'
POLICY = dict(zip(SERIES, 'BHM'))
DELAYS = (0, 1, 5, 20)
SCOPES = ('ALL', 'CONSISTENT')
SHIFTS = range(-3, 4)
NOV = '2020-11-30'


def index(path, fields, count):
    with Path(path).open(newline='', encoding='utf-8-sig') as file:
        rows = list(csv.DictReader(file))
    result = {tuple(r[f] for f in fields.split()): r for r in rows}
    assert len(result) == len(rows) == count, path
    return result


def money(value):
    exact = Fraction(value) * 1000000
    assert exact.denominator == 1, value
    return int(exact)


def yes(value):
    return 'YES' if value else 'NO'


def ranges(options):
    lows, highs = [0], [0]
    for choices in options.values():
        lo, hi = [None] * (len(lows) + 1), [None] * (len(highs) + 1)
        for used, old in enumerate(lows):
            if old is None:
                continue
            for shift, delta in choices.items():
                target = used + (shift != 0)
                a, b = old + delta, highs[used] + delta
                lo[target] = a if lo[target] is None else min(lo[target], a)
                hi[target] = b if hi[target] is None else max(hi[target], b)
        lows, highs = lo, hi
    return [(min(x for x in lows[:n+1] if x is not None),
             max(x for x in highs[:n+1] if x is not None)) for n in range(len(lows))]


def vector(encoded, options, budget):
    pairs = json.loads(encoded, object_pairs_hook=list)
    result = {tuple(name.rsplit('@', 1)): k for name, k in pairs}
    assert len(pairs) == len(result) <= budget and set(result) <= set(options)
    assert all(type(k) is int and k in SHIFTS and k != 0 for k in result.values())
    return result


def apply(options, assignment):
    return sum(row[assignment.get(event, 0)] for event, row in options.items())


pins = {
    'research/hq_reviews/r18/cash.csv': 'a0d36596b923faeafa8f387e7f026c29e4258c770239a5c332112194c22c916f',
    'research/individual_d23/cash_ledger.csv': 'fd165f58514d102ddecb63376c73604fbe11151dc687f9b5984575ddf5c3041d',
    'research/individual_d23/cash_variants.csv': 'dac36fc53fd7c7583f78e23de59a20d349aff697e2e0e04224ab7bcfef6dd03d',
}
assert all(sha256(Path(p).read_bytes()).hexdigest() == digest for p, digest in pins.items())
cash = index(list(pins)[0], 'series signal', 36)
ledger = index(list(pins)[1], 'series signal security_id ex_date_queue delay_sessions', 4320)
variants = index(list(pins)[2], 'series signal scope delay_sessions budget_at_most', 8928)
base_rows = index(OUT / 'book_baselines.csv', 'series signal', 36)
budget_rows = index(OUT / 'budget_grid.csv', 'signal delay_sessions scope budget_at_most', 2976)
grid = index(OUT / 'first_deficit.csv', 'signal delay_sessions scope', 96)
witness = index(OUT / 'shared_witness_books.csv', 'signal delay_sessions scope series', 6)
changes = index(OUT / 'shared_witness_events.csv', 'signal delay_sessions scope security_id ex_date_queue', 5)
control = index(OUT / 'control_B_2020_11_30.csv', 'delay_sessions scope budget_at_most', 32)

days = sorted({signal for _, signal in cash})
events = sorted({(sid, ex) for _, _, sid, ex, _ in ledger})
assert len(days) == 12 and len(events) == 30
computed, inputs, initial, bases = {}, {}, {}, {}
for (s, day), record in cash.items():
    opening = initial[s, day] = money(record['cash_after_reserve_usd'])
    base = bases[s, day] = sum(money(ledger[(s, day, *e, '0')]['base_event_contribution_usd']) for e in events)
    row = base_rows[s, day]
    assert (money(row['archive_cash_after_reserve_usd']), money(row['base_conditional_accumulated_usd'])) == (opening, base)
    assert row['policy'] == POLICY[s]
    assert all(row[field] == 'UNKNOWN' for field in ('reserved_purchase_requirement_usd', 'spendable_account_funds_usd', 'actual_account_credit_usd'))
    for delay, scope in product(DELAYS, SCOPES):
        options = {}
        for e in events:
            r = ledger[(s, day, *e, str(delay))]
            base_event = money(r['base_event_contribution_usd'])
            assert base_event == money(r['central_gross_usd']) * (r['base_first_open'] <= day)
            included = r['delayed_open'] <= day
            assert r['delayed_included_on_signal'] == yes(included)
            exact = {k: money(r[f'shift_{k}_gross_usd']) * included - base_event for k in SHIFTS}
            assert all(exact[k] == money(r[f'shift_{k}_delta_usd']) for k in SHIFTS)
            options[e] = {k: exact[k] for k in SHIFTS if scope == 'ALL' or r[f'shift_{k}_consistent'] == 'YES'}
        inputs[s, day, delay, scope] = options
        for n, (lo, hi) in enumerate(ranges(options)):
            r = variants[s, day, scope, str(delay), str(n)]
            assert r['status'] == 'COMPLETE'
            assert (money(r['initial_cash_after_reserve_usd']), money(r['base_accumulated_gross_usd'])) == (opening, base)
            for label, edge in (('minimum', lo), ('maximum', hi)):
                assert money(r[label + '_change_usd']) == edge
                assert money(r[label + '_conditional_reserve_usd']) == opening + edge
                assert money(r[label + '_variant_accumulated_gross_usd']) == base + edge
                assert apply(options, vector(r[label + '_shift_witness'], options, n)) == edge
            assert r['negative_reserve_possible'] == yes(opening + lo < 0)
            if delay == n == 0:
                assert lo == hi == 0
            computed[s, day, delay, scope, n] = opening + lo
            if (s, day) == ('B', NOV) and n <= 3:
                assert money(control[str(delay), scope, str(n)]['minimum_conditional_reserve_usd']) == opening + lo

firsts, counts = {}, Counter()
for day, delay, scope in product(days, DELAYS, SCOPES):
    first = None
    for n in range(31):
        values = {s: computed[s, day, delay, scope, n] for s in SERIES}
        worst = min(values, key=values.get)
        relevant = budget_rows[day, str(delay), scope, str(n)]
        actual = tuple(money(relevant[name + '_lower_reserve_usd']) for name in ('B', 'H_C', 'M_D'))
        assert actual == tuple(values.values())
        assert (money(relevant['worst_lower_reserve_usd']), relevant['worst_series']) == (values[worst], worst)
        assert relevant['at_least_one_book_deficit_possible'] == yes(values[worst] < 0)
        if first is None and values[worst] < 0:
            first = (n, worst)
    r = grid[day, str(delay), scope]
    assert r['first_deficit_budget'] == (str(first[0]) if first else 'NO_DEFICIT_THROUGH_30')
    if not first:
        continue
    n, origin = first
    firsts[day, delay, scope] = n, origin
    assert (r['first_deficit_witness_budget'], r['first_deficit_witness_series']) == (str(n), origin)
    assigned = vector(r['witness_vector'], inputs[origin, day, delay, scope], n)
    for s in SERIES:
        w = witness[day, str(delay), scope, s]
        options = inputs[s, day, delay, scope]
        assert vector(w['same_shared_vector'], options, n) == assigned
        expected = initial[s, day] + apply(options, assigned)
        assert money(w['shared_vector_reserve_usd']) == expected
        assert money(w['own_individual_minimum_usd']) == computed[s, day, delay, scope, n]
        assert w['shared_vector_deficit'] == yes(expected < 0)
        if s == origin:
            assert expected == computed[s, day, delay, scope, n] < 0
    for (sid, ex), k in assigned.items():
        w = changes[day, str(delay), scope, sid, ex]
        own = ledger[origin, day, sid, ex, str(delay)]
        assert int(w['shift_sessions']) == k
        assert w['chronology_consistent'] == own[f'shift_{k}_consistent']
        assert w['record_status'] == own['record_status']

assert firsts == {(NOV, 20, 'ALL'): (2, 'B'), (NOV, 20, 'CONSISTENT'): (3, 'B')}
assert [computed['B', NOV, delay, 'ALL', 0] for delay in DELAYS] == [288387920]*3 + [78950420]
scope, delay, n = 'CONSISTENT', 20, 3
all_options = [inputs[s, NOV, delay, scope] for s in SERIES]
effective = {e: [k for k in all_options[0][e] if k != 0 and
                 any(book[e][k] != book[e][0] for book in all_options)] for e in events}
effective = {e: ks for e, ks in effective.items() if ks}
for ks in product(*([0] + options for options in effective.values())):
    if sum(k != 0 for k in ks) > n:
        continue
    assignment = dict(zip(effective, ks))
    counts['vectors'] += 1
    reached = {s for s, book in zip(SERIES, all_options)
               if initial[s, NOV] + apply(book, assignment) == computed[s, NOV, delay, scope, n]}
    counts['B'] += 'B' in reached
    counts['HM'] += {'C', 'D'} <= reached
    counts['B_and_another'] += 'B' in reached and len(reached) > 1
assert counts == {'vectors': 286, 'B': 12, 'HM': 6, 'B_and_another': 0}
print('PASS | 36 baselines | 96 cells | 2976 budgets | 8928 independent bounds | 17856 witnesses')
print('B 30.11 | delay 20 | first deficits ALL=2, CONSISTENT=3 | budget zero=78.950420 USD')
print('286 effective assignments | B minima=12 | H and M minima=6 | B and another minimum=0')

from decimal import Decimal as D
import runpy

module = runpy.run_path(str(OUT / 'run_cash.py'))
raw = module['load_inputs']()
prepared = module['prepare'](raw)
probe_key = ('B', '2020-11-30', 'ALL', '20', '2')
prepared['variants'][probe_key]['maximum_shift_witness'] = 'UNKNOWN'
checked, _ = module['validate_variants'](prepared)
assert checked[probe_key]['lower'] == D('-12.489580') and checked[probe_key]['upper'] is None
_, trial_grid, _, _, _ = module['grid_analysis'](prepared, checked)
cell = next(r for r in trial_grid if (r['signal'], r['delay_sessions'], r['scope']) == ('2020-11-30', 20, 'ALL'))
assert cell['first_deficit_budget'] == 2

variants_trial = module['rows'](raw['cash_variants.csv'])
key_fields = ('series', 'signal', 'scope', 'delay_sessions', 'budget_at_most')
row_trial = next(r for r in variants_trial if tuple(r[f] for f in key_fields) == probe_key)
row_trial['minimum_change_usd'] = '-300.877501'
outputs, status_trial = module['calculate'](dict(raw, **{'cash_variants.csv': module['csv_bytes'](variants_trial)}))
assert set(outputs) == {'book_baselines.csv'} and len(outputs['book_baselines.csv']) == 36
assert status_trial['status'] == 'STOP' and status_trial['first_difference']['key'] == list(probe_key)
assert status_trial['first_difference']['field'] == 'minimum change'
assert module['deficit_flag']([D(0), D(1), D(2)]) is False
assert module['deficit_flag']([D(0), None, D(2)]) is None
assert module['first_deficit']([False, None, True])[:2] == ('UNKNOWN', 2)
try:
    module['parse_vector']('{"X@2020-01-01":1,"X@2020-01-01":2}', 2, {('X', '2020-01-01')}, 'test', probe_key)
except module['StopError'] as error:
    assert error.detail['field'] == 'witness JSON'
else:
    raise AssertionError('duplicate witness key accepted')
print('PASS | partial minimum | strict zero and UNKNOWN | duplicate vector key | first difference with 36 baselines')
