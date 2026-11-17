"""Independent economic boundary tests; all monetary oracles are literal constants.

These tests do not reconstruct or call accounting code to calculate expectations.
Before/after snapshots are used only to check that rejected operations are atomic.
Every market price in this file is synthetic unless a test explicitly exercises
the historical-evidence validation path (whose example prices are still test inputs).
"""

import unittest

from corporate_events import (
    D, ConfirmClaim, DataMode, DividendEntitlement, Evidence, EvidenceStatus,
    Instrument, InsufficientCash, Ledger, LedgerError, Moment,
    NonIntegralNominalQuantity, PayClaim, PaymentNotDue, Phase, PhaseError,
    Price, PriceBasis, PriceBasisError, ReleaseShares, SetMark, SpinOff,
    Split, TimeOrderError, Trade, UnitMode,
)


SYNTHETIC = Evidence(EvidenceStatus.SYNTHETIC, "independent synthetic guard fixture")
A = "synthetic:parent:v1"
B = "synthetic:external:v1"


def moment(day, phase, sequence=0):
    return Moment(day, phase, sequence)


def price(value, *, basis=PriceBasis.NOMINAL, evidence=SYNTHETIC,
          includes_rights=False, observed_at=None):
    return Price(D(value), basis, evidence, includes_rights=includes_rights,
                 observed_at=observed_at, executable=True)


def portfolio(*, quantity="10", cash="0", mark="100", scale="1",
              unit_mode=UnitMode.NOMINAL):
    basis = (PriceBasis.NOMINAL if unit_mode is UnitMode.NOMINAL
             else PriceBasis.NORMALIZED)
    return Ledger(
        [Instrument(A, "SAME"), Instrument(B, "SAME")],
        cash=D(cash), positions={A: D(quantity)}, sellable={A: D(quantity)},
        marks={A: price(mark, basis=basis)}, unit_scales={A: D(scale), B: D("1")},
        selection_universe={A}, unit_mode=unit_mode,
    )


def ex_dividend_state():
    ledger = portfolio()
    ledger.apply(DividendEntitlement(
        event_id="div-1", when=moment("2030-01-02", Phase.BEFORE_OPEN),
        evidence=SYNTHETIC, instrument_id=A, amount_per_nominal_share=D("10"),
        pay_date="2030-01-04", claim_id="dividend-cash",
    ))
    ledger.apply(SetMark(
        event_id="ex-price", when=moment("2030-01-02", Phase.MARK),
        evidence=SYNTHETIC, instrument_id=A, price=price("90"),
    ))
    return ledger


def distribution(*, event_id="spinoff-1", includes_rights=False,
                 when_day="2030-01-02", ex_date="2030-01-02"):
    return SpinOff(
        event_id=event_id, when=moment(when_day, Phase.BEFORE_OPEN),
        evidence=SYNTHETIC, parent_id=A, child_id=B, ratio=D("0.125"),
        parent_ex_price=price("45", includes_rights=includes_rights),
        child_price=price("40"), fraction_claim_id="fraction-cash",
        ex_date=ex_date, legal_distribution_date="2030-01-01", delivered=False,
    )


class EconomicGuardTests(unittest.TestCase):
    def assert_rejected_without_mutation(self, ledger, exception, action):
        state_before = ledger.state
        journal_before = ledger.journal
        with self.assertRaises(exception):
            ledger.apply(action)
        self.assertEqual(ledger.state, state_before)
        self.assertEqual(ledger.journal, journal_before)

    def test_normalized_trade_cannot_sell_half_a_nominal_share(self):
        ledger = portfolio(quantity="20", cash="100", mark="50", scale="2",
                           unit_mode=UnitMode.NORMALIZED)
        self.assert_rejected_without_mutation(
            ledger, NonIntegralNominalQuantity,
            Trade(event_id="half-share", when=moment("2030-01-02", Phase.TRADE),
                  evidence=SYNTHETIC, instrument_id=A, quantity=D("-1"),
                  price=price("50", basis=PriceBasis.NORMALIZED), fee=D("1")),
        )
        self.assertEqual(ledger.valuation().total, D("1100"))

    def test_normalized_whole_nominal_sale_has_equivalent_cash_and_fee(self):
        # Two normalized units = one real share. 100 + 2*50 - 1 = 199;
        # remaining value 18*50 + 199 = 1099. These values are hand calculated.
        ledger = portfolio(quantity="20", cash="100", mark="50", scale="2",
                           unit_mode=UnitMode.NORMALIZED)
        ledger.apply(Trade(
            event_id="one-real-share", when=moment("2030-01-02", Phase.TRADE),
            evidence=SYNTHETIC, instrument_id=A, quantity=D("-2"),
            price=price("50", basis=PriceBasis.NORMALIZED), fee=D("1"),
        ))
        self.assertEqual(ledger.state.positions[A], D("18"))
        self.assertEqual(ledger.state.cash, D("199"))
        self.assertEqual(ledger.valuation().total, D("1099"))

    def test_same_symbol_does_not_merge_permanent_instrument_ids(self):
        ledger = portfolio(cash="50")
        ledger.apply(Trade(
            event_id="id-sale", when=moment("2030-01-02", Phase.TRADE),
            evidence=SYNTHETIC, instrument_id=A, quantity=D("-1"),
            price=price("100"), fee=D("1"),
        ))
        self.assertEqual(ledger.state.positions[A], D("9"))
        self.assertEqual(ledger.state.positions.get(B, D("0")), D("0"))
        self.assertEqual(ledger.state.cash, D("149"))
        self.assertEqual(ledger.valuation().total, D("1049"))

    def test_unconfirmed_event_cannot_change_position_or_clock(self):
        ledger = portfolio(cash="50")
        unconfirmed = Evidence(EvidenceStatus.UNCONFIRMED, "unclassified provider field")
        self.assert_rejected_without_mutation(
            ledger, LedgerError,
            Split(event_id="not-verified", when=moment("2030-01-02", Phase.BEFORE_OPEN),
                  evidence=unconfirmed, instrument_id=A, ratio=D("1.054")),
        )
        self.assertEqual(ledger.state.positions[A], D("10"))
        self.assertEqual(ledger.valuation().total, D("1050"))

    def test_future_event_evidence_is_not_available_to_today(self):
        ledger = portfolio()
        future = Evidence(EvidenceStatus.VERIFIED, "later disclosure",
                          available_at=moment("2030-01-03", Phase.BEFORE_OPEN))
        self.assert_rejected_without_mutation(
            ledger, LedgerError,
            Split(event_id="future-ratio", when=moment("2030-01-02", Phase.BEFORE_OPEN),
                  evidence=future, instrument_id=A, ratio=D("2")),
        )

    def test_execution_price_rejects_adjusted_and_unknown_bases(self):
        for basis in (PriceBasis.ADJUSTED, PriceBasis.UNKNOWN):
            with self.subTest(basis=basis):
                ledger = portfolio(quantity="0", cash="1000")
                self.assert_rejected_without_mutation(
                    ledger, PriceBasisError,
                    Trade(event_id="basis", when=moment("2030-01-02", Phase.TRADE),
                          evidence=SYNTHETIC, instrument_id=A, quantity=D("1"),
                          price=price("100", basis=basis), fee=D("0")),
                )
                self.assertEqual(ledger.state.cash, D("1000"))

    def test_future_observation_or_price_evidence_cannot_fill_trade(self):
        for future_observation in (False, True):
            with self.subTest(future_observation=future_observation):
                ledger = portfolio(quantity="0", cash="1000")
                future_moment = moment("2030-01-03", Phase.MARK)
                ev = (SYNTHETIC if future_observation else
                      Evidence(EvidenceStatus.VERIFIED, "future price release", future_moment))
                p = price("100", evidence=ev,
                          observed_at=future_moment if future_observation else None)
                self.assert_rejected_without_mutation(
                    ledger, LedgerError,
                    Trade(event_id="future-price", when=moment("2030-01-02", Phase.TRADE),
                          evidence=SYNTHETIC, instrument_id=A, quantity=D("1"),
                          price=p, fee=D("0")),
                )

    def test_historical_setup_requires_price_observation_and_availability(self):
        as_of = moment("2030-01-01", Phase.MARK)
        known = Evidence(EvidenceStatus.VERIFIED, "historical fixture", as_of)
        missing_time = Evidence(EvidenceStatus.VERIFIED, "missing availability")
        bad_prices = (
            price("100", evidence=known, observed_at=None),
            price("100", evidence=missing_time, observed_at=as_of),
            price("100", evidence=SYNTHETIC, observed_at=as_of),
        )
        for p in bad_prices:
            with self.subTest(price=p):
                with self.assertRaises(LedgerError):
                    Ledger([Instrument(A, "HISTORY")], cash=D("0"),
                           positions={A: D("10")}, marks={A: p},
                           data_mode=DataMode.HISTORICAL, as_of=as_of)

    def test_historical_action_cannot_use_synthetic_evidence(self):
        as_of = moment("2030-01-01", Phase.MARK)
        known = Evidence(EvidenceStatus.VERIFIED, "historical fixture", as_of)
        ledger = Ledger([Instrument(A, "HISTORY")], cash=D("0"),
                        positions={A: D("10")},
                        marks={A: price("100", evidence=known, observed_at=as_of)},
                        data_mode=DataMode.HISTORICAL, as_of=as_of)
        self.assert_rejected_without_mutation(
            ledger, LedgerError,
            Split(event_id="synthetic-in-history",
                  when=moment("2030-01-02", Phase.BEFORE_OPEN),
                  evidence=SYNTHETIC, instrument_id=A, ratio=D("2")),
        )

    def test_pay_before_due_date_cannot_create_cash(self):
        ledger = ex_dividend_state()
        self.assertEqual(ledger.valuation().total, D("1000"))
        self.assert_rejected_without_mutation(
            ledger, PaymentNotDue,
            PayClaim(event_id="early-pay", when=moment("2030-01-03", Phase.PAYMENT),
                     evidence=SYNTHETIC, claim_id="dividend-cash"),
        )
        self.assertEqual(ledger.state.cash, D("0"))
        self.assertEqual(ledger.state.receivables["dividend-cash"].amount, D("100"))

    def test_paid_claim_cannot_be_paid_again_under_another_operation_id(self):
        ledger = ex_dividend_state()
        ledger.apply(PayClaim(
            event_id="first-pay", when=moment("2030-01-04", Phase.PAYMENT),
            evidence=SYNTHETIC, claim_id="dividend-cash",
        ))
        self.assert_rejected_without_mutation(
            ledger, LedgerError,
            PayClaim(event_id="renamed-pay", when=moment("2030-01-05", Phase.PAYMENT),
                     evidence=SYNTHETIC, claim_id="dividend-cash"),
        )
        self.assertEqual(ledger.state.cash, D("100"))
        self.assertEqual(ledger.valuation().total, D("1000"))

    def test_selling_all_shares_does_not_cancel_the_detached_dividend_claim(self):
        # Ex-value is 10*90 + 100 claim = 1000. Sale produces 900 cash;
        # subsequent payment replaces the 100 claim, without another gain.
        ledger = ex_dividend_state()
        ledger.apply(Trade(
            event_id="sell-after-ex", when=moment("2030-01-03", Phase.TRADE),
            evidence=SYNTHETIC, instrument_id=A, quantity=D("-10"),
            price=price("90"), fee=D("0"),
        ))
        self.assertEqual(ledger.state.positions[A], D("0"))
        self.assertEqual(ledger.state.cash, D("900"))
        self.assertEqual(ledger.state.receivables["dividend-cash"].amount, D("100"))
        self.assertEqual(ledger.valuation().total, D("1000"))
        ledger.apply(PayClaim(
            event_id="pay-after-sale", when=moment("2030-01-04", Phase.PAYMENT),
            evidence=SYNTHETIC, claim_id="dividend-cash",
        ))
        self.assertEqual(ledger.state.cash, D("1000"))
        self.assertFalse(ledger.state.receivables)
        self.assertEqual(ledger.valuation().total, D("1000"))

    def test_claim_identity_cannot_be_recycled_after_payment(self):
        ledger = ex_dividend_state()
        ledger.apply(PayClaim(
            event_id="pay-first", when=moment("2030-01-04", Phase.PAYMENT),
            evidence=SYNTHETIC, claim_id="dividend-cash",
        ))
        self.assert_rejected_without_mutation(
            ledger, LedgerError,
            DividendEntitlement(
                event_id="new-event-old-claim",
                when=moment("2030-01-05", Phase.BEFORE_OPEN),
                evidence=SYNTHETIC, instrument_id=A,
                amount_per_nominal_share=D("10"), pay_date="2030-01-06",
                claim_id="dividend-cash",
            ),
        )
        self.assertEqual(ledger.state.cash, D("100"))
        self.assertEqual(ledger.valuation().total, D("1000"))

    def test_later_split_does_not_rescale_existing_dollar_claim(self):
        ledger = ex_dividend_state()
        ledger.apply(Split(
            event_id="later-split", when=moment("2030-01-03", Phase.BEFORE_OPEN),
            evidence=SYNTHETIC, instrument_id=A, ratio=D("2"),
        ))
        self.assertEqual(ledger.state.positions[A], D("20"))
        self.assertEqual(ledger.state.receivables["dividend-cash"].amount, D("100"))
        self.assertEqual(ledger.state.cash, D("0"))
        self.assertEqual(ledger.valuation().total, D("1000"))

    def test_fraction_is_unknown_in_nav_and_cannot_be_paid(self):
        ledger = portfolio(quantity="100", mark="50")
        ledger.apply(distribution())
        value = ledger.valuation(allow_incomplete=True)
        self.assertEqual(value.known_subtotal, D("4980"))
        self.assertIsNone(value.total)
        self.assertTrue(value.unknown_components)
        self.assertEqual(ledger.state.receivables["fraction-cash"].underlying_quantity,
                         D("0.5"))
        self.assert_rejected_without_mutation(
            ledger, LedgerError,
            PayClaim(event_id="invented-fraction-pay",
                     when=moment("2030-01-05", Phase.PAYMENT),
                     evidence=SYNTHETIC, claim_id="fraction-cash"),
        )
        self.assertEqual(ledger.state.cash, D("0"))
        self.assertIsNone(ledger.valuation(allow_incomplete=True).total)

    def test_unknown_child_mark_is_not_silently_valued_at_zero(self):
        ledger = portfolio(quantity="80", mark="50")
        action = SpinOff(
            event_id="no-child-mark", when=moment("2030-01-02", Phase.BEFORE_OPEN),
            evidence=SYNTHETIC, parent_id=A, child_id=B, ratio=D("0.125"),
            parent_ex_price=price("45"), ex_date="2030-01-02", delivered=False,
        )
        ledger.apply(action)
        self.assertEqual(ledger.state.positions[B], D("10"))
        self.assertEqual(ledger.valuation(allow_incomplete=True).known_subtotal, D("3600"))
        self.assertIsNone(ledger.valuation(allow_incomplete=True).total)
        self.assertTrue(ledger.valuation(allow_incomplete=True).unknown_components)

    def test_missing_ex_parent_price_preserves_quantities_but_invalidates_nav(self):
        # 80 parents create 10 children; a child mark of 40 gives only 400
        # known value while the parent ex-price is unknown. Later 80*45+400=4000.
        ledger = portfolio(quantity="80", mark="50")
        ledger.apply(SpinOff(
            event_id="unpriced-separation",
            when=moment("2030-01-02", Phase.BEFORE_OPEN),
            evidence=SYNTHETIC, parent_id=A, child_id=B, ratio=D("0.125"),
            ex_date="2030-01-02", child_price=price("40"), delivered=False,
        ))
        self.assertEqual(ledger.state.positions[A], D("80"))
        self.assertEqual(ledger.state.positions[B], D("10"))
        self.assertNotIn(A, ledger.state.marks)
        self.assertEqual(ledger.valuation(allow_incomplete=True).known_subtotal, D("400"))
        self.assertIsNone(ledger.valuation(allow_incomplete=True).total)
        ledger.apply(SetMark(
            event_id="parent-ex-quote", when=moment("2030-01-02", Phase.MARK),
            evidence=SYNTHETIC, instrument_id=A, price=price("45"),
        ))
        self.assertEqual(ledger.valuation().total, D("4000"))
        self.assertEqual(ledger.state.cash, D("0"))

    def test_historical_event_can_precede_its_first_known_ex_prices(self):
        # Fabricated fixture, not a claim about any actual historical security.
        # Its VERIFIED labels solely exercise historical timestamp enforcement.
        prior = moment("2030-01-01", Phase.MARK)
        ex_open = moment("2030-01-02", Phase.MARK)
        known_event = Evidence(EvidenceStatus.VERIFIED, "test announcement", prior)
        opening_quote = Evidence(EvidenceStatus.VERIFIED, "test opening quote", ex_open)
        ledger = Ledger(
            [Instrument(A, "PARENT"), Instrument(B, "CHILD")],
            cash=D("0"), positions={A: D("80")},
            marks={A: price("50", evidence=known_event, observed_at=prior)},
            selection_universe={A}, data_mode=DataMode.HISTORICAL, as_of=prior,
        )
        ledger.apply(SpinOff(
            event_id="known-before-prices",
            when=moment("2030-01-02", Phase.BEFORE_OPEN),
            evidence=known_event, parent_id=A, child_id=B, ratio=D("0.125"),
            ex_date="2030-01-02", delivered=False,
        ))
        self.assertEqual(ledger.state.positions[A], D("80"))
        self.assertEqual(ledger.state.positions[B], D("10"))
        self.assertEqual(ledger.valuation(allow_incomplete=True).known_subtotal, D("0"))
        self.assertIsNone(ledger.valuation(allow_incomplete=True).total)
        ledger.run([
            SetMark(event_id="known-parent-open", when=ex_open,
                    evidence=opening_quote, instrument_id=A,
                    price=price("45", evidence=opening_quote, observed_at=ex_open)),
            SetMark(event_id="known-child-open",
                    when=moment("2030-01-02", Phase.MARK, 1),
                    evidence=opening_quote, instrument_id=B,
                    price=price("40", evidence=opening_quote, observed_at=ex_open)),
        ])
        self.assertEqual(ledger.valuation().total, D("4000"))
        self.assertEqual(ledger.state.sellable[B], D("0"))

    def test_spinoff_rejects_parent_price_that_already_includes_child_right(self):
        ledger = portfolio(quantity="100", mark="50")
        self.assert_rejected_without_mutation(
            ledger, LedgerError, distribution(includes_rights=True),
        )
        self.assertEqual(ledger.valuation().total, D("5000"))
        self.assertEqual(ledger.state.positions.get(B, D("0")), D("0"))

    def test_detached_parent_rejects_later_cum_right_mark_and_fill(self):
        for action_kind in ("mark", "trade"):
            with self.subTest(action_kind=action_kind):
                ledger = portfolio(quantity="80", mark="50")
                ledger.apply(distribution())
                p = price("50", includes_rights=True)
                if action_kind == "mark":
                    action = SetMark(event_id="bad-mark", instrument_id=A,
                                     when=moment("2030-01-02", Phase.MARK),
                                     evidence=SYNTHETIC, price=p)
                else:
                    action = Trade(event_id="bad-fill", instrument_id=A,
                                   when=moment("2030-01-02", Phase.TRADE),
                                   evidence=SYNTHETIC, quantity=D("-1"), price=p,
                                   fee=D("0"))
                self.assert_rejected_without_mutation(ledger, LedgerError, action)
                self.assertEqual(ledger.valuation().total, D("4000"))

    def test_legal_distribution_day_does_not_override_ex_separation_day(self):
        ledger = portfolio(quantity="80", mark="50")
        self.assert_rejected_without_mutation(
            ledger, LedgerError,
            distribution(when_day="2030-01-02", ex_date="2030-01-03"),
        )

    def test_release_requires_evidence_and_cannot_exceed_locked_quantity(self):
        ledger = portfolio(quantity="80", mark="50")
        ledger.apply(distribution())
        for quantity, ev in (("11", SYNTHETIC),
                             ("10", Evidence(EvidenceStatus.UNCONFIRMED,
                                             "exchange trading began, receipt unknown"))):
            with self.subTest(quantity=quantity, evidence=ev):
                self.assert_rejected_without_mutation(
                    ledger, LedgerError,
                    ReleaseShares(event_id="invalid-release", instrument_id=B,
                                  when=moment("2030-01-03", Phase.BEFORE_OPEN),
                                  evidence=ev, quantity=D(quantity)),
                )
        self.assertEqual(ledger.state.sellable.get(B, D("0")), D("0"))
        self.assertEqual(ledger.valuation().total, D("4000"))

    def test_time_reversal_and_wrong_payment_phase_do_not_change_state(self):
        ledger = ex_dividend_state()
        self.assert_rejected_without_mutation(
            ledger, TimeOrderError,
            SetMark(event_id="past-mark", instrument_id=A,
                    when=moment("2030-01-01", Phase.MARK),
                    evidence=SYNTHETIC, price=price("91")),
        )
        self.assert_rejected_without_mutation(
            ledger, PhaseError,
            PayClaim(event_id="pay-during-trade", claim_id="dividend-cash",
                     when=moment("2030-01-04", Phase.TRADE), evidence=SYNTHETIC),
        )

    def test_batch_with_ambiguous_moments_is_rejected_before_execution(self):
        ledger = portfolio()
        before, journal = ledger.state, ledger.journal
        actions = [
            Split(event_id=event_id, when=moment("2030-01-02", Phase.BEFORE_OPEN),
                  evidence=SYNTHETIC, instrument_id=A, ratio=D("2"))
            for event_id in ("first", "second")
        ]
        with self.assertRaises(TimeOrderError):
            ledger.run(actions)
        self.assertEqual(ledger.state, before)
        self.assertEqual(ledger.journal, journal)
        self.assertEqual(ledger.valuation().total, D("1000"))

    def test_failed_batch_rolls_back_earlier_successful_trade_and_fee(self):
        ledger = portfolio(quantity="0", cash="1000")
        before, journal = ledger.state, ledger.journal
        actions = [
            Trade(event_id="first-buy", when=moment("2030-01-02", Phase.TRADE, 1),
                  evidence=SYNTHETIC, instrument_id=A, quantity=D("1"),
                  price=price("100"), fee=D("1")),
            Trade(event_id="unfunded-buy", when=moment("2030-01-02", Phase.TRADE, 2),
                  evidence=SYNTHETIC, instrument_id=A, quantity=D("20"),
                  price=price("100"), fee=D("1")),
        ]
        with self.assertRaises(InsufficientCash):
            ledger.run(actions)
        self.assertEqual(ledger.state, before)
        self.assertEqual(ledger.journal, journal)
        self.assertEqual(ledger.state.cash, D("1000"))
        self.assertEqual(ledger.state.positions.get(A, D("0")), D("0"))

    def test_state_snapshot_cannot_bypass_accounting(self):
        ledger = portfolio(cash="50")
        external_snapshot = ledger.state
        try:
            external_snapshot.positions.clear()
        except (TypeError, AttributeError):
            # An immutable mapping is also a valid safe snapshot implementation.
            pass
        self.assertEqual(ledger.state.positions[A], D("10"))
        self.assertEqual(ledger.state.cash, D("50"))
        self.assertEqual(ledger.valuation().total, D("1050"))

    def test_trade_journal_preserves_fill_and_fee_separately_from_net_cash(self):
        # 1 share marked 90 + cash 100 = 190. Sell at 100, fee 2 -> cash 198.
        # The +8 change is a +10 fill/mark difference less 2 fee, not a dividend.
        ledger = portfolio(quantity="1", cash="100", mark="90")
        entry = ledger.apply(Trade(
            event_id="auditable-sale", when=moment("2030-01-02", Phase.TRADE),
            evidence=SYNTHETIC, instrument_id=A, quantity=D("-1"),
            price=price("100"), fee=D("2"),
        ))
        self.assertEqual(entry.action.price.value, D("100"))
        self.assertEqual(entry.action.fee, D("2"))
        self.assertEqual(entry.action.quantity, D("-1"))
        self.assertEqual(entry.cash_delta, D("98"))
        self.assertEqual(entry.nav_before.total, D("190"))
        self.assertEqual(entry.nav_after.total, D("198"))
        self.assertEqual(ledger.state.cash, D("198"))
        # Public journal entries are immutable or detached; neither returned
        # object may retroactively rewrite the ledger's execution evidence.
        for exposed_entry in (entry, ledger.journal[0]):
            try:
                exposed_entry.action.fee = D("999")
            except (AttributeError, TypeError):
                pass
            try:
                exposed_entry.action.price.value = D("1")
            except (AttributeError, TypeError):
                pass
        recorded = ledger.journal[0]
        self.assertEqual(recorded.action.fee, D("2"))
        self.assertEqual(recorded.action.price.value, D("100"))
        self.assertEqual(recorded.cash_delta, D("98"))
        self.assertEqual(ledger.state.cash, D("198"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
