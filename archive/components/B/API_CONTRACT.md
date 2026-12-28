# Minimal accounting API — audited v2

Python standard library only. Use `D("...")` (Decimal); floats are rejected.

## Types and setup

`Moment(day, phase, sequence=0)` accepts ISO day or `datetime.date`.
Phases: `Phase.BEFORE_OPEN`, `MARK`, `TRADE`, `PAYMENT` in that order.
`Evidence(status, source, available_at=None)`; statuses `SYNTHETIC`, `VERIFIED`, `UNCONFIRMED`.
`Instrument(instrument_id, symbol, currency="USD")`.
`Price(value, basis, evidence, includes_rights=False, executable=False, observed_at=None, included_event_ids=frozenset())`.
`PriceBasis.NOMINAL`, `NORMALIZED`, `ADJUSTED`, `UNKNOWN`.
`UnitMode.NOMINAL` / `NORMALIZED`; `DataMode.SYNTHETIC` / `HISTORICAL`.

`Ledger(instruments, *, cash, positions=None, sellable=None, marks=None, unit_scales=None, selection_universe=None, unit_mode=UnitMode.NOMINAL, data_mode=DataMode.SYNTHETIC, as_of=None)`.

`instruments` is an iterable of Instrument. Quantities, cash, scales and prices are Decimal/string/integer; no binary float inputs. In normalized mode quantity is in normalized accounting units, scale b is accounting units per nominal share. `sellable` defaults to all initial holdings. Initial holdings are supplied assumptions, not imported from provider OHLC.

## Actions (all keyword-only)

Every action has `event_id`, `when`, `evidence`.

- `Split(instrument_id, ratio, trading_effective_date=None)` — BEFORE_OPEN. Explicit matching trading_effective_date is required in HISTORICAL mode; this is not automatically the issuer's legal-effective timestamp.
- `DividendEntitlement(instrument_id, amount_per_nominal_share, pay_date, claim_id, eligible_nominal_qty=None, ex_date=None)` — BEFORE_OPEN; default eligible quantity is current nominal quantity. HISTORICAL requires an explicit matching ex_date. Invalidates the prior mark even when the current holding is zero, so an ex-date buyer cannot inherit a cum-dividend mark. A separate SetMark supplies the ex-price.
- `PayClaim(claim_id)` — PAYMENT; must know amount and reach `pay_date`.
- `ConfirmClaim(claim_id, amount, pay_date)` — BEFORE_OPEN; confirms previously unknown fractional proceeds, does not create cash.
- `SpinOff(parent_id, child_id, ratio, ex_date, parent_ex_price=None, child_price=None, fraction_claim_id=None, delivered=False, eligible_nominal_qty=None, legal_distribution_date=None, ratio_precision="exact")` — BEFORE_OPEN on ex_date, never legal-date-only recognition. Approximate/unknown ratio precision rejects, including with VERIFIED evidence. Child scale must be 1. Whole child quantity plus unknown fractional cash claim. Child retained even if not in selection universe. Missing parent ex-price invalidates its old cum-right mark; confirmed quantities are still posted and NAV stays unknown until a later SetMark.
- `ReleaseShares(instrument_id, quantity)` — BEFORE_OPEN; quantity in accounting units, positive, limited by locked holdings.
- `Trade(instrument_id, quantity, price, fee=0, trading_regime="regular_way")` — TRADE; signed quantity (+buy/-sell) in accounting units, whole nominal shares only, T+0 prototype settlement. Only regular_way supported; WI/ex_distribution/unknown regimes reject. Price must explicitly have executable=True. Complete valuation is required before and after the trade; a purchase without a mark for the resulting position rejects atomically.
- `SetMark(instrument_id, price)` — MARK.

`ledger.apply(action)` returns JournalEntry; rejected operations leave state/journal unchanged.
`ledger.run(actions, *, allow_incomplete_end=False)` sorts by Moment, rejects equal Moments and multi-day batches, and is atomic. Its final valuation must be complete unless incomplete diagnostics are explicitly requested. Even with allow_incomplete_end=True, Trade remains strict. An empty batch does not advance the clock or create a new dated NAV; the adapter must verify the intended valuation date explicitly.
Direct sequential calls require strictly increasing Moment; `sequence` distinguishes actions within a phase.

`ledger.state` and `ledger.journal` return detached snapshots.
State fields include `cash`, `positions`, `sellable`, `unit_scales`, `marks`, `receivables`, `applied_stages`, `last_moment`, `detached_parent_ids`, `used_claim_ids`, `price_valid_from`, `detached_event_ids`. A paid claim ID cannot be reused for a new claim.
Claim fields: `claim_id`, `kind`, `amount`, `pay_date`, `underlying_id`, `underlying_quantity`, `source_event_id`, `evidence`.
`ledger.valuation(*, allow_incomplete=False)` gives a complete `Valuation(total, known_subtotal, unknown_components)` or raises `IncompleteValuation`. Explicit `allow_incomplete=True` returns a diagnostic result with total=None for missing/currently stale marks or unknown claim amounts. The exception preserves `.valuation` and `.unknown_components` for diagnosis. Never feed a partial subtotal into strategy weights, returns, Kelly/Markowitz or annual risk.

In HISTORICAL mode, a held asset must have a mark observed on the valuation day (the current state.last_moment day; during Trade, the action day). Previous marks remain inspectable but are not silently carried into a current NAV. SYNTHETIC mode treats fixture prices as constant between explicit changes.

JournalEntry retains the immutable typed `action` as well as postings, evidence, Moment, cash_delta and before/after valuations. Thus fill price, absolute fee, ratio, original legal distribution date and confirmation parameters are auditable rather than inferred from net cash. Configuration properties unit_mode/data_mode/selection_universe are read-only.

Exceptions subclass LedgerError: `ValidationError`, `UnconfirmedData`, `PriceBasisError`, `DuplicateEvent`, `TimeOrderError`, `PhaseError`, `InsufficientCash`, `UnavailableSale`, `OutsideUniverse`, `UnknownClaimAmount`, `PaymentNotDue`, `NonIntegralNominalQuantity`, `IncompleteValuation`, `UnsupportedConvention`.

Price observations before `price_valid_from` (the latest split/right-separation Moment) reject, even if they carry a VERIFIED NOMINAL label. Per-event `included_event_ids` intersecting detached_event_ids reject. Nonempty included_event_ids require includes_rights=True. An unqualified includes_rights=True after separation rejects conservatively; an explicitly identified different future right may still be included before its own separation.

Canonical idempotence is `(event_id, stage)`; repeated stages reject. A correction must use a separate explicit reconciliation process, not a renamed duplicate. No claim that differently named duplicates are economically identified automatically.

## Deliberate limits

USD, long-only, whole nominal shares for trades, externally specified absolute fees. Settlement for trades is T+0; historical settlement lags are not implemented. Dividend money arrives at PAYMENT phase, so cannot fund that day's TRADE phase. Synthetic prices are admitted only in synthetic ledgers. Historical mode requires verified evidence with available_at, explicit price observed_at, and an explicit initial as_of. A historical fill must use a price observed on its trading day, available no later than the fill. A mechanically carried split mark is valuation-only and cannot be used as an executable price. Split outcomes requiring fractional nominal-share handling reject in this minimum.

SpinOff is an ex-separation handler. Intraday PFE WI/VTRSV/due-bill transactions and an independent cum-right decomposition are outside this minimum. A cum-right parent price is rejected when separately recognizing the child. An ordinary ledger can retain the original cum-right parent mark before ex-separation without adding the child twice.

Moment phases are ordering conventions, not literal open/close timestamps. A daily Close cannot be labeled available at opening. The data adapter must supply field-level timing, canonical IDs, provenance, event coverage and exact unit bases. VERIFIED is a trust assertion from that adapter, not an automatic check of a provider. Unknown mandatory events cannot be omitted or caught-and-skipped. Data errors stop the affected trajectory; reconciliation actions may be processed separately to diagnose and resolve them.
