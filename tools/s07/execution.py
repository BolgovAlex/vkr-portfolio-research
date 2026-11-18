"""Fundable order batches and rebalance gates for the shared scenario ledger."""

from dataclasses import dataclass
from decimal import Decimal, ROUND_FLOOR, localcontext

import numpy as np

from integration.ledger_adapter import B, D, decimal_from_float


@dataclass(frozen=True)
class Batch:
    orders: tuple
    quantities: tuple
    weights: np.ndarray
    cash: Decimal
    fees: Decimal
    turnover_dollars: Decimal
    nav: Decimal


def marks(keys, values, day, phase):
    evidence = B.Evidence(B.EvidenceStatus.SYNTHETIC, 'S07 normalized synthetic market stream')
    return {key: B.Price(D(value), B.PriceBasis.NOMINAL, evidence, executable=phase == B.Phase.OPEN,
                        observed_at=B.Moment(day, phase)) for key, value in zip(keys, values)}


def current_weights(snapshot, keys):
    if snapshot.receivables or snapshot.reserve or snapshot.nav <= 0:
        raise B.ValidationError('S07 requires complete positive NAV with no locked cash or claims')
    return np.array([float(snapshot.positions.get(key, D(0)) * snapshot.marks[key] / snapshot.nav) for key in keys])


def executable_batch(snapshot, keys, targets, fee_rate, max_weight, risky_cap, *, whole=False):
    with localcontext() as context:
        context.prec = 50
        fee = D(str(fee_rate))
        nav = snapshot.nav
        current = tuple(snapshot.positions.get(key, D(0)) for key in keys)
        prices = tuple(snapshot.marks[key] for key in keys)
        valid_weights = np.asarray(targets, dtype=float)
        if (not keys or valid_weights.shape != (len(keys),) or not np.isfinite(valid_weights).all() or
                (valid_weights < 0).any() or nav <= 0 or any(price <= 0 for price in prices) or not 0 <= fee < 1):
            raise B.ValidationError('Invalid allocation, liquidity or marked price')
        if snapshot.reserve or snapshot.receivables:
            raise B.ValidationError('The S07 fixture has no reserve or receivables')
        equity_cap = D(str(max_weight))
        total_cap = D(str(risky_cap))
        quantum = D(1) if whole else D('1e-12')
        target = [((nav * decimal_from_float(float(weight)) / price).quantize(quantum, rounding=ROUND_FLOOR))
                  for price, weight in zip(prices, valid_weights)]
        if not whole:
            target = [old if abs(new - old) <= D('1e-10') else new for old, new in zip(current, target)]

        def amounts(quantities):
            values = [price * units for price, units in zip(prices, quantities)]
            turnover = sum((abs(new - old) * price for new, old, price in zip(quantities, current, prices)), D(0))
            commissions = fee * turnover
            cash = nav - sum(values, D(0)) - commissions
            return values, turnover, commissions, cash

        values, turnover, commissions, cash = amounts(target)
        if whole:
            # Flooring a target can slightly increase realized fees on sales.
            # Reduce positions until the realized budget and caps hold.
            for _ in range(len(keys) * 2 + 1):
                post = nav - commissions
                largest = max(range(len(keys)), key=values.__getitem__)
                if cash >= 0 and values[largest] <= equity_cap * post and sum(values, D(0)) <= total_cap * post:
                    break
                if not target[largest]:
                    raise B.ValidationError('Whole-share target cannot meet constraints')
                target[largest] -= 1
                values, turnover, commissions, cash = amounts(target)
        post = nav - commissions
        tolerance = nav * D('2e-9')
        if (cash < -tolerance or post <= 0 or max(values) > equity_cap * post + tolerance or
                sum(values, D(0)) > total_cap * post + tolerance):
            raise B.ValidationError('Executable size violates cash or portfolio caps')
        if cash < 0:
            # Snap a possible numerical budget residue downward on a purchase.
            buys = [i for i, (old, new) in enumerate(zip(current, target)) if new > old]
            if not buys:
                raise B.ValidationError('No purchase to release a cash residue')
            index = max(buys, key=values.__getitem__)
            target[index] -= min(target[index] - current[index],
                                 (-cash / (prices[index] * (1 + fee))).quantize(quantum, rounding=ROUND_FLOOR) + quantum)
            values, turnover, commissions, cash = amounts(target)
            post = nav - commissions
            if cash < 0:
                raise B.ValidationError('Order batch cannot be financed')
        deltas = ((key, target[i] - current[i], fee) for i, key in enumerate(keys) if target[i] != current[i])
        orders = tuple(sorted(deltas, key=lambda order: (order[1] > 0, order[0])))
        return Batch(orders, tuple(target), np.array([float(value / nav) for value in values]), cash, commissions, turnover, post)


def decide_gate(kind, threshold, before, proposed, *, initial, breach, utility):
    post_fraction = float(proposed.nav / (proposed.nav + proposed.fees))
    before_all = np.r_[before, 1 - before.sum()]
    after_all = np.r_[proposed.weights / post_fraction, float(proposed.cash / proposed.nav)]
    gap = float(np.max(np.abs(before_all - after_all)))
    if not proposed.orders:
        return 'no_delta', gap
    if breach:
        return 'risk_override', gap
    if initial:
        return 'initial_entry', gap
    if kind == 'calendar':
        return 'calendar', gap
    if kind == 'band':
        return ('band_trade' if gap >= threshold else 'band_hold'), gap
    if kind == 'utility':
        return ('utility_trade' if utility > threshold else 'utility_hold'), gap
    raise ValueError(f'Unknown rebalance rule {kind!r}')
