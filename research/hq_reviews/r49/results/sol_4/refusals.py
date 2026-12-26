"""Условная стоимость одного отказа и чувствительность к позднему касанию"""

from collections import defaultdict
from typing import NamedTuple


SCOPE = 'SYNTHETIC_ONLY'
HORIZON = 4
MICRO_PER_CENT = 10_000
FEE_MICRO_PER_CENT = 3

REFUSAL_FIELDS = (
    'scope', 'case', 'model', 't', 'evaluation_t', 'security_id', 'side', 'requested_shares', 'required_exit',
    'reason', 'valuation_status', 'mark_d0_cents', 'limit_cents', 'price_shift_to_limit_cents', 'mark_d4_cents',
    'd0_move_micro', 'd0_fee_micro', 'd0_rights_micro', 'd0_refusal_micro', 'd0_outcome', 'd0_mark_refusal_micro',
    'first_touch_t', 'first_touch_cents', 'd0_limit_refusal_on_touch_micro', 'late_move_micro', 'late_fee_micro',
    'late_rights_micro', 'late_refusal_micro', 'late_outcome', 'late_changes_outcome', 'auction_access',
)
SUMMARY_FIELDS = (
    'scope', 'case', 'model', 't', 'evaluation_t', 'side', 'refusals', 'priced_refusals', 'beneficial_refusals',
    'harmful_refusals', 'neutral_refusals', 'required_exits_refused', 'required_exits_harmed',
    'first_touches', 'priced_touches', 'late_changed_outcomes', 'min_refusal_micro', 'max_refusal_micro',
)


class Effect(NamedTuple):
    move_micro: int
    fee_micro: int
    rights_micro: int

    @property
    def total_micro(self):
        return self.move_micro + self.fee_micro + self.rights_micro


def _effect(days, security_id, change, trade_t, trade_cents, evaluation_t):
    mark = days[evaluation_t]['marks'][security_id]
    rate = sum(day['ex'][security_id]['rate'] for day in days[trade_t + 1:evaluation_t + 1]
               if security_id in day['ex'])
    return Effect(change * (trade_cents - mark) * MICRO_PER_CENT,
                  abs(change) * trade_cents * FEE_MICRO_PER_CENT,
                  -change * rate)


def _outcome(total):
    if total < 0:
        return 'HARMFUL'
    return 'BENEFICIAL' if total > 0 else 'NEUTRAL'


def _effect_fields(prefix, effect):
    if effect is None:
        return {f'{prefix}_{name}': None for name in ('move_micro', 'fee_micro', 'rights_micro', 'refusal_micro',
                                                     'outcome')}
    return {f'{prefix}_move_micro': effect.move_micro, f'{prefix}_fee_micro': effect.fee_micro,
            f'{prefix}_rights_micro': effect.rights_micro, f'{prefix}_refusal_micro': effect.total_micro,
            f'{prefix}_outcome': _outcome(effect.total_micro)}


def _in_limit(price, limit, change):
    return price <= limit if change > 0 else price >= limit


def _refusal_row(case, model, security_id, position, reason, days):
    change = position['change']
    limit = position['limit_cents']
    marks = [day['marks'][security_id] for day in days]
    touch_t = next((t for t, price in enumerate(marks[1:], 1) if _in_limit(price, limit, change)), None)
    touch_cents = marks[touch_t] if touch_t is not None else None
    priced = reason == 'LIMIT_PRICE'
    baseline = _effect(days, security_id, change, 0, limit, HORIZON) if priced else None
    baseline_at_d0 = _effect(days, security_id, change, 0, limit, 0) if priced else None
    if priced and touch_t is not None and touch_cents is not None:
        baseline_at_touch = _effect(days, security_id, change, 0, limit, touch_t)
        late = _effect(days, security_id, change, touch_t, touch_cents, HORIZON)
    else:
        baseline_at_touch = late = None
    original_change = limit - marks[0] if not _in_limit(marks[0], limit, change) else 0
    return {
        'scope': SCOPE, 'case': case, 'model': model, 't': 0, 'evaluation_t': HORIZON, 'security_id': security_id,
        'side': 'BUY' if change > 0 else 'SELL', 'requested_shares': change, 'required_exit': int(position['exit']),
        'reason': reason, 'valuation_status': 'SYNTHETIC_ONLY' if priced else 'NOT_APPLICABLE',
        'mark_d0_cents': marks[0], 'limit_cents': limit, 'price_shift_to_limit_cents': original_change,
        'mark_d4_cents': marks[HORIZON], **_effect_fields('d0', baseline),
        'd0_mark_refusal_micro': baseline_at_d0.total_micro if baseline_at_d0 is not None else None,
        'first_touch_t': touch_t, 'first_touch_cents': touch_cents,
        'd0_limit_refusal_on_touch_micro': baseline_at_touch.total_micro if baseline_at_touch is not None else None,
        **_effect_fields('late', late),
        'late_changes_outcome': int(_outcome(late.total_micro) != _outcome(baseline.total_micro))
        if late is not None and baseline is not None else None,
        'auction_access': 'UNKNOWN',
    }


def _summary(case, model, side, rows):
    prices = [row['d0_refusal_micro'] for row in rows if row['d0_refusal_micro'] is not None]
    return {
        'scope': SCOPE, 'case': case, 'model': model, 't': 0, 'evaluation_t': HORIZON, 'side': side,
        'refusals': len(rows), 'priced_refusals': len(prices),
        'beneficial_refusals': sum(price > 0 for price in prices),
        'harmful_refusals': sum(price < 0 for price in prices),
        'neutral_refusals': sum(price == 0 for price in prices),
        'required_exits_refused': sum(row['required_exit'] for row in rows),
        'required_exits_harmed': sum(row['required_exit'] and row['d0_outcome'] == 'HARMFUL' for row in rows),
        'first_touches': sum(row['first_touch_t'] is not None for row in rows),
        'priced_touches': sum(row['late_refusal_micro'] is not None for row in rows),
        'late_changed_outcomes': sum(row['late_changes_outcome'] == 1 for row in rows),
        'min_refusal_micro': min(prices, default=None), 'max_refusal_micro': max(prices, default=None),
    }


def analyze_refusals(seed, packets):
    """Оценить каждую отклоненную заявку по пяти уже проверенным пакетам case"""

    rows = []
    summary = []
    for case, frames in sorted(packets.items()):
        days = [frame['day'] for frame in frames]
        if [day['t'] for day in days] != list(range(HORIZON + 1)) or any(
            day['case'] != case or day['scope'] != SCOPE for day in days
        ):
            raise ValueError(f'Некорректная последовательность тестовых дней: {case}')
        for model, book in sorted(seed['books'].items()):
            deal = frames[0]['deals'][model]
            by_side = defaultdict(list)
            for security_id, position in sorted(book['positions'].items()):
                if position['change'] == 0 or deal['fills'][security_id] != 0:
                    continue
                reason = deal['reasons'][security_id]
                if reason not in ('LIMIT_PRICE', 'INSUFFICIENT_HOLDING'):
                    raise ValueError(f'Неизвестная причина отказа: {case}/{model}/{security_id}')
                row = _refusal_row(case, model, security_id, position, reason, days)
                rows.append(row)
                by_side[row['side']].append(row)
            summary.extend(_summary(case, model, side, by_side[side]) for side in ('BUY', 'SELL'))
    return {'refusals.csv': (REFUSAL_FIELDS, rows), 'refusal_summary.csv': (SUMMARY_FIELDS, summary)}
