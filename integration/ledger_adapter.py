"""One Decimal ledger for historical replay and forward scenario accounting.

Reserve is a locked partition of settled cash already included in B's NAV.
Receivables are capital, but never purchasing power until paid.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, ROUND_FLOOR, localcontext
import math
from typing import Callable, Mapping

from . import corporate_events_i1 as B

D = B.D


def decimal_from_float(value: float) -> Decimal:
    """Explicit A(float)->B boundary; shortest decimal roundtrip, no money rounding."""
    if isinstance(value, bool) or not isinstance(value, float) or not math.isfinite(value):
        raise B.ValidationError('Expected finite float')
    return D(str(value))


def float_from_decimal(value: Decimal) -> float:
    value = D(value)
    result = float(value)
    if not math.isfinite(result):
        raise B.ValidationError('Decimal outside finite float range')
    tolerance = max(D('1e-12'), D(str(8 * math.ulp(result))))
    if abs(value - D(str(result))) > tolerance:
        raise B.ValidationError('Float bridge exceeds numeric tolerance')
    return result


@dataclass(frozen=True)
class Snapshot:
    when: B.Moment | None
    active_cash: Decimal
    reserve: Decimal
    receivables: Decimal
    positions: dict[str, Decimal]
    marks: dict[str, Decimal]
    nav: Decimal


class LedgerAdapter:
    def __init__(self, instruments, *, cash, risky_fraction='1', positions=None,
                 marks=None, quantity_mode='whole', data_mode=B.DataMode.SYNTHETIC,
                 as_of=None):
        if quantity_mode not in {'whole', 'fractional'}:
            raise B.ValidationError('quantity_mode must be whole or fractional')
        fraction = D(risky_fraction)
        if not 0 <= fraction <= 1:
            raise B.ValidationError('risky_fraction outside [0,1]')
        self.fraction = fraction
        self.quantity_mode = quantity_mode
        with localcontext() as ctx:
            ctx.prec = 50
            self._reserve = D(cash) * (1 - fraction)
        self._ledger = B.Ledger(instruments, cash=cash, positions=positions, marks=marks,
                                fractional_nominal=quantity_mode == 'fractional',
                                data_mode=data_mode, as_of=as_of)
        self._trace = []
        self._sequences = {}

    @property
    def state(self):
        return self._ledger.state

    @property
    def active_cash(self):
        with localcontext() as ctx:
            ctx.prec = 50
            return self._ledger.state.cash - self._reserve

    @property
    def reserve(self):
        return self._reserve

    @property
    def journal(self):
        return self._ledger.journal

    @property
    def trace(self):
        return deepcopy(tuple(self._trace))

    def clone(self):
        return deepcopy(self)

    def moment(self, day, phase):
        key = (str(day), int(phase))
        seq = self._sequences.get(key, 0)
        self._sequences[key] = seq + 1
        return B.Moment(day, phase, seq)

    def snapshot(self):
        valuation = self._ledger.valuation()  # Unknown NAV propagates as an error.
        state = self.state
        claims = sum((c.amount for c in state.receivables.values()), D(0))
        return Snapshot(state.last_moment, self.active_cash, self.reserve, claims,
                        dict(state.positions), {k: p.value for k, p in state.marks.items()},
                        valuation.total)

    def float_view(self):
        s = self.snapshot()
        return {'active_cash': float_from_decimal(s.active_cash),
                'reserve': float_from_decimal(s.reserve),
                'receivables': float_from_decimal(s.receivables),
                'units': {k: float_from_decimal(v) for k, v in s.positions.items()},
                'nav': float_from_decimal(s.nav)}

    def _record(self, kind):
        s = self.snapshot()
        self._trace.append({'kind': kind, 'day': str(s.when.day) if s.when else None,
                            'phase': s.when.phase.name if s.when else None,
                            'active_cash': str(s.active_cash), 'reserve': str(s.reserve),
                            'receivables': str(s.receivables), 'nav': str(s.nav),
                            'positions': {k: str(v) for k, v in s.positions.items()}})

    def mark(self, day, prices: Mapping[str, B.Price], *, phase=B.Phase.OPEN):
        if phase not in {B.Phase.OPEN, B.Phase.CLOSE}:
            raise B.PhaseError('Marks require OPEN or CLOSE')
        # A daily mark batch is atomic, including the trace and sequence cursor.
        initial = self.clone()
        try:
            for key, price in prices.items():
                when = self.moment(day, phase)
                self._ledger.apply(B.SetMark(event_id=f'mark:{day}:{phase.name}:{key}:{when.sequence}',
                    when=when, evidence=price.evidence, instrument_id=key, price=price))
            self._record('mark')
        except Exception:
            self.__dict__.update(initial.__dict__)
            raise

    def buy_quantity(self, key, price, *, fee_rate='0'):
        rate = D(fee_rate)
        if rate < 0 or rate >= 1 or price.value <= 0:
            raise B.ValidationError('Invalid cost/price')
        with localcontext() as ctx:
            ctx.prec = 50
            quantity = self.active_cash / (price.value * (1 + rate))
            if self.quantity_mode == 'whole':
                quantity = quantity.to_integral_value(rounding=ROUND_FLOOR)
            # Decimal division can round one final digit upward: spend no reserve.
            while quantity > 0 and quantity * price.value * (1 + rate) > self.active_cash:
                quantity = quantity.next_minus()
            return quantity

    def trade(self, day, key, quantity, price: B.Price, *, fee_rate='0'):
        initial = self.clone()
        try:
            q, rate = D(quantity), D(fee_rate)
            if rate < 0 or rate >= 1:
                raise B.ValidationError('Invalid fee rate')
            with localcontext() as ctx:
                ctx.prec = 50
                fee = abs(q) * price.value * rate
                cash_delta = -q * price.value - fee
                if self.active_cash + cash_delta < 0:
                    raise B.InsufficientCash('Locked reserve cannot finance a trade')
            when = self.moment(day, B.Phase.TRADE)
            self._ledger.apply(B.Trade(event_id=f'trade:{day}:{key}:{when.sequence}',
                when=when, evidence=price.evidence, instrument_id=key, quantity=q, price=price, fee=fee))
            self._record('trade')
        except Exception:
            self.__dict__.update(initial.__dict__)
            raise

    def apply_event(self, event):
        if isinstance(event, (B.Trade, B.SetMark)):
            raise B.ValidationError('Use adapter trade/mark methods')
        initial = self.clone()
        try:
            before = self.state.cash
            self._ledger.apply(event)
            if isinstance(event, B.PayClaim):
                with localcontext() as ctx:
                    ctx.prec = 50
                    self._reserve += (self.state.cash - before) * (1 - self.fraction)
            if self.active_cash < 0:
                raise B.InsufficientCash('Event consumed locked reserve')
            # Entitlements with unknown values may be recorded for reconciliation;
            # the next snapshot/decision still fails on incomplete NAV.
            if self._ledger.valuation(allow_incomplete=True).total is not None:
                self._record(type(event).__name__)
        except Exception:
            self.__dict__.update(initial.__dict__)
            raise

    def run_day(self, day, open_prices, decide: Callable, close_prices, *, events_before=(), payments=()):
        initial = self.clone()
        try:
            for event in events_before:
                self.apply_event(event)
            self.mark(day, open_prices, phase=B.Phase.OPEN)
            # The callback receives copies of the revealed OPEN state, no Close.
            orders = tuple(decide(self.snapshot()))
            for key, quantity, fee_rate in orders:
                self.trade(day, key, quantity, open_prices[key], fee_rate=fee_rate)
            self.mark(day, close_prices, phase=B.Phase.CLOSE)
            for event in payments:
                self.apply_event(event)
            return self.snapshot()
        except Exception:
            self.__dict__.update(initial.__dict__)
            raise


def replay_historical(adapter, days, decide):
    return tuple(adapter.run_day(day['day'], day['open'], decide, day['close'],
                                 events_before=day.get('events_before', ()),
                                 payments=day.get('payments', ())) for day in days)


def simulate_scenario(adapter, days, decide):
    # Same accounting path and same NAV definition, not another float ledger.
    return replay_historical(adapter, days, decide)


def simulate_gross_return_scenario(adapter, gross_returns, trading_dates, initial_prices, decide):
    """A-style float price-return path routed through the shared Decimal ledger.

    Technical convention: next OPEN equals preceding CLOSE. Returns are price
    returns; no dividends/events are manufactured or counted twice here.
    """
    keys = tuple(initial_prices)
    prices = {key: decimal_from_float(float(initial_prices[key])) for key in keys}
    returns, days = list(gross_returns), list(trading_dates)
    if len(returns) != len(days):
        raise B.ValidationError('Return horizon and trading dates differ')
    snapshots = []
    evidence = B.Evidence(B.EvidenceStatus.SYNTHETIC, 'explicit A-style price-return scenario')
    for day, row in zip(days, returns):
        if len(row) != len(keys):
            raise B.ValidationError('Scenario asset dimensions differ')
        multipliers = [decimal_from_float(float(x)) for x in row]
        if any(x <= 0 for x in multipliers):
            raise B.ValidationError('Gross price returns must be positive')
        opened = {key: B.Price(value, B.PriceBasis.NOMINAL, evidence, executable=True,
                    observed_at=B.Moment(day, B.Phase.OPEN)) for key, value in prices.items()}
        with localcontext() as ctx:
            ctx.prec = 50
            prices = {key: prices[key] * value for key, value in zip(keys, multipliers)}
        closed = {key: B.Price(value, B.PriceBasis.NOMINAL, evidence, executable=False,
                    observed_at=B.Moment(day, B.Phase.CLOSE)) for key, value in prices.items()}
        snapshots.append(adapter.run_day(day, opened, decide, closed))
    return tuple(snapshots)
