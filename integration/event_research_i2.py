"""Explicit continuous-share, delayed-delivery research convention for I2.

This is retrospective event reconciliation, not reconstruction of a broker
account. A policy blackout prevents late exact event terms entering decisions.
"""
from dataclasses import replace
from datetime import date
from fractions import Fraction
from decimal import Decimal as D
from pathlib import Path
import csv
import hashlib
from . import corporate_events_i1 as B

CASE_PRICE_HASH='9713f40d9886a1fd03bf29be68bb6c214c12d0e20245c1d06338b4f9594ea0a7'


class CasePriceAdapter:
    """Only the pinned reconstructed AAPL/PFE case window, never generic quotes."""
    def __init__(self, path=None):
        path=Path(path) if path is not None else Path(__file__).resolve().parents[1]/'data/iterations/i2_resolution_20261117/nominal_2020_cases.csv'
        if hashlib.sha256(path.read_bytes()).hexdigest()!=CASE_PRICE_HASH:
            raise B.UnconfirmedData('Case-price bytes differ from validated source transform')
        with path.open(encoding='utf8',newline='') as stream:
            self._rows={(x['ticker'],x['date']):x for x in csv.DictReader(stream)}

    def price(self, symbol, day, field='open'):
        if field not in {'open','high','low','close'}:
            raise B.PriceBasisError('Adjusted close and nonprice fields are not supported')
        if (symbol,day) not in self._rows:
            raise B.UnconfirmedData('No admitted case-price observation')
        phase=B.Phase.OPEN if field=='open' else B.Phase.CLOSE
        when=B.Moment(day,phase)
        return B.Price(D(self._rows[(symbol,day)][field]),B.PriceBasis.NOMINAL,
            B.Evidence(B.EvidenceStatus.VERIFIED,'case-reconstructedYahoo;40independentOHLCanchors;retrospectivevalidation',available_at=when),
            observed_at=when,executable=field=='open')


class FractionalResearchLedger(B.Ledger):
    def __init__(self, *args, **kwargs):
        if kwargs.get('data_mode', B.DataMode.SYNTHETIC) != B.DataMode.SYNTHETIC:
            raise B.UnsupportedConvention('Use the explicit retrospective research convention')
        kwargs['fractional_nominal'] = True
        super().__init__(*args, **kwargs)

    def _spin_off(self, state, action):
        # All original validation, rights detachment and whole-share processing.
        # Only the explicitly named unknown fractional CASH claim is replaced
        # by a fractional SECURITY entitlement in this research convention.
        if action.delivered:
            raise B.UnsupportedConvention('This research model requires locked delivery at ex-separation')
        claim_id = action.fraction_claim_id or action.event_id + ':cash_in_lieu'
        already_present = claim_id in state.receivables
        super()._spin_off(state, action)
        claim = None if already_present else state.receivables.get(claim_id)
        if claim is not None:
            if claim.kind != 'cash_in_lieu' or claim.amount is not None:
                raise B.UnsupportedConvention('Unexpected fractional entitlement')
            amount = claim.underlying_quantity
            if isinstance(amount, Fraction):
                finite = D(amount.numerator) / D(amount.denominator)
                if Fraction(finite) != amount:
                    raise B.UnsupportedConvention('Research units require an exactly representable decimal fraction')
                amount = finite
            state.positions[action.child_id] = state.positions.get(action.child_id, D(0)) + amount
            minimum = state.deferred_claim_payment.pop(claim_id, None)
            if minimum is not None:
                self._defer_share_delivery(state, action.child_id, date.fromisoformat(minimum), amount)
            if action.delivered:
                state.sellable[action.child_id] = state.sellable.get(action.child_id, D(0)) + amount
            del state.receivables[claim_id]


class DistributionSession:
    """Policy cannot observe exact reconciled quantities during the blackout."""
    def __init__(self, ledger, *, blackout_from='2020-11-17', usable_from='2020-11-20', delivery_day='2020-11-20'):
        if not isinstance(ledger, FractionalResearchLedger):
            raise B.UnsupportedConvention('Requires continuous-share research ledger')
        self._ledger = ledger
        self.blackout_from = date.fromisoformat(blackout_from)
        self.usable_from = date.fromisoformat(usable_from)
        self.delivery_day = date.fromisoformat(delivery_day)
        if self.blackout_from>date(2020,11,17) or self.usable_from<date(2020,11,20):
            raise B.UnconfirmedData('This case requires blackout fromNov17 and exact terms no earlier thanNov20')
        if self.delivery_day < self.usable_from:
            raise B.UnconfirmedData('Delivery convention cannot precede exact-term availability')

    def policy_snapshot(self, day):
        day = date.fromisoformat(day) if isinstance(day, str) else day
        if self.blackout_from <= day < self.usable_from:
            raise B.UnconfirmedData('Trading and policy observations suspended until exact terms are public')
        if self._ledger.state.last_moment and day != self._ledger.state.last_moment.day:
            raise B.TimeOrderError('Policy snapshot must match current ledger day')
        for key, quantity in self._ledger.state.positions.items():
            price = self._ledger.state.marks.get(key)
            if quantity and (price is None or price.observed_at is None or price.observed_at.day != day):
                raise B.IncompleteValuation(self._ledger.valuation(allow_incomplete=True))
            if quantity and (price.observed_at>self._ledger.state.last_moment or price.evidence.available_at is None or price.evidence.available_at>self._ledger.state.last_moment):
                raise B.UnconfirmedData('Current policy mark must be dated and already available')
        return self._ledger.state, self._ledger.valuation()

    def policy_trade(self, action):
        self.policy_snapshot(action.when.day)
        p=action.price
        if action.when.phase is not B.Phase.TRADE or p.observed_at is None or p.observed_at.day!=action.when.day or p.observed_at>action.when:
            raise B.UnconfirmedData('Execution requires a same-day already observed price')
        if p.evidence.available_at is None or p.evidence.available_at>action.when:
            raise B.UnconfirmedData('Execution price information must already be available')
        if action.evidence.available_at is None or action.evidence.available_at>action.when:
            raise B.UnconfirmedData('Order evidence must already be available')
        return self._ledger.apply(action)

    def release(self, child_id, day, evidence):
        day = date.fromisoformat(day) if isinstance(day, str) else day
        if day != self.delivery_day:
            raise B.UnavailableSale('Research delivery date not reached')
        state = self._ledger.state
        amount = state.positions.get(child_id, D(0))-state.sellable.get(child_id, D(0))
        return self._ledger.apply(B.ReleaseShares(event_id='research_delivery:'+child_id,
            when=B.Moment(day, B.Phase.BEFORE_OPEN), evidence=evidence,
            instrument_id=child_id, quantity=amount))

    def retrospective_state(self):
        """Audit-only, not the policy input API during blackout."""
        return self._ledger.state, self._ledger.valuation()
