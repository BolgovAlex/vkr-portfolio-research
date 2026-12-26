"""Денежный результат покупки и запас до нуля в целых центах"""

from fractions import Fraction
from math import ceil, floor

from .inputs import END_DAY, ENTRY_DAY, FEE_MICRO_PER_CENT, JAN_DAY, MICRO_PER_CENT, MODELS, SCOPE


PURCHASE_FIELDS = ('model', 'security_id', 'symbol', 'index0', 'shares', 'mark_cents', 'entry_cents', 'limit_cents',
                   'gap_cents', 'jan_cents', 'end_cents', 'signal_notional_micro', 'entry_notional_micro', 'entry_move_micro',
                   'fee_micro', 'entry_debit_micro', 'entry_shortfall_micro', 'right_rate_micro', 'held_right_micro',
                   'hold_price_micro', 'observed_y', 'observed_net_micro', 'jan_net_micro', 'last_price_micro',
                   'last_right_micro', 'last_transition_micro', 'hist_q50', 'ml_q50', 'hist_net_micro', 'ml_net_micro',
                   'actual_minus_hist_micro', 'actual_minus_ml_micro', 'scope')
THRESHOLD_FIELDS = ('model', 'security_id', 'symbol', 'benchmark', 'shares', 'gap_cents', 'base_net_micro',
                    'loss_per_cent_micro', 'extra_at_limit_micro', 'net_at_limit_micro', 'continuous_zero_cents',
                    'first_nonpositive_cent', 'previous_net_micro', 'net_at_first_micro',
                    'first_strict_negative_cent', 'status', 'scope')
BOOK_FIELDS = ('model', 'buys', 'shares', 'entry_notional_micro', 'entry_move_micro', 'fee_micro', 'entry_shortfall_micro',
               'held_right_micro', 'jan_net_micro', 'last_price_micro', 'last_right_micro', 'last_transition_micro',
               'observed_net_micro', 'hist_net_micro', 'ml_net_micro', 'actual_minus_hist_micro', 'actual_minus_ml_micro',
               'scope')
BENCHMARKS = {'OBSERVED': 'observed_net_micro', 'HIST': 'hist_net_micro', 'ML': 'ml_net_micro'}


def ratio(value):
    return f'{value.numerator}/{value.denominator}'


def measure_purchase(purchase, medians):
    shares = purchase['shares']
    mark, entry, jan, end, limit = (purchase[field] for field in ('mark_cents', 'entry_cents', 'jan_cents', 'end_cents', 'limit_cents'))
    fee = purchase['fee_micro']
    signal_notional = shares * mark * MICRO_PER_CENT
    entry_notional = shares * entry * MICRO_PER_CENT
    entry_move = entry_notional - signal_notional
    ex, amount = purchase['ex'], purchase['amount_micro']
    held_rate = amount if ENTRY_DAY < ex <= END_DAY else 0
    jan_rate = amount if ENTRY_DAY < ex <= JAN_DAY else 0
    observed_price = shares * (end - entry) * MICRO_PER_CENT
    observed_right = shares * held_rate
    observed = observed_price + observed_right - fee
    jan_net = shares * ((jan - entry) * MICRO_PER_CENT + jan_rate) - fee
    last_price = shares * (end - jan) * MICRO_PER_CENT
    last_right = shares * (held_rate - jan_rate)
    h50, b50 = medians['HIST'], medians['ML']
    hist_net, ml_net = entry_notional * h50 - fee, entry_notional * b50 - fee
    return {
        **{field: purchase[field] for field in ('model', 'security_id', 'symbol', 'index0', 'shares', 'mark_cents',
                                               'entry_cents', 'limit_cents', 'jan_cents', 'end_cents', 'fee_micro')},
        'gap_cents': limit - entry, 'signal_notional_micro': signal_notional, 'entry_notional_micro': entry_notional,
        'entry_move_micro': entry_move, 'entry_debit_micro': entry_notional + fee, 'entry_shortfall_micro': entry_move + fee,
        'right_rate_micro': held_rate, 'held_right_micro': observed_right, 'hold_price_micro': observed_price,
        'observed_y': ratio(Fraction(observed_price + observed_right, entry_notional)), 'observed_net_micro': observed,
        'jan_net_micro': jan_net, 'last_price_micro': last_price, 'last_right_micro': last_right,
        'last_transition_micro': last_price + last_right,
        'hist_q50': ratio(h50), 'ml_q50': ratio(b50), 'hist_net_micro': hist_net, 'ml_net_micro': ml_net,
        'actual_minus_hist_micro': observed - hist_net, 'actual_minus_ml_micro': observed - ml_net, 'scope': SCOPE,
    }


def threshold(base, slope, gap):
    result = {
        'base_net_micro': base, 'loss_per_cent_micro': slope, 'extra_at_limit_micro': slope * gap,
        'net_at_limit_micro': base - slope * gap, 'continuous_zero_cents': '',
        'first_nonpositive_cent': '', 'previous_net_micro': '', 'net_at_first_micro': '',
        'first_strict_negative_cent': '', 'status': 'NO_INITIAL_PROFIT',
    }
    if base <= 0:
        return result
    zero = Fraction(base, slope)
    candidate = ceil(zero)
    strict_candidate = floor(zero) + 1
    result.update(continuous_zero_cents=ratio(zero), status='NOT_REACHED')
    if candidate <= gap:
        at_candidate = base - slope * candidate
        result.update(status='TOUCH' if at_candidate == 0 else 'NEGATIVE', first_nonpositive_cent=candidate,
                      previous_net_micro=base - slope * (candidate - 1), net_at_first_micro=at_candidate,
                      first_strict_negative_cent=strict_candidate if strict_candidate <= gap else '')
    return result


def threshold_rows(purchases):
    rows = []
    for row in purchases:
        key = {field: row[field] for field in ('model', 'security_id', 'symbol', 'shares', 'gap_cents', 'scope')}
        slope = (MICRO_PER_CENT + FEE_MICRO_PER_CENT) * row['shares']
        for benchmark, value_field in BENCHMARKS.items():
            rows.append({**key, 'benchmark': benchmark, **threshold(row[value_field], slope, row['gap_cents'])})
    return rows


def book_summary(purchases):
    rows = []
    for model in MODELS:
        trades = [row for row in purchases if row['model'] == model]
        values = {field: sum(row[field] for row in trades) for field in BOOK_FIELDS[2:-1]}
        rows.append({'model': model, 'buys': len(trades), **values, 'scope': SCOPE})
    return rows
