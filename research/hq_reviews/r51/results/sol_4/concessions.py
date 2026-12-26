"""Уступки цены второго пакета на фиксированных количествах"""

from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction

from .inputs import FEE_BASE_BP, MICRO_PER_CENT, MODELS, PAIRS, SCOPE, VARIANTS, Position, Stop


KEY_FIELDS = ('security_id', 'symbol', 'side', 'base_price_cents', 'book_count', 'books', 'one_book_only',
              'common_cap_cents', 'limiting_books', 'price_at_common_cap_cents', 'scope')
TRADE_FIELDS = ('model', 'security_id', 'symbol', 'side', 'active', 'signed_qty', 'price_0203_cents', 'price_0228_cents',
                'limit_cents', 'local_cap_cents', 'common_cap_cents', 'new_right_micro_per_share', 'price_effect_micro',
                'right_effect_micro', 'fee_micro', 'full_minus_old_micro', 'loss_per_cent_micro',
                'zero_concession_cents', 'zero_reachable', 'first_negative_cent_unbounded', 'first_negative_cent',
                'first_negative_price_cents', 'integer_status', 'scope')


def ratio(value):
    return f'{value.numerator}/{value.denominator}'


@dataclass(frozen=True)
class Trade:
    position: Position
    right_micro_per_share: int
    local_cap_cents: int

    @property
    def direction(self):
        return 1 if self.position.change > 0 else -1

    @property
    def key(self):
        return self.position.security_id, 'BUY' if self.direction == 1 else 'SELL'

    @property
    def price_effect_micro(self):
        return self.position.change * (self.position.end_cents - self.position.price_cents) * MICRO_PER_CENT

    @property
    def right_effect_micro(self):
        return self.position.change * self.right_micro_per_share

    def net_effect_micro(self, fee_bp):
        fee = fee_bp * abs(self.position.change) * self.position.price_cents
        return self.price_effect_micro + self.right_effect_micro - fee

    def loss_per_cent_micro(self, fee_bp):
        return abs(self.position.change) * (MICRO_PER_CENT + self.direction * fee_bp)


def collect_trades(positions, rates):
    trades = []
    grouped = defaultdict(list)
    for position in positions.values():
        if position.change == 0:
            continue
        limit = position.limit_cents
        if limit is None:
            raise Stop('missing limit for saved execution', {'model': position.model, 'security_id': position.security_id})
        direction = 1 if position.change > 0 else -1
        trade = Trade(position, rates.get(position.security_id, 0), direction * (limit - position.price_cents))
        trades.append(trade)
        grouped[trade.key].append(trade)
    caps = {key: min(trade.local_cap_cents for trade in group) for key, group in grouped.items()}
    prices = {key: group[0].position.price_cents for key, group in grouped.items()}
    return sorted(trades, key=lambda trade: (trade.key, MODELS.index(trade.position.model))), grouped, caps, prices


def key_row(key, group, cap, price):
    ordered = sorted(group, key=lambda trade: MODELS.index(trade.position.model))
    models = [trade.position.model for trade in ordered]
    binding = [trade.position.model for trade in ordered if trade.local_cap_cents == cap]
    direction = group[0].direction
    return dict(security_id=key[0], side=key[1], symbol=group[0].position.symbol, base_price_cents=price, book_count=len(models),
                books='|'.join(models), one_book_only=int(len(models) == 1), common_cap_cents=cap,
                limiting_books='|'.join(binding), price_at_common_cap_cents=price + direction * cap, scope=SCOPE)


def trade_row(trade, cap):
    p = trade.position
    base = trade.net_effect_micro(FEE_BASE_BP)
    slope = trade.loss_per_cent_micro(FEE_BASE_BP)
    zero = Fraction(base, slope)
    candidate = base // slope + 1 if base > 0 else None
    attainable = candidate is not None and candidate <= cap
    if candidate is None:
        integer_status = 'NO_POSITIVE_BASE'
    else:
        integer_status = 'ATTAINED' if attainable else 'OUTSIDE_COMMON_CAP'
    return dict(
        model=p.model, security_id=p.security_id, symbol=p.symbol, side=trade.key[1], active=int(p.active), signed_qty=p.change,
        price_0203_cents=p.price_cents, price_0228_cents=p.end_cents, limit_cents=p.limit_cents,
        local_cap_cents=trade.local_cap_cents, common_cap_cents=cap, new_right_micro_per_share=trade.right_micro_per_share,
        price_effect_micro=trade.price_effect_micro, right_effect_micro=trade.right_effect_micro, fee_micro=p.fee_micro,
        full_minus_old_micro=base, loss_per_cent_micro=slope, zero_concession_cents=ratio(zero),
        zero_reachable=int(0 <= zero <= cap), first_negative_cent_unbounded=candidate if candidate is not None else '',
        first_negative_cent=candidate if attainable else '',
        first_negative_price_cents=p.price_cents + trade.direction * candidate if candidate is not None and attainable else '',
        integer_status=integer_status, scope=SCOPE,
    )


def effects_at_fee(trades, fee_bp):
    output = {}
    for variant in VARIANTS:
        books = {model: {'kind': 'BOOK', 'left': model, 'right': None, 'base_micro': 0, 'weights': {}}
                 for model in MODELS}
        for trade in trades:
            if variant == 'FULL_MINUS_EXIT' and not trade.position.active:
                continue
            effect = books[trade.position.model]
            effect['base_micro'] += trade.net_effect_micro(fee_bp)
            effect['weights'][trade.key] = trade.loss_per_cent_micro(fee_bp)
        pairs = {}
        for left, right in PAIRS:
            a = books[left]['weights']
            b = books[right]['weights']
            pairs[f'{left}-{right}'] = {
                'kind': 'PAIR', 'left': left, 'right': right, 'base_micro': books[left]['base_micro'] - books[right]['base_micro'],
                'weights': {key: a.get(key, 0) - b.get(key, 0) for key in sorted(a.keys() | b.keys())},
            }
        output[variant] = {**books, **pairs}
    return output


def concession_tables(trades, grouped, caps, prices):
    return {
        'concession_keys.csv': (KEY_FIELDS, [key_row(key, grouped[key], caps[key], prices[key]) for key in sorted(caps)]),
        'concessions.csv': (TRADE_FIELDS, [trade_row(trade, caps[trade.key]) for trade in trades]),
    }
