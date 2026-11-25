"""Точная сверка годового коридора и бинарного поиска размера заявки."""

from decimal import Decimal as D, localcontext
from fractions import Fraction as F
from itertools import product
from math import ceil, floor
from pathlib import Path
import sys
from types import SimpleNamespace


HERE = Path(__file__).resolve().parent
for file, folders in (
    ('daily_spy.py', ('early_spy', 'goal_early_spy')),
    ('drawdown_guard.py', ('drawdown', 'goal_drawdown')),
    ('profile_order.py', ('yearly_profile', 'goal_yearly_profile')),
):
    valid = [path for path in (HERE, *(HERE.parent / folder for folder in folders)) if (path / file).is_file()]
    if not valid:
        raise RuntimeError(f'Рядом должен быть {file}')
    sys.path.insert(0, str(valid[0]))

from daily_spy import stock_order
from drawdown_guard import Guard
from profile_order import choose_profile


SETUP = Guard(D('.2'), D('.85'), D('1.15'), D('.001'), 2)
PROFILE = tuple(map(D, ('.49', '.41', '.33', '.25', '.17')))
WIDTH, LIMIT = D('.01'), D(60000)


def make_signal(wealth, price, shares, available, h, misses, month=0):
    return SimpleNamespace(nav=D(str(wealth)), price=D(str(price)), equity=D(str(price)) * shares,
                           settled=D(str(available)), cpi_factor=D(1), watermark_ratio=D(str(h)),
                           prior_misses=misses, month=month)


def oracle(signal, fractions, original=None):
    wealth, equity, price, cash, peak = map(F, (signal.nav, signal.equity, signal.price,
                                              signal.settled, signal.watermark_ratio))
    centre = F(fractions[signal.month // 12])
    fee, width, cap = map(F, (SETUP.fee, WIDTH, SETUP.cap))
    lo, hi = max(0, centre - width), min(1, centre + width)

    def stock_at(weight):
        side = 1 if weight * wealth >= equity else -1
        return weight * (wealth + side * fee * equity) / (1 + side * weight * fee)

    base = stock_at(centre) if original is None else F(original)
    min_position = stock_at(lo)
    max_position = min(stock_at(hi), max(equity, F(LIMIT)), wealth)
    preferred = min(max(base, min_position), max_position)
    top = min(floor(max_position / price),
              max(ceil(min_position / price), floor(preferred / price + F(1, 2))))
    available_units = floor(cash / (F(floor(price * 105), 100) * (1 + fee)))
    remaining = max(SETUP.budget - signal.prior_misses, 0)
    held = int(equity / price)

    def valid(delta):
        options = [(delta, remaining)]
        if delta and remaining:
            options.append((0, remaining - 1))
        for traded, b in options:
            for gross in map(F, (SETUP.low, SETUP.high)):
                worth = (equity + traded * price) * gross
                mark = wealth - equity - traded * price - abs(traded * price) * fee + worth
                watermark = min(1, peak * mark / wealth)
                reserve = worth * (1 - (1 - fee) * F(SETUP.low)**b)
                if mark * (1 - (1 - cap) / watermark) < reserve:
                    return False
        return True

    for desired in range(top, -1, -1):
        change = min(desired - held, available_units)
        if valid(change):
            projected = (equity + change * price) / (wealth - abs(change * price) * fee)
            return change, projected, projected < lo, False
    return -held, F(0), lo > 0, True


def check(signal, original=None, fractions=PROFILE):
    prefer = None if original is None else lambda _: (D(str(original)), {})
    strategy = choose_profile(fractions, WIDTH, LIMIT, SETUP, stock_order, dynamic_preference=prefer)
    target, plan = strategy(signal)
    size, projected, below, impossible = oracle(signal, fractions, original)
    assert plan['planned_share_delta'] == size
    assert abs(F(plan['profile_projected_fraction']) - projected) < F('1e-38')
    assert (plan['profile_lower_not_reached'], plan['profile_guard_no_admissible_order']) == (below, impossible)
    executed = stock_order(target, signal.price, signal.equity / signal.price, signal.nav,
                           signal.settled, SETUP.fee)
    assert (executed[0][1] if executed else 0) == size
    return plan


def main():
    with localcontext() as money:
        money.prec = 42
        # В точном номинале 19 акций старый helper округлял до 18
        rounding = make_signal('114311.23873', '146.875', 0, 90000, 1, 0)
        assert stock_order(D('2790.625'), rounding.price, D(0), rounding.nav, rounding.settled, SETUP.fee)[0][1] == 18
        assert check(rounding, '2790.625', (D('.025'),)*5)['planned_share_delta'] == 19
        cap = make_signal(100000, 100, 0, 100000, 1, 0)
        assert check(cap, 100000)['planned_share_delta'] == 499
        close_floor = make_signal(100000, 100, 0, 100000, '.9', 0)
        assert check(close_floor, 100000)['profile_lower_not_reached']
        low_cash = make_signal(100000, 100, 0, 20, 1, 0)
        assert check(low_cash)['planned_share_delta'] == 0 and check(low_cash)['profile_lower_not_reached']
        blocked_exit = make_signal(100000, 100, 100, 90000, '.8', 1)
        assert check(blocked_exit)['profile_guard_no_admissible_order']
        before = check(make_signal(100000, 100, 200, 80000, 1, 0, 11))
        after = check(make_signal(100000, 100, 200, 80000, 1, 0, 12))
        assert before['profile_center_fraction'] == D('.49') and after['profile_center_fraction'] == D('.41')
        assert before['planned_share_delta'] > after['planned_share_delta']
        for shares, peak, misses, available, month, target in product(
            (0, 103, 360), ('1', '.9', '.8'), (0, 1, 2), (20, 12000), (0, 12), (None, 12000, 60000),
        ):
            check(make_signal(100000, '103.75', shares, available, peak, misses, month), target)
    print('Проверены 324 состояния, верхняя граница после комиссии, отказ, округление и годовой переход')


if __name__ == '__main__':
    main()
