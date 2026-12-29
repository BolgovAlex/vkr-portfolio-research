"""Изолированный перенос номиналов без изменения учебных количеств."""

from rights import accrue, release


OLD = (60, 80)
DECEMBER_SALE = 399_880_000
MODES = ('FULL', 'DELAY_B')
KINDS = ('S', 'A', 'B')


def shift(month, count=1):
    year, number = map(int, month.split('-'))
    target_year, target_index = divmod(year * 12 + number - 1 + count, 12)
    return f'{target_year:04d}-{target_index + 1:02d}'


def totals_by_kind(claims):
    totals = dict.fromkeys(KINDS, 0)
    for key, amount in claims.items():
        totals[key[-1]] += amount
    return totals


def confirmed_at_open(month, claims, mode):
    return tuple(sorted(key for key in claims
                        if shift(key[:7], 2 if mode == 'DELAY_B' and key[-1] == 'B' else 1) == month))


def opening_step(month, mode, cash, claims):
    confirmed = confirmed_at_open(month, claims, mode)
    opening, pending = release(cash, claims, confirmed)
    if opening + sum(pending.values()) != cash + sum(claims.values()):
        raise ValueError(f'STOP RELEASE_NOMINAL_MISMATCH {month} {mode}')
    return opening, pending, confirmed


def ledger_row(month, mode, cash, opening, pending, confirmed, released, new):
    if pending.keys() & new.keys():
        raise ValueError(f'STOP DUPLICATE_NEW_CLAIM {month} {mode}')
    end_claims = {**pending, **new}
    open_amounts = totals_by_kind(end_claims)
    delayed_b = sum(value for key, value in pending.items() if key.endswith('/B') and shift(key[:7]) <= month)
    return {
        'month': month, 'mode': mode, 'old_a': OLD[0], 'old_b': OLD[1], 'cash_before_micro': cash,
        'confirmed_keys': '|'.join(confirmed), 'confirmed_sale_micro': released['S'],
        'confirmed_right_a_micro': released['A'], 'confirmed_right_b_micro': released['B'],
        'opening_cash_micro': opening, 'pending_after_release_micro': sum(pending.values()),
        'delayed_right_b_micro': delayed_b, 'nominal_after_release_micro': opening + sum(pending.values()),
        'new_sale_micro': new.get(f'{month}/S', 0), 'new_right_a_micro': new.get(f'{month}/A', 0),
        'new_right_b_micro': new.get(f'{month}/B', 0), 'pending_sale_end_micro': open_amounts['S'],
        'pending_right_a_end_micro': open_amounts['A'], 'pending_right_b_end_micro': open_amounts['B'],
        'pending_end_micro': sum(end_claims.values()), 'nominal_end_micro': opening + sum(end_claims.values()),
    }, end_claims


def simulate(months, later):
    """На каждом шаге сначала погашает старые требования и затем читает текущие ставки."""
    states = {mode: (0, {}) for mode in MODES}
    paid = {mode: set() for mode in MODES}
    previous = None
    timeline, comparisons = [], []
    later = iter(later)
    for month in months:
        if previous is not None and shift(previous) != month:
            raise ValueError(f'STOP NONCONSECUTIVE_MONTH {month}')
        previous = month
        openings = {mode: opening_step(month, mode, *states[mode]) for mode in MODES}
        values = next(later, None)
        if values is None:
            raise ValueError(f'UNKNOWN LATER_ROW {month}')
        if values['month'] != month:
            raise ValueError(f'STOP TEACHING_MONTH_MISMATCH {month} {values["month"]}')
        new = accrue(month, OLD, (values['unit_a'], values['unit_b']), DECEMBER_SALE if month.endswith('-12') else 0)
        comparisons.append(compare_month(month, states, openings, new, paid, timeline))
    if next(later, None) is not None:
        raise ValueError('STOP EXTRA_TEACHING_ROWS')
    return timeline, comparisons, states


def compare_month(month, states, openings, new, paid, timeline):
    rows = {}
    for mode in MODES:
        cash, claims = states[mode]
        opening, pending, confirmed = openings[mode]
        if paid[mode].intersection(confirmed):
            raise ValueError(f'STOP REPLAYED_TEACHING_CLAIM {month} {mode}')
        paid[mode].update(confirmed)
        released = totals_by_kind({key: claims[key] for key in confirmed})
        row, end_claims = ledger_row(month, mode, cash, opening, pending, confirmed, released, new)
        states[mode] = opening, end_claims
        rows[mode] = row
        timeline.append(row)
    full, delay = (rows[mode] for mode in MODES)
    gap = full['opening_cash_micro'] - delay['opening_cash_micro']
    if (full['nominal_end_micro'] != delay['nominal_end_micro'] or gap != delay['delayed_right_b_micro']
            or gap != delay['pending_after_release_micro'] - full['pending_after_release_micro']):
        raise ValueError(f'STOP DELAY_NOMINAL_MISMATCH {month}')
    return {'month': month, 'full_opening_cash_micro': full['opening_cash_micro'],
            'delay_opening_cash_micro': delay['opening_cash_micro'], 'opening_cash_gap_micro': gap,
            'full_pending_end_micro': full['pending_end_micro'], 'delay_pending_end_micro': delay['pending_end_micro'],
            'nominal_end_micro': full['nominal_end_micro']}


def call_examples():
    start = accrue('2020-12', OLD, (250_000, 100_000), DECEMBER_SALE)
    cash, pending = 0, start
    calls = []
    for month, case, confirmed in (
        ('2020-12', 'ACCRUAL', ()), ('2021-01', 'SALE_RELEASED', ('2020-12/S',)),
        ('2021-02', 'A_RELEASED', ('2020-12/A',)), ('2021-03', 'LATE_B_RELEASED', ('2020-12/B',)),
    ):
        opening, left = release(cash, pending, confirmed)
        calls.append({'case': case, 'month': month, 'cash': cash, 'claims': pending, 'confirmed': confirmed,
                      'opening': opening, 'pending': left, 'nominal': opening + sum(left.values()),
                      'status': 'OK', 'reason': ''})
        cash, pending = opening, left
    for name, month, cash, claims, confirmed in (
        ('REPLAY_SALE_NEXT_YEAR', '2021-01', calls[1]['opening'], calls[1]['pending'], ('2020-12/S',)),
        ('DUPLICATE_B_IN_BATCH', '2021-03', calls[2]['opening'], calls[2]['pending'], ('2020-12/B', '2020-12/B')),
        ('B_AMOUNT_UNKNOWN', '2021-01', 0, {**start, '2020-12/B': None}, ('2020-12/S',)),
        ('EQUAL_AMOUNT_SEPARATE_KEYS', '2021-03', 0, {'2020-12/B': 8_000_000, '2021-01/A': 8_000_000}, ('2021-01/A',)),
    ):
        try:
            opening, left = release(cash, claims, confirmed)
        except ValueError as error:
            status, _, reason = str(error).partition(' ')
            opening, left, nominal = None, None, None
        else:
            status, reason = 'OK', ''
            nominal = opening + sum(left.values())
        calls.append({'case': name, 'month': month, 'cash': cash, 'claims': claims, 'confirmed': confirmed,
                      'opening': opening, 'pending': left, 'nominal': nominal, 'status': status, 'reason': reason})
    return calls
