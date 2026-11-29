"""Minimal event accounting, not a complete historical backtester.

USD, long-only, whole nominal shares for trades, and explicit T+0 trade
settlement. Claims are separate from settled cash. MandatoryMerger books
whole successor shares, cash and fractional rights separately. SpinOff handles
ex-separation; intraday when-issued trading and due-bill settlement are outside
this module. Provider adjusted prices never silently become execution prices.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_FLOOR, localcontext
from enum import Enum, IntEnum
from fractions import Fraction
from typing import Iterable, Mapping


class LedgerError(Exception):
    """Rejected accounting operation; the ledger is unchanged."""


class ValidationError(LedgerError, ValueError):
    pass


class UnconfirmedData(LedgerError):
    pass


class PriceBasisError(LedgerError):
    pass


class DuplicateEvent(LedgerError):
    pass


class TimeOrderError(LedgerError):
    pass


class PhaseError(LedgerError):
    pass


class InsufficientCash(LedgerError):
    pass


class UnavailableSale(LedgerError):
    pass


class OutsideUniverse(LedgerError):
    pass


class UnknownClaimAmount(LedgerError):
    pass


class PaymentNotDue(LedgerError):
    pass


class NonIntegralNominalQuantity(LedgerError):
    pass


class IncompleteValuation(LedgerError):
    """Incomplete capital blocks strategy output and trading, not reconciliation."""

    def __init__(self, valuation: Valuation) -> None:
        self.valuation = deepcopy(valuation)
        self.unknown_components = valuation.unknown_components
        super().__init__("Incomplete NAV: " + ", ".join(self.unknown_components))


class UnsupportedConvention(LedgerError):
    pass


def D(value: Decimal | str | int) -> Decimal:
    """Parse exact decimal input; binary floats and non-finite values reject."""
    if isinstance(value, bool) or isinstance(value, float):
        raise ValidationError("Use Decimal, string or integer, not float/bool")
    if not isinstance(value, (Decimal, str, int)):
        raise ValidationError("Unsupported decimal input")
    try:
        result = Decimal(value)
    except (InvalidOperation, ValueError) as exc:
        raise ValidationError("Invalid decimal input") from exc
    if not result.is_finite():
        raise ValidationError("Decimal must be finite")
    return result


def _date(value: date | str) -> date:
    if isinstance(value, datetime):
        raise ValidationError("Use a date plus an explicit phase, not datetime")
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError as exc:
            raise ValidationError("Invalid ISO date") from exc
    raise ValidationError("Expected date or ISO date string")


class Phase(IntEnum):
    BEFORE_OPEN = 10
    OPEN = 20
    MARK = 20  # Legacy alias preserved for Package B regressions.
    TRADE = 30
    CLOSE = 35
    PAYMENT = 40


class UnitMode(str, Enum):
    NOMINAL = "nominal"
    NORMALIZED = "normalized"


class DataMode(str, Enum):
    SYNTHETIC = "synthetic"
    HISTORICAL = "historical"


class EvidenceStatus(str, Enum):
    SYNTHETIC = "synthetic"
    VERIFIED = "verified"
    UNCONFIRMED = "unconfirmed"


SPLIT_CASH_IN_LIEU = "split_cash_in_lieu"


class PriceBasis(str, Enum):
    NOMINAL = "nominal"
    NORMALIZED = "normalized"
    ADJUSTED = "adjusted"
    UNKNOWN = "unknown"


@dataclass(frozen=True, order=True)
class Moment:
    day: date
    phase: Phase
    sequence: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(self, "day", _date(self.day))
        try:
            object.__setattr__(self, "phase", Phase(self.phase))
        except ValueError as exc:
            raise ValidationError("Unknown phase") from exc
        if isinstance(self.sequence, bool) or not isinstance(self.sequence, int) or self.sequence < 0:
            raise ValidationError("Sequence must be a nonnegative integer")


@dataclass(frozen=True)
class Evidence:
    status: EvidenceStatus
    source: str
    available_at: Moment | None = None

    def __post_init__(self) -> None:
        try:
            object.__setattr__(self, "status", EvidenceStatus(self.status))
        except ValueError as exc:
            raise ValidationError("Unknown evidence status") from exc
        if not isinstance(self.source, str) or not self.source.strip():
            raise ValidationError("Evidence needs a source or synthetic fixture label")
        if self.available_at is not None and not isinstance(self.available_at, Moment):
            raise ValidationError("available_at must be a Moment")


@dataclass(frozen=True)
class Instrument:
    instrument_id: str
    symbol: str
    currency: str = "USD"

    def __post_init__(self) -> None:
        if not self.instrument_id or not isinstance(self.instrument_id, str):
            raise ValidationError("Permanent instrument_id is required")
        if not self.symbol or not isinstance(self.symbol, str):
            raise ValidationError("Display symbol is required")
        if self.currency != "USD":
            raise ValidationError("This minimum supports USD instruments only")


@dataclass(frozen=True)
class Price:
    value: Decimal
    basis: PriceBasis
    evidence: Evidence
    includes_rights: bool = False
    executable: bool = False
    observed_at: Moment | None = None
    included_event_ids: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        object.__setattr__(self, "value", D(self.value))
        try:
            object.__setattr__(self, "basis", PriceBasis(self.basis))
        except ValueError as exc:
            raise ValidationError("Unknown price basis") from exc
        if self.value < 0:
            raise ValidationError("Price cannot be negative")
        if not isinstance(self.evidence, Evidence):
            raise ValidationError("Price needs explicit evidence")
        if not isinstance(self.includes_rights, bool) or not isinstance(self.executable, bool):
            raise ValidationError("Price flags must be booleans")
        if self.observed_at is not None and not isinstance(self.observed_at, Moment):
            raise ValidationError("observed_at must be a Moment")
        if isinstance(self.included_event_ids, str):
            raise ValidationError("included_event_ids must be a collection of canonical IDs")
        ids = frozenset(self.included_event_ids)
        if any(not isinstance(key, str) or not key.strip() for key in ids):
            raise ValidationError("included_event_ids contains an invalid canonical ID")
        if ids and not self.includes_rights:
            raise ValidationError("Explicit included rights require includes_rights=True")
        object.__setattr__(self, "included_event_ids", ids)


@dataclass(frozen=True)
class Claim:
    claim_id: str
    kind: str
    amount: Decimal | None
    pay_date: date | None
    underlying_id: str | None
    underlying_quantity: Decimal | Fraction | None
    source_event_id: str
    evidence: Evidence


@dataclass
class PortfolioState:
    cash: Decimal
    positions: dict[str, Decimal] = field(default_factory=dict)
    sellable: dict[str, Decimal] = field(default_factory=dict)
    unit_scales: dict[str, Decimal] = field(default_factory=dict)
    marks: dict[str, Price] = field(default_factory=dict)
    receivables: dict[str, Claim] = field(default_factory=dict)
    applied_stages: set[tuple[str, str]] = field(default_factory=set)
    last_moment: Moment | None = None
    detached_parent_ids: set[str] = field(default_factory=set)
    used_claim_ids: set[str] = field(default_factory=set)
    price_valid_from: dict[str, Moment] = field(default_factory=dict)
    detached_event_ids: dict[str, set[str]] = field(default_factory=dict)
    retired_instruments: set[str] = field(default_factory=set)
    deferred_share_delivery: dict[str, dict[str, Decimal]] = field(default_factory=dict)
    deferred_claim_payment: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Valuation:
    total: Decimal | None
    known_subtotal: Decimal
    unknown_components: tuple[str, ...]


@dataclass(frozen=True)
class Posting:
    account: str
    key: str
    before: object
    after: object
    delta: Decimal | None


@dataclass(frozen=True)
class JournalEntry:
    event_id: str
    stage: str
    when: Moment
    evidence: Evidence
    action: Action
    postings: tuple[Posting, ...]
    cash_delta: Decimal
    nav_before: Valuation
    nav_after: Valuation


@dataclass(frozen=True, kw_only=True)
class Action:
    event_id: str
    when: Moment
    evidence: Evidence


@dataclass(frozen=True, kw_only=True)
class Split(Action):
    instrument_id: str
    ratio: Decimal
    trading_effective_date: date | None = None
    fraction_claim_id: str | None = None


@dataclass(frozen=True, kw_only=True)
class DividendEntitlement(Action):
    instrument_id: str
    amount_per_nominal_share: Decimal
    pay_date: date
    claim_id: str
    eligible_nominal_qty: Decimal | None = None
    ex_date: date | None = None


@dataclass(frozen=True, kw_only=True)
class PayClaim(Action):
    claim_id: str


@dataclass(frozen=True, kw_only=True)
class ConfirmClaim(Action):
    claim_id: str
    amount: Decimal
    pay_date: date | None


@dataclass(frozen=True, kw_only=True)
class SpinOff(Action):
    parent_id: str
    child_id: str
    ratio: Decimal | Fraction
    ex_date: date
    parent_ex_price: Price | None = None
    child_price: Price | None = None
    fraction_claim_id: str | None = None
    delivered: bool = False
    eligible_nominal_qty: Decimal | None = None
    legal_distribution_date: date | None = None
    ratio_precision: str = "exact"


@dataclass(frozen=True, kw_only=True)
class MandatoryMerger(Action):
    predecessor_id: str
    effective_date: date
    successor_id: str | None = None
    successor_ratio: Decimal = Decimal("0")
    cash_per_old_share: Decimal = Decimal("0")


@dataclass(frozen=True, kw_only=True)
class ReleaseShares(Action):
    instrument_id: str
    quantity: Decimal


@dataclass(frozen=True, kw_only=True)
class Trade(Action):
    instrument_id: str
    quantity: Decimal
    price: Price
    fee: Decimal = Decimal("0")
    trading_regime: str = "regular_way"


@dataclass(frozen=True, kw_only=True)
class SetMark(Action):
    instrument_id: str
    price: Price


_RULES = {
    Split: ("split", Phase.BEFORE_OPEN),
    DividendEntitlement: ("dividend_entitlement", Phase.BEFORE_OPEN),
    PayClaim: ("payment", Phase.PAYMENT),
    ConfirmClaim: ("claim_confirmation", Phase.BEFORE_OPEN),
    SpinOff: ("ex_separation", Phase.BEFORE_OPEN),
    MandatoryMerger: ("mandatory_merger", Phase.BEFORE_OPEN),
    ReleaseShares: ("delivery_release", Phase.BEFORE_OPEN),
    Trade: ("trade", Phase.TRADE),
    SetMark: ("mark", Phase.MARK),
}


class Ledger:
    def __init__(
        self,
        instruments: Iterable[Instrument],
        *,
        cash: Decimal | str | int,
        positions: Mapping[str, Decimal | str | int] | None = None,
        sellable: Mapping[str, Decimal | str | int] | None = None,
        marks: Mapping[str, Price] | None = None,
        unit_scales: Mapping[str, Decimal | str | int] | None = None,
        selection_universe: Iterable[str] | None = None,
        unit_mode: UnitMode = UnitMode.NOMINAL,
        data_mode: DataMode = DataMode.SYNTHETIC,
        as_of: Moment | None = None,
        fractional_nominal: bool = False,
    ) -> None:
        if not isinstance(fractional_nominal, bool):
            raise ValidationError("fractional_nominal must be bool")
        self._fractional_nominal = fractional_nominal
        self._unit_mode = UnitMode(unit_mode)
        self._data_mode = DataMode(data_mode)
        self._instruments: dict[str, Instrument] = {}
        for instrument in instruments:
            if not isinstance(instrument, Instrument):
                raise ValidationError("Registry entries must be Instrument objects")
            if instrument.instrument_id in self._instruments:
                raise ValidationError("Duplicate permanent instrument_id")
            self._instruments[instrument.instrument_id] = instrument
        if as_of is not None and not isinstance(as_of, Moment):
            raise ValidationError("as_of must be a Moment")
        if self.data_mode is DataMode.HISTORICAL and as_of is None:
            raise UnconfirmedData("Historical initial state requires as_of")
        self._selection_universe = frozenset(
            self._instruments if selection_universe is None else selection_universe
        )
        if not self.selection_universe.issubset(self._instruments):
            raise ValidationError("Universe contains an unregistered permanent ID")
        quantities = {key: D(value) for key, value in (positions or {}).items()}
        scales = {key: D(1) for key in self._instruments}
        for key, value in (unit_scales or {}).items():
            self._require_instrument(key)
            scales[key] = D(value)
        available = (
            quantities.copy()
            if sellable is None
            else {key: D(value) for key, value in sellable.items()}
        )
        state = PortfolioState(
            cash=D(cash), positions=quantities, sellable=available,
            unit_scales=scales, marks=dict(marks or {}), last_moment=as_of,
        )
        for key, price in state.marks.items():
            self._require_instrument(key)
            self._check_price(price, as_of, state, key, execution=False)
        self._validate_state(state)
        self._state = state
        self._journal: list[JournalEntry] = []

    @property
    def state(self) -> PortfolioState:
        return deepcopy(self._state)

    @property
    def unit_mode(self) -> UnitMode:
        return self._unit_mode

    @property
    def data_mode(self) -> DataMode:
        return self._data_mode

    @property
    def selection_universe(self) -> frozenset[str]:
        return self._selection_universe

    @property
    def journal(self) -> tuple[JournalEntry, ...]:
        return deepcopy(tuple(self._journal))

    @property
    def instruments(self) -> dict[str, Instrument]:
        return self._instruments.copy()

    def valuation(self, *, allow_incomplete: bool = False) -> Valuation:
        """Strict capital by default; partial diagnostics require explicit opt-in."""
        value = self._value(self._state)
        if value.total is None and not allow_incomplete:
            raise IncompleteValuation(value)
        return value

    def _state_for_action(self, day: date) -> PortfolioState:
        after = deepcopy(self._state)
        trading_date = day.isoformat()
        for instrument_id, deliveries in tuple(after.deferred_share_delivery.items()):
            remaining = {due: quantity for due, quantity in deliveries.items() if due > trading_date}
            if remaining:
                after.deferred_share_delivery[instrument_id] = remaining
            else:
                del after.deferred_share_delivery[instrument_id]
        return after

    def apply(self, action: Action) -> JournalEntry:
        if type(action) not in _RULES:
            raise ValidationError("Unsupported action type")
        stage, phase = _RULES[type(action)]
        if not isinstance(action.event_id, str) or not action.event_id.strip():
            raise ValidationError("Canonical event_id is required")
        if not isinstance(action.when, Moment):
            raise ValidationError("Action requires a Moment")
        key = (action.event_id, stage)
        if key in self._state.applied_stages:
            raise DuplicateEvent(f"Already applied: {key}")
        close_phase_allowed = type(action) in (SetMark, MandatoryMerger) and action.when.phase is Phase.CLOSE
        if action.when.phase is not phase and not close_phase_allowed:
            raise PhaseError(f"{type(action).__name__} requires {phase.name}")
        if self._state.last_moment is not None and action.when <= self._state.last_moment:
            raise TimeOrderError("Actions must have strictly increasing Moments")
        self._check_evidence(action.evidence, action.when)
        before = self._state
        after = self._state_for_action(action.when.day)
        with localcontext() as context:
            context.prec = 50
            self._dispatch(after, action)
            after.applied_stages.add(key)
            after.last_moment = action.when
            self._validate_state(after)
            entry = JournalEntry(
                event_id=action.event_id, stage=stage, when=action.when,
                evidence=action.evidence, action=deepcopy(action),
                postings=self._postings(before, after),
                cash_delta=after.cash - before.cash,
                nav_before=self._value(before), nav_after=self._value(after),
            )
        self._state = after
        self._journal.append(entry)
        return deepcopy(entry)

    def run(self, actions: Iterable[Action], *, allow_incomplete_end: bool = False) -> tuple[JournalEntry, ...]:
        """Atomic batch; incomplete end capital rejects unless diagnostics opt in."""
        items = list(actions)
        if any(type(action) not in _RULES or not isinstance(action.when, Moment) for action in items):
            raise ValidationError("Batch contains an unsupported action or Moment")
        if len({action.when for action in items}) != len(items):
            raise TimeOrderError("Ambiguous batch: duplicate Moments; supply sequence")
        if len({action.when.day for action in items}) > 1:
            raise TimeOrderError("run accepts one model day; validate capital at every daily boundary")
        items.sort(key=lambda action: action.when)
        initial_state = deepcopy(self._state)
        initial_journal = deepcopy(self._journal)
        entries: list[JournalEntry] = []
        try:
            for action in items:
                entries.append(self.apply(action))
            self.valuation(allow_incomplete=allow_incomplete_end)
        except Exception:
            self._state = initial_state
            self._journal = initial_journal
            raise
        return tuple(entries)

    def _require_instrument(self, instrument_id: str) -> None:
        if instrument_id not in self._instruments:
            raise ValidationError(f"Unregistered permanent instrument ID: {instrument_id}")

    def _require_live_instrument(self, state: PortfolioState, instrument_id: str) -> None:
        self._require_instrument(instrument_id)
        if instrument_id in state.retired_instruments:
            raise ValidationError("Instrument has been retired by a mandatory merger")

    def _check_evidence(self, evidence: Evidence, when: Moment | None) -> None:
        if not isinstance(evidence, Evidence):
            raise UnconfirmedData("Explicit evidence is required")
        if evidence.status is EvidenceStatus.UNCONFIRMED:
            raise UnconfirmedData("Unconfirmed inputs cannot post positions or money")
        if self.data_mode is DataMode.HISTORICAL:
            if evidence.status is not EvidenceStatus.VERIFIED:
                raise UnconfirmedData("Synthetic inputs are forbidden in historical mode")
            if evidence.available_at is None:
                raise UnconfirmedData("Historical evidence needs available_at")
        if evidence.available_at is not None:
            if when is None:
                raise UnconfirmedData("Dated initial evidence requires as_of")
            if evidence.available_at > when:
                raise UnconfirmedData("Evidence is not yet available at this action")

    def _check_price(
        self, price: Price, when: Moment | None, state: PortfolioState,
        instrument_id: str, *, execution: bool,
    ) -> None:
        if not isinstance(price, Price):
            raise UnconfirmedData("Explicit Price object is required")
        self._check_evidence(price.evidence, when)
        expected = PriceBasis.NOMINAL if self.unit_mode is UnitMode.NOMINAL else PriceBasis.NORMALIZED
        if price.basis is not expected:
            raise PriceBasisError(f"Expected {expected.value} price; got {price.basis.value}")
        if self.data_mode is DataMode.HISTORICAL and price.observed_at is None:
            raise UnconfirmedData("Historical price requires observed_at")
        if price.observed_at is not None:
            if when is None:
                raise UnconfirmedData("Dated initial price requires as_of")
            if price.observed_at > when:
                raise UnconfirmedData("Future price cannot be used")
            if execution and price.observed_at.day != when.day:
                raise UnconfirmedData("Execution requires a price for this trading day")
            cutoff = state.price_valid_from.get(instrument_id)
            if cutoff is not None and price.observed_at < cutoff:
                raise PriceBasisError("Quote precedes the latest unit/right change")
        detached = state.detached_event_ids.get(instrument_id, set())
        if price.included_event_ids & detached:
            raise PriceBasisError("Quote includes a right already recognized separately")
        if price.includes_rights and detached and not price.included_event_ids:
            raise PriceBasisError("Ambiguous cum-right quote after a separation; identify the event")
        if execution and (not price.executable or price.value <= 0):
            raise PriceBasisError("This price is valuation-only or not a positive execution price")

    def _nominal(self, state: PortfolioState, instrument_id: str, quantity: Decimal) -> Decimal:
        return quantity / state.unit_scales[instrument_id]

    def _eligible(self, state: PortfolioState, instrument_id: str, explicit: Decimal | None) -> Decimal:
        self._require_instrument(instrument_id)
        held = state.positions.get(instrument_id, D(0))
        not_yet_distributed = sum(state.deferred_share_delivery.get(instrument_id, {}).values(), D(0))
        nominal = self._nominal(state, instrument_id, held - not_yet_distributed)
        eligible = nominal if explicit is None else D(explicit)
        if eligible < 0 or eligible > nominal:
            raise ValidationError("Eligible quantity must be within the held nominal position")
        return eligible

    def _whole(self, quantity: Decimal) -> None:
        if self._fractional_nominal:
            return
        if quantity != quantity.to_integral_value():
            raise NonIntegralNominalQuantity("Operation requires whole nominal shares")

    def _dispatch(self, state: PortfolioState, action: Action) -> None:
        if isinstance(action, Split):
            self._require_live_instrument(state, action.instrument_id)
            self._check_effective_date(action.trading_effective_date, action.when, "split trading date")
            ratio = D(action.ratio)
            if ratio <= 0:
                raise ValidationError("Split ratio must be positive")
            key = action.instrument_id
            if action.fraction_claim_id is not None:
                if self.unit_mode is not UnitMode.NOMINAL or self._fractional_nominal:
                    raise UnsupportedConvention("Split cash-in-lieu requires whole nominal shares")
                if (state.positions.get(key, D(0)) != state.sellable.get(key, D(0))
                        or state.deferred_share_delivery.get(key)):
                    raise UnavailableSale("Split cash-in-lieu requires fully delivered, sellable holdings")
                self._new_claim_id(state, action.fraction_claim_id)
            state.price_valid_from[key] = action.when
            if self.unit_mode is UnitMode.NOMINAL:
                state.positions[key] = state.positions.get(key, D(0)) * ratio
                state.sellable[key] = state.sellable.get(key, D(0)) * ratio
                if action.fraction_claim_id is not None:
                    whole = state.positions[key].to_integral_value(rounding=ROUND_FLOOR)
                    fraction = state.positions[key] - whole
                    state.positions[key] = state.sellable[key] = whole
                    if fraction:
                        state.receivables[action.fraction_claim_id] = Claim(
                            action.fraction_claim_id, SPLIT_CASH_IN_LIEU, None, None, key,
                            fraction, action.event_id, action.evidence,
                        )
                    else:
                        state.used_claim_ids.remove(action.fraction_claim_id)
                if key in state.deferred_share_delivery:
                    state.deferred_share_delivery[key] = {
                        day: quantity * ratio for day, quantity in state.deferred_share_delivery[key].items()
                    }
                if key in state.marks:
                    state.marks[key] = replace(state.marks[key], value=state.marks[key].value / ratio, executable=False)
            else:
                state.unit_scales[key] /= ratio
                if key in state.marks:
                    state.marks[key] = replace(state.marks[key], executable=False)
            self._whole(self._nominal(state, key, state.positions.get(key, D(0))))
            self._whole(self._nominal(state, key, state.sellable.get(key, D(0))))

        elif isinstance(action, DividendEntitlement):
            self._require_live_instrument(state, action.instrument_id)
            self._check_effective_date(action.ex_date, action.when, "dividend ex-date")
            eligible = self._eligible(state, action.instrument_id, action.eligible_nominal_qty)
            rate = D(action.amount_per_nominal_share)
            due = _date(action.pay_date)
            if rate < 0 or due < action.when.day:
                raise ValidationError("Invalid dividend rate or payable date")
            self._new_claim_id(state, action.claim_id)
            state.receivables[action.claim_id] = Claim(
                action.claim_id, "cash_dividend", eligible * rate, due,
                action.instrument_id, eligible, action.event_id, action.evidence,
            )
            # Ex-price is a market observation, never mechanically P_previous - d.
            state.marks.pop(action.instrument_id, None)
            self._detach_right(state, action.instrument_id, action.event_id, action.when)

        elif isinstance(action, PayClaim):
            claim = self._get_claim(state, action.claim_id)
            if claim.amount is None:
                raise UnknownClaimAmount("Cannot pay an unknown cash-in-lieu amount")
            if claim.pay_date is None or action.when.day < claim.pay_date:
                raise PaymentNotDue("Claim is not payable at this date")
            state.cash += claim.amount
            del state.receivables[action.claim_id]
            state.deferred_claim_payment.pop(action.claim_id, None)

        elif isinstance(action, ConfirmClaim):
            claim = self._get_claim(state, action.claim_id)
            if claim.kind == SPLIT_CASH_IN_LIEU:
                raise ValidationError("Split cash-in-lieu requires confirmed cash credit")
            amount = D(action.amount)
            due = _date(action.pay_date) if action.pay_date is not None else None
            merger_claim = (claim.source_event_id, "mandatory_merger") in state.applied_stages
            if due is None and not merger_claim:
                raise ValidationError("Legacy claim confirmation requires a payable date")
            if claim.amount is not None:
                fills_missing_date = merger_claim and claim.pay_date is None and due is not None and amount == claim.amount
                if not fills_missing_date:
                    raise ValidationError("Claim already has a known amount; revision needs reconciliation")
            if amount < 0 or (due is not None and due < action.when.day):
                raise ValidationError("Invalid confirmed proceeds or future payable date")
            state.receivables[action.claim_id] = replace(
                claim, amount=amount, pay_date=due, evidence=action.evidence,
            )

        elif isinstance(action, SpinOff):
            self._spin_off(state, action)

        elif isinstance(action, MandatoryMerger):
            self._mandatory_merger(state, action)

        elif isinstance(action, ReleaseShares):
            self._require_live_instrument(state, action.instrument_id)
            quantity = D(action.quantity)
            key = action.instrument_id
            locked = state.positions.get(key, D(0)) - state.sellable.get(key, D(0))
            locked -= sum(state.deferred_share_delivery.get(key, {}).values(), D(0))
            if quantity <= 0 or quantity > locked:
                raise UnavailableSale("Release exceeds holdings currently eligible for delivery")
            self._whole(self._nominal(state, key, quantity))
            state.sellable[key] = state.sellable.get(key, D(0)) + quantity

        elif isinstance(action, Trade):
            self._trade(state, action)

        elif isinstance(action, SetMark):
            self._require_live_instrument(state, action.instrument_id)
            self._check_price(action.price, action.when, state, action.instrument_id, execution=False)
            state.marks[action.instrument_id] = action.price

    @staticmethod
    def _defer_share_delivery(state: PortfolioState, instrument_id: str, day: date, quantity: Decimal) -> None:
        dates = state.deferred_share_delivery.setdefault(instrument_id, {})
        trading_date = day.isoformat()
        dates[trading_date] = dates.get(trading_date, D(0)) + quantity

    def _spin_off(self, state: PortfolioState, action: SpinOff) -> None:
        self._require_live_instrument(state, action.parent_id)
        self._require_live_instrument(state, action.child_id)
        if action.parent_id == action.child_id:
            raise ValidationError("Distribution requires a different permanent child ID")
        if action.ratio_precision != "exact":
            raise UnconfirmedData("An approximate distribution ratio cannot create exact holdings or cash-in-lieu")
        if _date(action.ex_date) != action.when.day:
            raise ValidationError("SpinOff must be applied on its ex-separation date")
        if not isinstance(action.delivered, bool):
            raise ValidationError("delivered must be an explicit boolean")
        distribution = _date(action.legal_distribution_date) if action.legal_distribution_date is not None else None
        deferred = distribution is not None and distribution > action.when.day
        if deferred and action.delivered:
            raise UnavailableSale("Shares cannot be delivered before legal distribution")
        ratio = action.ratio if isinstance(action.ratio, Fraction) else D(action.ratio)
        if ratio <= 0:
            raise ValidationError("Distribution ratio must be positive")
        if state.unit_scales[action.child_id] != D(1):
            raise ValidationError("This minimum requires child unit scale 1")
        eligible = self._eligible(state, action.parent_id, action.eligible_nominal_qty)
        self._detach_right(state, action.parent_id, action.event_id, action.when)
        if action.parent_ex_price is not None:
            if not isinstance(action.parent_ex_price, Price):
                raise UnconfirmedData("Parent ex-price must be explicit Price or None")
            self._check_price(action.parent_ex_price, action.when, state, action.parent_id, execution=False)
        if action.child_price is not None:
            self._check_price(action.child_price, action.when, state, action.child_id, execution=False)
        if isinstance(ratio, Fraction):
            entitlement = Fraction(eligible) * ratio
            whole = D(int(entitlement))
            fraction = entitlement - int(whole)
        else:
            entitlement = eligible * ratio
            whole = entitlement.to_integral_value(rounding=ROUND_FLOOR)
            fraction = entitlement - whole
        if fraction:
            claim_id = action.fraction_claim_id or action.event_id + ":cash_in_lieu"
            self._new_claim_id(state, claim_id)
            state.receivables[claim_id] = Claim(
                claim_id, "cash_in_lieu", None, None, action.child_id,
                fraction, action.event_id, action.evidence,
            )
            if deferred:
                state.deferred_claim_payment[claim_id] = distribution.isoformat()
        if action.parent_ex_price is None:
            # Rights can be established before the opening ex-price is known.
            state.marks.pop(action.parent_id, None)
        else:
            state.marks[action.parent_id] = action.parent_ex_price
        state.detached_parent_ids.add(action.parent_id)
        if whole:
            state.positions[action.child_id] = state.positions.get(action.child_id, D(0)) + whole
            state.sellable[action.child_id] = state.sellable.get(action.child_id, D(0)) + (whole if action.delivered else D(0))
            if deferred:
                self._defer_share_delivery(state, action.child_id, distribution, whole)
        if action.child_price is not None:
            state.marks[action.child_id] = action.child_price

    def _mandatory_merger(self, state: PortfolioState, action: MandatoryMerger) -> None:
        if self.unit_mode is not UnitMode.NOMINAL:
            raise UnsupportedConvention("Mandatory merger requires nominal units")
        predecessor, successor = action.predecessor_id, action.successor_id
        self._require_live_instrument(state, predecessor)
        if predecessor in state.deferred_share_delivery:
            raise UnconfirmedData("Merger needs separate terms for stock rights awaiting legal distribution")
        if _date(action.effective_date) > action.when.day:
            raise ValidationError("Mandatory merger cannot be booked before it takes effect")
        ratio, cash_rate = D(action.successor_ratio), D(action.cash_per_old_share)
        if ratio < 0 or cash_rate < 0 or (ratio == 0 and cash_rate == 0):
            raise ValidationError("Mandatory merger needs nonnegative terms and positive consideration")
        if (successor is None) != (ratio == 0) or successor == predecessor:
            raise ValidationError("Stock consideration needs a different successor and positive ratio")
        if successor is not None:
            self._require_live_instrument(state, successor)

        quantity = state.positions.pop(predecessor, D(0))
        state.sellable.pop(predecessor, None)
        state.marks.pop(predecessor, None)
        state.retired_instruments.add(predecessor)

        if quantity and cash_rate:
            cash_id = action.event_id + ":cash"
            self._new_claim_id(state, cash_id)
            state.receivables[cash_id] = Claim(
                cash_id, "cash_merger", quantity * cash_rate, None,
                predecessor, quantity, action.event_id, action.evidence,
            )
        if successor is not None and quantity:
            entitlement = quantity * ratio
            whole = entitlement.to_integral_value(rounding=ROUND_FLOOR)
            fraction = entitlement - whole
            if whole:
                state.positions[successor] = state.positions.get(successor, D(0)) + whole
            if fraction:
                fraction_id = action.event_id + ":cash_in_lieu"
                self._new_claim_id(state, fraction_id)
                state.receivables[fraction_id] = Claim(
                    fraction_id, "cash_in_lieu", None, None,
                    successor, fraction, action.event_id, action.evidence,
                )

    def _trade(self, state: PortfolioState, action: Trade) -> None:
        self._require_live_instrument(state, action.instrument_id)
        if action.trading_regime != "regular_way":
            raise UnsupportedConvention("Only regular_way trades are supported; WI/due-bill trades need another handler")
        key = action.instrument_id
        quantity, fee = D(action.quantity), D(action.fee)
        if quantity == 0 or fee < 0:
            raise ValidationError("Trade quantity must be nonzero and fee nonnegative")
        self._whole(self._nominal(state, key, abs(quantity)))
        self._check_price(action.price, action.when, state, key, execution=True)
        before_value = self._value(state, at=action.when)
        if before_value.total is None:
            raise IncompleteValuation(before_value)
        if quantity > 0 and key not in self.selection_universe:
            raise OutsideUniverse("Purchases outside the selection universe are forbidden")
        if quantity < 0 and -quantity > state.sellable.get(key, D(0)):
            raise UnavailableSale("Requested sale exceeds delivered, saleable holdings")
        cash_delta = -quantity * action.price.value - fee
        if state.cash + cash_delta < 0:
            raise InsufficientCash("Receivables and locked assets are not settled cash")
        state.cash += cash_delta
        state.positions[key] = state.positions.get(key, D(0)) + quantity
        state.sellable[key] = state.sellable.get(key, D(0)) + quantity
        after_value = self._value(state, at=action.when)
        if after_value.total is None:
            raise IncompleteValuation(after_value)

    def _check_effective_date(self, effective: date | None, when: Moment, label: str) -> None:
        if effective is None:
            if self.data_mode is DataMode.HISTORICAL:
                raise UnconfirmedData(f"Historical action requires explicit {label}")
        elif _date(effective) != when.day:
            raise ValidationError(f"Action date differs from {label}")

    @staticmethod
    def _detach_right(state: PortfolioState, instrument_id: str, event_id: str, when: Moment) -> None:
        state.detached_parent_ids.add(instrument_id)
        state.detached_event_ids.setdefault(instrument_id, set()).add(event_id)
        state.price_valid_from[instrument_id] = when

    @staticmethod
    def _new_claim_id(state: PortfolioState, claim_id: str) -> None:
        if not isinstance(claim_id, str) or not claim_id.strip():
            raise ValidationError("Nonempty claim ID is required")
        if claim_id in state.used_claim_ids:
            raise ValidationError("Claim ID already used, including paid claims")
        state.used_claim_ids.add(claim_id)

    @staticmethod
    def _get_claim(state: PortfolioState, claim_id: str) -> Claim:
        if claim_id not in state.receivables:
            raise ValidationError("Claim is absent or already paid")
        return state.receivables[claim_id]

    def _validate_state(self, state: PortfolioState) -> None:
        if state.cash < 0:
            raise InsufficientCash("Negative cash is forbidden")
        for key, scale in state.unit_scales.items():
            self._require_instrument(key)
            if scale <= 0 or (self.unit_mode is UnitMode.NOMINAL and scale != D(1)):
                raise ValidationError("Invalid accounting unit scale")
        active_ids = state.positions.keys() | state.sellable.keys() | state.marks.keys()
        if state.retired_instruments & active_ids:
            raise ValidationError("Retired instruments cannot keep positions or marks")
        for key in set(state.positions) | set(state.sellable):
            self._require_instrument(key)
            held = state.positions.get(key, D(0))
            available = state.sellable.get(key, D(0))
            if held < 0 or available < 0 or available > held:
                raise ValidationError("Position/saleable quantity violates long-only limits")
            self._whole(self._nominal(state, key, held))
            self._whole(self._nominal(state, key, available))
        for key, deliveries in state.deferred_share_delivery.items():
            self._require_live_instrument(state, key)
            locked = state.positions.get(key, D(0)) - state.sellable.get(key, D(0))
            if any(quantity <= 0 for quantity in deliveries.values()) or sum(deliveries.values(), D(0)) > locked:
                raise ValidationError("Deferred delivery exceeds locked holdings")
        for claim in state.receivables.values():
            if claim.amount is not None and claim.amount < 0:
                raise ValidationError("Negative receivable is forbidden")
        for claim_id, minimum in state.deferred_claim_payment.items():
            due = state.receivables[claim_id].pay_date
            if due is not None and due.isoformat() < minimum:
                raise PaymentNotDue("Cash-in-lieu cannot be payable before legal distribution")

    def _value(self, state: PortfolioState, *, at: Moment | None = None) -> Valuation:
        with localcontext() as context:
            context.prec = 50
            subtotal = state.cash
            unknown: list[str] = []
            valuation_at = state.last_moment if at is None else at
            for key, quantity in sorted(state.positions.items()):
                if quantity == 0:
                    continue
                mark = state.marks.get(key)
                if mark is None:
                    unknown.append("mark:" + key)
                elif (
                    self.data_mode is DataMode.HISTORICAL
                    and valuation_at is not None
                    and (mark.observed_at is None or mark.observed_at.day != valuation_at.day)
                ):
                    # A last observed quote is retained for audit but is not silently
                    # promoted into a current-day historical valuation.
                    unknown.append("stale_mark:" + key)
                else:
                    subtotal += quantity * mark.value
            for key, claim in sorted(state.receivables.items()):
                if claim.amount is None:
                    unknown.append("claim:" + key)
                else:
                    subtotal += claim.amount
            return Valuation(None if unknown else subtotal, subtotal, tuple(unknown))

    @staticmethod
    def _postings(before: PortfolioState, after: PortfolioState) -> tuple[Posting, ...]:
        postings: list[Posting] = []
        if before.cash != after.cash:
            postings.append(Posting("cash", "USD", before.cash, after.cash, after.cash - before.cash))
        for field_name, account in (
            ("positions", "position"), ("sellable", "sellable"),
            ("unit_scales", "unit_scale"), ("marks", "mark"),
            ("receivables", "receivable"),
            ("deferred_share_delivery", "deferred_delivery"),
            ("deferred_claim_payment", "deferred_claim_payment"),
            ("price_valid_from", "price_valid_from"),
            ("detached_event_ids", "detached_event_ids"),
        ):
            old, new = getattr(before, field_name), getattr(after, field_name)
            for key in sorted(set(old) | set(new)):
                first, second = old.get(key), new.get(key)
                if first == second:
                    continue
                if account in {"position", "sellable", "unit_scale"}:
                    delta = (second or D(0)) - (first or D(0))
                elif account == "receivable":
                    a = D(0) if first is None else first.amount
                    b = D(0) if second is None else second.amount
                    delta = None if a is None or b is None else b - a
                elif account == "mark":
                    delta = None if first is None or second is None else second.value - first.value
                else:
                    delta = None
                postings.append(Posting(account, key, deepcopy(first), deepcopy(second), delta))
        if before.detached_parent_ids != after.detached_parent_ids:
            postings.append(Posting("detached_rights", "parents", frozenset(before.detached_parent_ids), frozenset(after.detached_parent_ids), None))
        for key in sorted(after.retired_instruments - before.retired_instruments):
            postings.append(Posting("retired", key, False, True, None))
        return tuple(postings)
