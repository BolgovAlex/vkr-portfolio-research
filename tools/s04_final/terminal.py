"""Restricted nominal USD merger accounting on the S04 Decimal ledger."""

from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import date
from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal, localcontext
from enum import Enum
from fractions import Fraction

from integration import corporate_events_i1 as B


class FractionRounding(str, Enum):
    NEAREST_CENT = 'nearest_cent'
    DOWN_CENT = 'down_cent'


@dataclass(frozen=True, kw_only=True)
class TerminalConversion(B.Action):
    old_id: str
    effective_date: date
    successor_id: str | None = None
    successor_ratio: Decimal = Decimal(0)
    cash_per_old_share: Decimal = Decimal(0)
    dividend_per_eligible_share: Decimal = Decimal(0)
    dividend_eligible_quantity: Decimal | None = None
    unresolved_election: bool = False
    allow_locked_cash_only: bool = False
    fraction_cash_per_share: Decimal | None = None
    fraction_rounding: FractionRounding | None = None


@dataclass(frozen=True, kw_only=True)
class TerminalFractionValuation(B.Action):
    """Set the amount of a fractional right without making cash spendable."""

    claim_id: str
    cash_per_share: Decimal | None = None
    rounding: FractionRounding | None = None
    amount: Decimal | None = None


@dataclass(frozen=True, kw_only=True)
class TerminalCashConfirmation(B.Action):
    claim_id: str
    credited_amount: Decimal
    credit_date: date


class TerminalLedger(B.Ledger):
    """Account for conversion and receipts without treating corporate actions as trades."""

    def apply(self, action):
        if type(action) is TerminalConversion:
            stage = 'terminal_conversion'
            proceed = self._convert
        elif type(action) is TerminalFractionValuation:
            stage = 'terminal_fraction_valuation'
            proceed = self._value_fraction
        elif type(action) is TerminalCashConfirmation:
            stage = 'terminal_cash_confirmation'
            proceed = self._confirm_cash
        else:
            return super().apply(action)

        if self.unit_mode is not B.UnitMode.NOMINAL:
            raise B.UnsupportedConvention('Terminal accounting requires nominal units')
        if not isinstance(action.when, B.Moment) or action.when.phase is not B.Phase.BEFORE_OPEN:
            raise B.PhaseError('Terminal posting requires a before-open Moment')
        if not isinstance(action.event_id, str) or not action.event_id.strip():
            raise B.ValidationError('Terminal posting requires an event ID')
        key = (action.event_id, stage)
        before = self._state
        if key in before.applied_stages:
            raise B.DuplicateEvent(f'Already applied: {key}')
        if before.last_moment is not None and action.when <= before.last_moment:
            raise B.TimeOrderError('Actions must have strictly increasing Moments')
        self._check_evidence(action.evidence, action.when)
        with localcontext() as context:
            context.prec = 50
            after = self._state_for_action(action.when.day)
            proceed(after, action)
            after.applied_stages.add(key)
            after.last_moment = action.when
            self._validate_state(after)
            entry = B.JournalEntry(action.event_id, stage, action.when, action.evidence, action,
                                  self._postings(before, after), after.cash - before.cash,
                                  self._value(before), self._value(after))
        self._state = after
        self._journal.append(entry)
        return deepcopy(entry)

    def _convert(self, state, action):
        self._require_instrument(action.old_id)
        if action.effective_date > action.when.day:
            raise B.TimeOrderError('Terminal terms cannot be posted before the effective date')
        if self._canceled(state, action.old_id):
            raise B.DuplicateEvent(f'Already converted: {action.old_id}')
        if action.successor_id is not None:
            self._require_instrument(action.successor_id)
            if action.successor_id == action.old_id:
                raise B.ValidationError('Successor requires a distinct permanent ID')
            if self._canceled(state, action.successor_id):
                raise B.ValidationError('Successor instrument was already canceled')
        ratio = B.D(action.successor_ratio)
        cash_rate = B.D(action.cash_per_old_share)
        dividend_rate = B.D(action.dividend_per_eligible_share)
        if min(ratio, cash_rate, dividend_rate) < 0 or bool(action.successor_id) != bool(ratio):
            raise B.ValidationError('Invalid terminal terms')
        if type(action.unresolved_election) is not bool or (action.unresolved_election and (ratio or cash_rate)):
            raise B.ValidationError('Unknown election cannot supply a specific consideration')
        if not (ratio or cash_rate or dividend_rate or action.unresolved_election):
            raise B.ValidationError('A terminal conversion requires confirmed or unresolved consideration')
        if action.allow_locked_cash_only and (ratio or dividend_rate or not cash_rate):
            raise B.UnsupportedConvention('Locked positions require a fixed cash-only conversion')
        if action.fraction_cash_per_share is not None:
            if not ratio:
                raise B.ValidationError('Fractional cash terms require a share conversion')
            self._fraction_amount(Decimal(0), action.fraction_cash_per_share, action.fraction_rounding)
        elif action.fraction_rounding is not None:
            raise B.ValidationError('Fractional rounding requires a cash rate')
        quantity = state.positions.pop(action.old_id, Decimal(0))
        if state.sellable.pop(action.old_id, Decimal(0)) != quantity and not action.allow_locked_cash_only:
            raise B.UnsupportedConvention('Conversion of an undelivered old position requires reconciliation')
        state.marks.pop(action.old_id, None)
        self._detach_right(state, action.old_id, 'terminal:' + action.event_id, action.when)

        if quantity and action.unresolved_election:
            self._claim(state, action, 'unknown_election', None, action.old_id, quantity)
        elif quantity:
            if cash_rate:
                self._claim(state, action, 'merger_cash', quantity * cash_rate, action.old_id, quantity)
            if ratio:
                total = quantity * ratio
                whole = total.to_integral_value(rounding=ROUND_FLOOR)
                if whole:
                    new_id = action.successor_id
                    state.positions[new_id] = state.positions.get(new_id, Decimal(0)) + whole
                if total != whole:
                    fraction = total - whole
                    amount = None
                    if action.fraction_cash_per_share is not None:
                        amount = self._fraction_amount(fraction, action.fraction_cash_per_share,
                                                       action.fraction_rounding)
                    self._claim(state, action, 'cash_in_lieu', amount, action.successor_id, fraction)

        if dividend_rate and action.dividend_eligible_quantity != 0:
            eligible = action.dividend_eligible_quantity
            amount = None
            if eligible is not None:
                eligible = B.D(eligible)
                if eligible < 0:
                    raise B.ValidationError('Negative dividend record quantity')
                self._whole(eligible)
                amount = dividend_rate * eligible
            self._claim(state, action, 'special_dividend', amount, action.old_id, eligible)

    @staticmethod
    def _claim(state, action, kind, amount, instrument, quantity):
        claim_id = action.event_id + ':' + kind
        B.Ledger._new_claim_id(state, claim_id)
        state.receivables[claim_id] = B.Claim(claim_id, kind, amount, None, instrument, quantity,
                                             action.event_id, action.evidence)

    @staticmethod
    def _fraction_amount(quantity, cash_per_share, rounding):
        rate = B.D(cash_per_share)
        try:
            rule = FractionRounding(rounding)
        except ValueError as exc:
            raise B.ValidationError('Fractional cash rate requires an explicit cent rounding rule') from exc
        if rate < 0:
            raise B.ValidationError('Fractional cash rate must be nonnegative')
        if isinstance(quantity, Fraction):
            cents = quantity * Fraction(rate) * 100
            whole, remainder = divmod(cents.numerator, cents.denominator)
            if rule is FractionRounding.NEAREST_CENT and 2 * remainder >= cents.denominator:
                whole += 1
            return Decimal(whole).scaleb(-2)
        mode = ROUND_FLOOR if rule is FractionRounding.DOWN_CENT else ROUND_HALF_UP
        return (quantity * rate).quantize(Decimal('0.01'), rounding=mode)

    def _value_fraction(self, state, action):
        claim = self._get_claim(state, action.claim_id)
        if claim.kind not in {'cash_in_lieu', B.SPLIT_CASH_IN_LIEU} or claim.amount is not None or claim.pay_date is not None:
            raise B.ValidationError('Valuation requires an unresolved fraction claim')
        if action.amount is None:
            amount = self._fraction_amount(claim.underlying_quantity, action.cash_per_share, action.rounding)
        else:
            if action.cash_per_share is not None or action.rounding is not None:
                raise B.ValidationError('Specify the fraction amount or the rate and rounding')
            amount = B.D(action.amount)
            if amount < 0:
                raise B.ValidationError('Fraction amount must be nonnegative')
        state.receivables[action.claim_id] = replace(claim, amount=amount, evidence=action.evidence)

    def _confirm_cash(self, state, action):
        claim = self._get_claim(state, action.claim_id)
        credit_kinds = {'cash_in_lieu', B.SPLIT_CASH_IN_LIEU, 'merger_cash', 'special_dividend'}
        if claim.kind not in credit_kinds or claim.pay_date is not None:
            raise B.ValidationError('A single documented terminal cash receipt is required')
        if action.credit_date > action.when.day:
            raise B.TimeOrderError('Cash receipt cannot be confirmed before credit date')
        if claim.kind == B.SPLIT_CASH_IN_LIEU:
            origin = next(entry for entry in self._journal
                          if entry.stage == 'split' and entry.event_id == claim.source_event_id)
            if action.credit_date < origin.when.day:
                raise B.TimeOrderError('Split cash credit cannot precede the split posting')
            if action.evidence.available_at is not None and action.credit_date > action.evidence.available_at.day:
                raise B.TimeOrderError('Split cash evidence predates the claimed credit date')
        credited = B.D(action.credited_amount)
        if credited < 0:
            raise B.ValidationError('Receipt must be nonnegative')
        state.receivables[action.claim_id] = replace(claim, amount=credited, pay_date=action.credit_date,
                                                    evidence=action.evidence)

    def _trade(self, state, action):
        if self._canceled(state, action.instrument_id):
            raise B.UnavailableSale('Canceled instrument has no saleable units')
        return super()._trade(state, action)

    @staticmethod
    def _canceled(state, instrument_id):
        return any(key.startswith('terminal:') for key in state.detached_event_ids.get(instrument_id, ()))

    def canceled(self, instrument_id):
        return self._canceled(self._state, instrument_id)
