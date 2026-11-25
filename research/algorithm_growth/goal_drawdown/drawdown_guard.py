"""Допуск заявки по двум ветвям исполнения и запасу на выход из SPY."""

from dataclasses import dataclass
from decimal import Decimal as D


@dataclass(frozen=True)
class Guard:
    cap: D
    low: D
    high: D
    fee: D
    budget: int

    @classmethod
    def from_plan(cls, plan):
        setup = cls(D(str(plan['max_drawdown_fraction'])), D(str(plan['lower_stock_gross_return'])),
                    D(str(plan['upper_stock_gross_return'])), D(str(plan['fee_per_side'])), plan['miss_budget'])
        assert 0 < setup.cap < 1 and 0 < setup.low < 1 <= setup.high and 0 <= setup.fee < 1
        # При новом максимуме этот запас после одного отказа не превышает лимит просадки
        assert setup.budget >= 0 and (not setup.budget or setup.reserve(setup.budget - 1) <= setup.cap)
        return setup

    def reserve(self, refusals):
        return 1 - (1 - self.fee) * self.low**refusals


def endpoint_margins(wealth, equity, cost, watermark, reserve_factor, cap, low, high):
    """Четыре аффинных запаса над полом и резервом для старого или нового максимума."""
    floor = wealth * (1 - cap) / watermark
    margins = []
    for gross in (low, high):
        mark = wealth - cost + equity * (gross - 1)
        backup = reserve_factor * equity * gross
        margins.extend((mark - floor - backup, cap * mark - backup))
    return tuple(margins)


def priority(levels, preferred):
    return sorted(range(levels), key=lambda q: (abs(q - preferred), q))


def guard_daily(base, game, setup, stock_order):
    unit = D(game.quantum * game.collateral)

    def choose(signal):
        _, record = base(signal)
        preferred = int(record['target_real_usd'] / unit)
        held = int(record['prior_model_exposure_usd'] / unit)
        remaining = max(0, setup.budget - signal.prior_misses)
        units = signal.equity / signal.price
        group = priority(game.levels, preferred)
        candidates = [(q, q == held) for q in group]
        if held == 0 and units:
            candidates.append((0, False))
        for q, keep in candidates:
            target = signal.equity if keep else q * unit * signal.cpi_factor
            planned = [] if keep else stock_order(
                target, signal.price, units, signal.nav, signal.settled, setup.fee)
            quantity = planned[0][1] if planned else D(0)
            changed = quantity * signal.price
            valid = min(endpoint_margins(
                signal.nav, signal.equity + changed, abs(changed) * setup.fee, signal.watermark_ratio,
                setup.reserve(remaining), setup.cap, setup.low, setup.high,
            )) >= 0
            if quantity and remaining:
                valid = valid and min(endpoint_margins(
                    signal.nav, signal.equity, D(0), signal.watermark_ratio,
                    setup.reserve(remaining - 1), setup.cap, setup.low, setup.high,
                )) >= 0
            if valid:
                return target, {
                    **record, 'target_real_usd': q * unit, 'keep_current_lots': keep,
                    'guard_original_real_usd': preferred * unit,
                    'guard_overrode': q != preferred or (q == 0 and held == 0 and not keep),
                    'guard_no_admissible_order': False, 'signal_watermark_ratio': signal.watermark_ratio,
                }
        return D(0), {
            **record, 'target_real_usd': D(0), 'keep_current_lots': False,
            'guard_original_real_usd': preferred * unit, 'guard_overrode': True,
            'guard_no_admissible_order': True, 'signal_watermark_ratio': signal.watermark_ratio,
        }
    return choose
