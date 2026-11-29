"""Carry a bounded cash right separately from fixed merger consideration."""

from dataclasses import dataclass
from decimal import Decimal
from typing import Mapping

from integration import corporate_events_i1 as base


@dataclass(frozen=True)
class ContingentMergerClaim(base.Claim):
    maximum_cash: Decimal


@dataclass(frozen=True, kw_only=True)
class ContingentSettlementEvidence(base.Evidence):
    all_payments_resolved: bool


class ContingentMergerLedger(base.Ledger):
    """Keep nontransferable merger rights unpriced until final cash is documented.

    Caps are quoted per old share, by permanent instrument ID. Evidence on the
    merger action must cover the cap as well as the remaining merger terms.
    Confirmation represents one documented final amount, including zero on
    expiry. Interim installments require a separate reconciliation contract.
    """

    def __init__(self, instruments, *, contingent_cash_caps: Mapping[str, Decimal], **kwargs):
        super().__init__(instruments, **kwargs)
        self._contingent_cash_caps = {}
        for instrument_id, value in contingent_cash_caps.items():
            self._require_instrument(instrument_id)
            cap = base.D(value)
            if cap <= 0:
                raise base.ValidationError('Contingent cash cap must be positive')
            self._contingent_cash_caps[instrument_id] = cap

    def _mandatory_merger(self, state, action):
        predecessor = action.predecessor_id
        quantity = state.positions.get(predecessor, Decimal(0))
        super()._mandatory_merger(state, action)
        cap = self._contingent_cash_caps.get(predecessor)
        if cap is not None and quantity:
            claim_id = action.event_id + ':contingent_cash'
            self._new_claim_id(state, claim_id)
            state.receivables[claim_id] = ContingentMergerClaim(
                claim_id, 'contingent_merger_cash', None, None, predecessor,
                quantity, action.event_id, action.evidence, cap * quantity,
            )

    def _dispatch(self, state, action):
        if isinstance(action, base.ConfirmClaim):
            claim = self._get_claim(state, action.claim_id)
            if isinstance(claim, ContingentMergerClaim):
                evidence = action.evidence
                if not isinstance(evidence, ContingentSettlementEvidence) or evidence.all_payments_resolved is not True:
                    raise base.UnconfirmedData('Confirmation needs evidence that no contingent payments remain open')
                if base.D(action.amount) > claim.maximum_cash:
                    raise base.ValidationError('Confirmed merger proceeds exceed the contractual cash cap')
        if isinstance(action, base.PayClaim):
            claim = self._get_claim(state, action.claim_id)
            if isinstance(claim, ContingentMergerClaim) and claim.amount is None:
                raise base.UnknownClaimAmount('Final contingent merger proceeds are unknown')
        super()._dispatch(state, action)
