"""S04 next-open execution on the existing Decimal corporate-event ledger."""
from dataclasses import dataclass
from copy import deepcopy
from datetime import date, datetime, timedelta
from decimal import Decimal as D, localcontext

from integration import corporate_events_i1 as B


@dataclass(frozen=True)
class Session:
    day: date
    opens_at: datetime
    close_ready_at: datetime
    signal_at: datetime


@dataclass(frozen=True)
class Order:
    signal_day: date
    execution_day: date
    submitted_at: datetime
    instrument_id: str
    quantity: D
    reason: str


class NextOpen:
    """Whole or fractional USD research fills, with explicit cash restrictions."""

    def __init__(self, ledger, sessions, *, active_fraction, cost_bps, sale_settlement_sessions):
        self.ledger = ledger
        self.sessions = tuple(sessions)
        if not self.sessions or any(
            any(clock.utcoffset() != timedelta(0) for clock in (s.opens_at, s.close_ready_at, s.signal_at))
            or s.opens_at >= s.close_ready_at or s.close_ready_at > s.signal_at
            or s.day != s.opens_at.date() for s in self.sessions
        ) or any(a.signal_at >= b.opens_at for a, b in zip(self.sessions, self.sessions[1:])):
            raise ValueError('Expected ordered exchange sessions with UTC boundaries')
        self.fraction = B.D(active_fraction)
        self.cost_rate = B.D(cost_bps) / D(10000)
        self.sale_settlement_sessions = sale_settlement_sessions
        if not 0 <= self.fraction <= 1 or not 0 <= self.cost_rate < 1:
            raise ValueError('Invalid active fraction or cost rate')
        if type(sale_settlement_sessions) is not int or sale_settlement_sessions < 0:
            raise ValueError('Settlement must be a nonnegative session count')
        self.reserve = ledger.state.cash * (1 - self.fraction)
        self.unsettled = []
        self.orders = ()
        self.cursor = 0
        self.last_day = None
        self.submitted = False
        self.blackout = False
        self.unresolved = set()
        self.trace = []

    @property
    def available_cash(self):
        return self.ledger.state.cash - self.reserve - sum(amount for _, amount in self.unsettled)

    def _view(self, day, phase):
        state = self.ledger.state
        valuation = self.ledger.valuation(allow_incomplete=True)
        unknown = set(valuation.unknown_components)
        wanted_phase = B.Phase.OPEN if phase == 'OPEN' else B.Phase.CLOSE
        stale = {key for key, quantity in state.positions.items() if quantity and (
            key not in state.marks or state.marks[key].observed_at is None
            or state.marks[key].observed_at.day != day or state.marks[key].observed_at.phase != wanted_phase
        )}
        unknown.update('missing_fresh_mark:' + key for key in stale)
        unknown.update('unresolved_event:' + key for key in self.unresolved & state.positions.keys()
                       if state.positions[key])
        return {
            'day': day, 'phase': phase, 'active_cash': self.available_cash, 'reserve': self.reserve,
            'occupied_sale_proceeds': sum((amount for _, amount in self.unsettled), D(0)),
            'settled_cash': state.cash - sum((amount for _, amount in self.unsettled), D(0)),
            'receivables': {key: claim.amount for key, claim in state.receivables.items()},
            'positions': {key: q for key, q in state.positions.items() if q},
            'sellable': {key: q for key, q in state.sellable.items() if q},
            'nav': None if unknown else valuation.total, 'unknown': sorted(unknown),
        }

    def submit(self, choose, *, eligible):
        """Close decision with no access to upcoming quotes, statuses, or events."""
        if self.last_day is None or self.cursor == len(self.sessions) or self.submitted or self.blackout:
            raise B.UnconfirmedData('Decision outside available or permitted session')
        session = self.sessions[self.cursor - 1]
        snapshot = self._view(session.day, 'CLOSE')
        if snapshot['nav'] is None:
            raise B.UnconfirmedData('Policy needs confirmed account valuation')
        state = self.ledger.state
        allowed = frozenset(eligible) & self.ledger.selection_universe
        selectable = allowed | snapshot['positions'].keys()
        marks = {key: p.value for key, p in state.marks.items() if key in selectable
                 and p.observed_at == B.Moment(session.day, B.Phase.CLOSE)
                 and p.evidence.available_at == p.observed_at and key not in self.unresolved}
        pending = []
        for key, amount, reason in choose(snapshot, marks):
            quantity = B.D(amount)
            if not quantity or key not in marks or (quantity > 0 and key not in allowed):
                raise B.UnconfirmedData('Order needs current signal marks and buy eligibility')
            if any(order.instrument_id == key for order in pending):
                raise B.ValidationError('One order per instrument per signal')
            pending.append(Order(session.day, self.sessions[self.cursor].day, session.signal_at,
                                 key, quantity, reason))
        self.orders = tuple(sorted(pending, key=lambda order: (order.quantity > 0, order.instrument_id)))
        self.submitted = True
        self.trace.append({'kind': 'decision', 'day': session.day, 'at': session.signal_at,
                           'eligible': sorted(allowed), 'close_marks': marks})
        self.trace.extend({'kind': 'order_submitted', **order.__dict__} for order in self.orders)
        return self.orders

    def _validate_quote(self, day, phase, quote, *, execution=False):
        when = B.Moment(day, phase)
        return (quote.basis is B.PriceBasis.NOMINAL and quote.value > 0 and quote.observed_at == when
                and quote.evidence.available_at == when and quote.evidence.status is not B.EvidenceStatus.UNCONFIRMED
                and (not execution or quote.executable))

    def _mark(self, day, phase, quotes):
        for n, (key, quote) in enumerate(sorted(quotes.items())):
            if not self._validate_quote(day, phase, quote):
                self.trace.append({'kind': 'quote_rejected', 'day': day, 'phase': phase.name,
                                   'instrument_id': key, 'reason': 'unconfirmed_or_wrong_basis_or_time'})
                continue
            self.ledger.apply(B.SetMark(event_id=f's04-mark:{day}:{phase.name}:{key}',
                when=B.Moment(day, phase, n), evidence=quote.evidence, instrument_id=key, price=quote))

    def run(self, *, day, opens, closes, status, before=(), payments=(), unresolved=(), blackout=False):
        """Advance exactly one session. Historical and scenario callers use this method."""
        with localcontext() as context:
            context.prec = 50
            working = deepcopy(self)
            result = working._advance(day, opens, closes, status, tuple(before), payments, unresolved, blackout)
        self.__dict__.update(working.__dict__)
        return deepcopy(result)

    def _advance(self, day, opens, closes, status, before, payments, unresolved, blackout):
        if self.cursor == len(self.sessions) or day != self.sessions[self.cursor].day:
            raise B.TimeOrderError('Replay must advance on the exact calendar')
        session = self.sessions[self.cursor]
        self.unresolved.update(unresolved)
        split_keys = {action.instrument_id for action in before if isinstance(action, B.Split)}
        for stage, amount in self.unsettled:
            if stage == self.cursor:
                self.trace.append({'kind': 'sales_settled', 'day': day, 'net_proceeds': amount})
        self.unsettled = [(stage, amt) for stage, amt in self.unsettled if stage > self.cursor]
        for action in before:
            if action.when.day != day or action.when.phase is not B.Phase.BEFORE_OPEN:
                raise B.PhaseError('Before-open action has the wrong date or phase')
            self.ledger.apply(action)
            self.trace.append({'kind': type(action).__name__, 'day': day, 'id': action.event_id})
        self._mark(day, B.Phase.OPEN, opens)
        before_trade = self._view(day, 'OPEN')
        for sequence, order in enumerate(self.orders):
            if order.execution_day != day or order.submitted_at >= session.opens_at:
                raise B.TimeOrderError('Order must precede its scheduled opening')
            key = order.instrument_id
            quote = opens.get(key)
            reason = self._rejection(day, order, quote, status, blackout, before_trade, split_keys)
            receipt = {'day': day, 'instrument_id': key, 'scheduled_open_at': session.opens_at,
                       'open_status': status.get(key, 'unknown'), 'quote_source': quote.evidence.source if quote else None}
            if reason:
                self.trace.append({'kind': 'order_refused', **receipt,
                                   'reason': reason, 'requested_quantity': order.quantity})
                continue
            price = quote.value
            fee = abs(order.quantity) * price * self.cost_rate
            try:
                self.ledger.apply(B.Trade(event_id=f's04-fill:{day}:{key}', when=B.Moment(day, B.Phase.TRADE, sequence),
                    evidence=quote.evidence, instrument_id=key, quantity=order.quantity, price=quote, fee=fee))
            except B.NonIntegralNominalQuantity:
                self.trace.append({'kind': 'order_refused', **receipt, 'reason': 'quantity_requires_whole_lot',
                                   'requested_quantity': order.quantity})
                continue
            if order.quantity < 0 and self.sale_settlement_sessions:
                self.unsettled.append((self.cursor + self.sale_settlement_sessions, -order.quantity * price - fee))
            self.trace.append({'kind': 'fill', **receipt, 'quantity': order.quantity, 'nominal_price': price, 'fee': fee})
        self._mark(day, B.Phase.CLOSE, closes)
        for action in payments:
            if not isinstance(action, B.PayClaim) or action.when.day != day or action.when.phase is not B.Phase.PAYMENT:
                raise B.PhaseError('Payment has the wrong date or phase')
            previous = self.ledger.state.cash
            self.ledger.apply(action)
            amount = self.ledger.state.cash - previous
            self.reserve += (1 - self.fraction) * amount
            self.trace.append({'kind': 'PayClaim', 'day': day, 'id': action.event_id, 'received': amount})
        self.last_day = day
        self.cursor += 1
        self.orders = ()
        self.submitted = False
        self.blackout = blackout
        result = self._view(day, 'CLOSE')
        if blackout:
            self.trace.append({'kind': 'policy_blackout', 'day': day})
        self.trace.append({'kind': 'closing_audit', **result})
        return result

    def _rejection(self, day, order, quote, status, blackout, snapshot, split_keys):
        key = order.instrument_id
        if blackout:
            return 'policy_blackout'
        if key in self.unresolved:
            return 'unresolved_event'
        if key in split_keys:
            return 'split_order_cancelled'
        if status.get(key) not in {None, 'quoted_regular_way'}:
            return status[key]
        if status.get(key) is None or quote is None or not self._validate_quote(day, B.Phase.OPEN, quote, execution=True):
            return 'unconfirmed_open'
        if order.quantity < 0 and -order.quantity > self.ledger.state.sellable.get(key, D(0)):
            return 'not_delivered_or_no_saleable_units'
        if snapshot['nav'] is None:
            return 'incomplete_open_valuation'
        if order.quantity > 0 and order.quantity * quote.value * (1 + self.cost_rate) > self.available_cash:
            return 'insufficient_available_cash'
        return None
