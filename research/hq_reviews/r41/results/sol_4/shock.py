"""Потеря одной строки в миллионных долях USD"""

from dataclasses import dataclass


USD_SCALE = 1_000_000


def usd(units):
    whole, fraction = divmod(units, USD_SCALE)
    return f'{whole}.{fraction:06d}'


def unit_loss(side, mark_cents, limit_cents):
    if type(mark_cents) is not int or type(limit_cents) is not int or min(mark_cents, limit_cents) <= 0:
        raise ValueError('prices must be positive integer cents')
    if side == 'BUY' and limit_cents >= mark_cents:
        return (limit_cents - mark_cents) * 10003
    if side == 'SELL' and limit_cents <= mark_cents:
        return (mark_cents - limit_cents) * 9997
    raise ValueError('limit is on the wrong side of the mark')


@dataclass(frozen=True)
class Shock:
    max_loss: int
    first_fail_shares: int | None
    last_pass_loss: int
    first_fail_loss: int | None


def first_failure(quantity, unit, cap):
    if type(quantity) is not int or quantity <= 0:
        raise ValueError('quantity must be a positive integer')
    if type(unit) is not int or type(cap) is not int or min(unit, cap) < 0:
        raise ValueError('loss and cap must be nonnegative integer amounts')
    maximum = quantity * unit
    if maximum <= cap:
        return Shock(maximum, None, maximum, None)
    last_pass = cap // unit
    first_fail = last_pass + 1
    return Shock(maximum, first_fail, last_pass * unit, first_fail * unit)
