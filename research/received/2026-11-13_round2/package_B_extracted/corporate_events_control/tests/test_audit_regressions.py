"""Independent adversarial audit tests; all economic inputs are synthetic.

These cases were designed from accounting identities and holder entitlement
rules, separately from the original expected-value JSON and its eight tests.
Historical-mode tests exercise metadata only; they contain no real quotes.
"""
from __future__ import annotations

import unittest

from corporate_events import (
    D, ConfirmClaim, DataMode, DividendEntitlement, Evidence, EvidenceStatus,
    IncompleteValuation, Instrument, Ledger, LedgerError, Moment, Phase,
    Price, PriceBasis, PriceBasisError, SetMark, SpinOff, Split, Trade, UnconfirmedData,
)


E = Evidence(EvidenceStatus.SYNTHETIC, "Independent audit: synthetic values only")
A, B = "audit:parent:permanent", "audit:child:permanent"


def m(day, phase, sequence=0):
    return Moment(day, phase, sequence)


def p(value, *, rights=False, observed_at=None, evidence=E):
    return Price(value, PriceBasis.NOMINAL, evidence,
                 includes_rights=rights, executable=True, observed_at=observed_at)


def portfolio(q="10", cash="0", mark="100"):
    return Ledger([Instrument(A, "OLD"), Instrument(B, "NEW")],
                  cash=cash, positions={A: q}, marks={A: p(mark)},
                  selection_universe={A})


def dividend(day="2030-01-02", event_id="dividend-1", amount="10", claim="cash-1"):
    return DividendEntitlement(
        event_id=event_id, when=m(day, Phase.BEFORE_OPEN), evidence=E,
        instrument_id=A, amount_per_nominal_share=amount,
        pay_date="2030-01-10", claim_id=claim,
    )


def spinoff(day="2030-01-04"):
    return SpinOff(
        event_id="distribution", when=m(day, Phase.BEFORE_OPEN), evidence=E,
        parent_id=A, child_id=B, ratio="0.125", ex_date=day,
        legal_distribution_date="2030-01-03", parent_ex_price=p("45"),
        child_price=p("40"), delivered=False,
    )


class IndependentAuditRegressions(unittest.TestCase):
    def rejected(self, instance, action, exception=LedgerError):
        state, journal = instance.state, instance.journal
        with self.assertRaises(exception):
            instance.apply(action)
        self.assertEqual(instance.state, state)
        self.assertEqual(instance.journal, journal)

    def test_unknown_fraction_blocks_default_nav_and_trade_until_confirmed(self):
        instance = portfolio(q="100", cash="100", mark="50")
        instance.apply(spinoff())
        with self.assertRaises(IncompleteValuation):
            instance.valuation()
        diagnostic = instance.valuation(allow_incomplete=True)
        self.assertIsNone(diagnostic.total)
        self.assertEqual(diagnostic.known_subtotal, D("5080"))
        self.rejected(instance, Trade(
            event_id="buy-too-early", when=m("2030-01-04", Phase.TRADE),
            evidence=E, instrument_id=A, quantity="1", price=p("45"),
        ), IncompleteValuation)
        # A separate external confirmation, not child_price times the fraction.
        instance.apply(ConfirmClaim(
            event_id="confirm-cash", when=m("2030-01-05", Phase.BEFORE_OPEN),
            evidence=E, claim_id="distribution:cash_in_lieu", amount="20",
            pay_date="2030-01-10",
        ))
        self.assertEqual(instance.valuation().total, D("5100"))
        instance.apply(Trade(
            event_id="buy-with-known-capital", when=m("2030-01-05", Phase.TRADE),
            evidence=E, instrument_id=A, quantity="1", price=p("45"),
        ))
        self.assertEqual(instance.state.cash, D("55"))
        self.assertEqual(instance.state.positions[A], D("101"))
        self.assertEqual(instance.valuation().total, D("5100"))

    def test_detached_dividend_rejects_cum_dividend_mark(self):
        instance = portfolio()
        instance.apply(dividend())
        self.rejected(instance, SetMark(
            event_id="reintroduce-cum", when=m("2030-01-02", Phase.MARK),
            evidence=E, instrument_id=A, price=p("100", rights=True),
        ), PriceBasisError)
        self.assertEqual(instance.state.receivables["cash-1"].amount, D("100"))
        with self.assertRaises(IncompleteValuation):
            instance.valuation()

    def test_ex_buyer_cannot_inherit_stale_cum_mark_even_when_initially_unheld(self):
        instance = portfolio(q="0", cash="100")
        instance.apply(dividend())
        self.assertNotIn(A, instance.state.marks)
        self.assertEqual(instance.state.receivables["cash-1"].amount, D("0"))
        self.rejected(instance, Trade(
            event_id="buy-without-ex-mark", when=m("2030-01-02", Phase.TRADE),
            evidence=E, instrument_id=A, quantity="1", price=p("90"),
        ), IncompleteValuation)
        instance.apply(SetMark(
            event_id="actual-ex-mark", when=m("2030-01-02", Phase.MARK),
            evidence=E, instrument_id=A, price=p("90"),
        ))
        instance.apply(Trade(
            event_id="buy-at-ex", when=m("2030-01-02", Phase.TRADE),
            evidence=E, instrument_id=A, quantity="1", price=p("90"),
        ))
        self.assertEqual(instance.state.cash, D("10"))
        self.assertEqual(instance.valuation().total, D("100"))

    def test_old_nominal_price_cannot_revalue_post_split_shares(self):
        previous = m("2030-01-01", Phase.MARK)
        historical = Evidence(EvidenceStatus.VERIFIED,
                              "Synthetic fixture testing historical metadata", previous)
        old_price = p("100", evidence=historical, observed_at=previous)
        instance = Ledger([Instrument(A, "A")], cash="0", positions={A: "10"},
                          marks={A: old_price}, data_mode=DataMode.HISTORICAL,
                          as_of=m("2030-01-01", Phase.PAYMENT))
        instance.apply(Split(
            event_id="split-2", when=m("2030-01-02", Phase.BEFORE_OPEN),
            evidence=historical, instrument_id=A, ratio="2",
            trading_effective_date="2030-01-02",
        ))
        self.assertEqual(instance.state.positions[A], D("20"))
        self.assertEqual(instance.state.marks[A].value, D("50"))
        self.assertFalse(instance.state.marks[A].executable)
        with self.assertRaises(IncompleteValuation):
            instance.valuation()
        self.rejected(instance, SetMark(
            event_id="old-price", when=m("2030-01-02", Phase.MARK),
            evidence=historical, instrument_id=A, price=old_price,
        ))
        fresh_moment = m("2030-01-02", Phase.MARK)
        fresh_evidence = Evidence(EvidenceStatus.VERIFIED,
                                  "Synthetic post-split price fixture", fresh_moment)
        instance.apply(SetMark(
            event_id="fresh-price", when=fresh_moment, evidence=fresh_evidence,
            instrument_id=A, price=p("50", evidence=fresh_evidence, observed_at=fresh_moment),
        ))
        self.assertEqual(instance.valuation().total, D("1000"))

    def test_dividend_buyer_before_ex_gets_claim_and_seller_on_ex_retains_it(self):
        instance = portfolio(q="0", cash="1000")
        instance.apply(Trade(
            event_id="buy-before-ex", when=m("2030-01-01", Phase.TRADE),
            evidence=E, instrument_id=A, quantity="10", price=p("100"),
        ))
        instance.apply(dividend())
        instance.apply(SetMark(event_id="ex-mark", when=m("2030-01-02", Phase.MARK),
                               evidence=E, instrument_id=A, price=p("90")))
        instance.apply(Trade(
            event_id="sell-on-ex", when=m("2030-01-02", Phase.TRADE),
            evidence=E, instrument_id=A, quantity="-10", price=p("90"),
        ))
        self.assertEqual(instance.state.positions[A], D("0"))
        self.assertEqual(instance.state.cash, D("900"))
        self.assertEqual(instance.state.receivables["cash-1"].amount, D("100"))
        self.assertEqual(instance.valuation().total, D("1000"))

    def test_dividend_seller_before_ex_and_buyer_on_ex_do_not_get_claim(self):
        instance = portfolio()
        instance.apply(Trade(
            event_id="sell-before-ex", when=m("2030-01-01", Phase.TRADE),
            evidence=E, instrument_id=A, quantity="-10", price=p("100"),
        ))
        instance.apply(dividend())
        instance.apply(SetMark(event_id="ex-mark", when=m("2030-01-02", Phase.MARK),
                               evidence=E, instrument_id=A, price=p("90")))
        instance.apply(Trade(
            event_id="buy-on-ex", when=m("2030-01-02", Phase.TRADE),
            evidence=E, instrument_id=A, quantity="10", price=p("90"),
        ))
        self.assertEqual(instance.state.positions[A], D("10"))
        self.assertEqual(instance.state.cash, D("100"))
        self.assertEqual(instance.state.receivables["cash-1"].amount, D("0"))
        self.assertEqual(instance.valuation().total, D("1000"))

    def test_distribution_regular_way_buyer_after_legal_date_gets_child_on_ex(self):
        instance = portfolio(q="0", cash="4000", mark="50")
        # This trade is on the legal distribution day but before ex separation.
        instance.apply(Trade(
            event_id="buy-cum-right", when=m("2030-01-03", Phase.TRADE),
            evidence=E, instrument_id=A, quantity="80", price=p("50"),
        ))
        instance.apply(spinoff())
        instance.apply(Trade(
            event_id="sell-parent-ex", when=m("2030-01-04", Phase.TRADE),
            evidence=E, instrument_id=A, quantity="-80", price=p("45"),
        ))
        self.assertEqual(instance.state.positions[A], D("0"))
        self.assertEqual(instance.state.positions[B], D("10"))
        self.assertEqual(instance.state.sellable[B], D("0"))
        self.assertEqual(instance.state.cash, D("3600"))
        self.assertEqual(instance.valuation().total, D("4000"))

    def test_distribution_seller_before_ex_and_buyer_on_ex_do_not_get_child(self):
        instance = portfolio(q="80", mark="50")
        instance.apply(Trade(
            event_id="sell-cum-right", when=m("2030-01-03", Phase.TRADE),
            evidence=E, instrument_id=A, quantity="-80", price=p("50"),
        ))
        instance.apply(spinoff())
        instance.apply(Trade(
            event_id="buy-parent-ex", when=m("2030-01-04", Phase.TRADE),
            evidence=E, instrument_id=A, quantity="80", price=p("45"),
        ))
        self.assertEqual(instance.state.positions[A], D("80"))
        self.assertEqual(instance.state.positions.get(B, D("0")), D("0"))
        self.assertEqual(instance.state.cash, D("400"))
        self.assertEqual(instance.valuation().total, D("4000"))

    def test_plain_price_is_not_executable_without_explicit_confirmation(self):
        instance = portfolio()
        plain = Price("100", PriceBasis.NOMINAL, E)
        self.assertFalse(plain.executable)
        self.rejected(instance, Trade(
            event_id="unconfirmed-execution", when=m("2030-01-02", Phase.TRADE),
            evidence=E, instrument_id=A, quantity="-1", price=plain,
        ), PriceBasisError)

    def test_future_named_dividend_right_is_allowed_until_its_own_ex_date(self):
        instance = portfolio()
        instance.apply(dividend())
        future_cum = Price(
            "90", PriceBasis.NOMINAL, E, includes_rights=True,
            included_event_ids=frozenset({"dividend-2"}),
        )
        instance.apply(SetMark(
            event_id="future-right-price", when=m("2030-01-02", Phase.MARK),
            evidence=E, instrument_id=A, price=future_cum,
        ))
        self.assertEqual(instance.valuation().total, D("1000"))
        instance.apply(dividend(day="2030-01-03", event_id="dividend-2", amount="5", claim="cash-2"))
        self.rejected(instance, SetMark(
            event_id="now-detached-right-price", when=m("2030-01-03", Phase.MARK),
            evidence=E, instrument_id=A, price=future_cum,
        ), PriceBasisError)
        instance.apply(SetMark(
            event_id="second-ex-price", when=m("2030-01-03", Phase.MARK),
            evidence=E, instrument_id=A, price=p("85"),
        ))
        self.assertEqual(instance.state.receivables["cash-1"].amount, D("100"))
        self.assertEqual(instance.state.receivables["cash-2"].amount, D("50"))
        self.assertEqual(instance.valuation().total, D("1000"))

    def test_unsupported_when_issued_trade_cannot_use_regular_way_accounting(self):
        instance = portfolio()
        self.rejected(instance, Trade(
            event_id="when-issued-order", when=m("2030-01-02", Phase.TRADE),
            evidence=E, instrument_id=A, quantity="-1", price=p("100"),
            trading_regime="when_issued",
        ))

    def test_batch_cannot_report_success_with_unknown_final_capital(self):
        instance = portfolio(cash="100")
        state, journal = instance.state, instance.journal
        with self.assertRaises(IncompleteValuation):
            instance.run([dividend()])
        self.assertEqual(instance.state, state)
        self.assertEqual(instance.journal, journal)
        entries = instance.run([
            dividend(),
            SetMark(event_id="ex-price", when=m("2030-01-02", Phase.MARK),
                    evidence=E, instrument_id=A, price=p("90")),
        ])
        self.assertEqual(len(entries), 2)
        self.assertEqual(instance.valuation().total, D("1100"))

    def test_explicit_incomplete_batch_is_diagnostic_and_still_cannot_trade(self):
        instance = portfolio(cash="100")
        entries = instance.run([dividend()], allow_incomplete_end=True)
        self.assertEqual(len(entries), 1)
        self.assertEqual(instance.state.receivables["cash-1"].amount, D("100"))
        with self.assertRaises(IncompleteValuation):
            instance.valuation()
        self.rejected(instance, Trade(
            event_id="trade-in-diagnostic-state", when=m("2030-01-02", Phase.TRADE),
            evidence=E, instrument_id=A, quantity="1", price=p("90"),
        ), IncompleteValuation)

    def test_multiday_batch_cannot_hide_a_missing_intermediate_valuation(self):
        instance = portfolio(cash="100")
        state, journal = instance.state, instance.journal
        with self.assertRaises(LedgerError):
            instance.run([
                Trade(event_id="day-two-sale", when=m("2030-01-02", Phase.TRADE),
                      evidence=E, instrument_id=A, quantity="-1", price=p("100"), fee="1"),
                SetMark(event_id="day-three-price", when=m("2030-01-03", Phase.MARK),
                        evidence=E, instrument_id=A, price=p("95")),
            ])
        self.assertEqual(instance.state, state)
        self.assertEqual(instance.journal, journal)

    def test_historical_stale_mark_blocks_nav_and_trade_until_current_mark(self):
        previous = m("2030-01-01", Phase.MARK)
        old_evidence = Evidence(EvidenceStatus.VERIFIED,
                                "Synthetic prior-day quote fixture", previous)
        instance = Ledger(
            [Instrument(A, "A"), Instrument(B, "B")], cash="100", positions={A: "10"},
            marks={A: p("100", evidence=old_evidence, observed_at=previous)},
            data_mode=DataMode.HISTORICAL, as_of=m("2030-01-01", Phase.PAYMENT),
        )
        today = m("2030-01-02", Phase.MARK)
        current_evidence = Evidence(EvidenceStatus.VERIFIED,
                                    "Synthetic current-day quote fixture", today)
        instance.apply(SetMark(
            event_id="unheld-current-quote", when=today, evidence=current_evidence,
            instrument_id=B, price=p("50", evidence=current_evidence, observed_at=today),
        ))
        with self.assertRaises(IncompleteValuation):
            instance.valuation()
        self.assertIn("stale_mark:" + A, instance.valuation(allow_incomplete=True).unknown_components)
        self.rejected(instance, Trade(
            event_id="sell-with-stale-capital", when=m("2030-01-02", Phase.TRADE),
            evidence=current_evidence, instrument_id=A, quantity="-1",
            price=p("101", evidence=current_evidence, observed_at=today), fee="1",
        ), IncompleteValuation)
        instance.apply(SetMark(
            event_id="held-current-quote", when=m("2030-01-02", Phase.MARK, 1),
            evidence=current_evidence, instrument_id=A,
            price=p("101", evidence=current_evidence, observed_at=today),
        ))
        self.assertEqual(instance.valuation().total, D("1110"))
        instance.apply(Trade(
            event_id="sell-with-current-capital", when=m("2030-01-02", Phase.TRADE),
            evidence=current_evidence, instrument_id=A, quantity="-1",
            price=p("101", evidence=current_evidence, observed_at=today), fee="1",
        ))
        self.assertEqual(instance.state.cash, D("200"))
        self.assertEqual(instance.valuation().total, D("1109"))

    def test_historical_event_requires_matching_explicit_effective_date(self):
        previous = m("2030-01-01", Phase.MARK)
        historical = Evidence(EvidenceStatus.VERIFIED,
                              "Synthetic event metadata fixture", previous)
        instance = Ledger(
            [Instrument(A, "A")], cash="0", positions={A: "10"},
            marks={A: p("100", evidence=historical, observed_at=previous)},
            data_mode=DataMode.HISTORICAL, as_of=m("2030-01-01", Phase.PAYMENT),
        )
        for effective_date in (None, "2030-01-03"):
            with self.subTest(event="split", effective_date=effective_date):
                self.rejected(instance, Split(
                    event_id="split", when=m("2030-01-02", Phase.BEFORE_OPEN),
                    evidence=historical, instrument_id=A, ratio="2",
                    trading_effective_date=effective_date,
                ))
            with self.subTest(event="dividend", effective_date=effective_date):
                self.rejected(instance, DividendEntitlement(
                    event_id="dividend", when=m("2030-01-02", Phase.BEFORE_OPEN),
                    evidence=historical, instrument_id=A, amount_per_nominal_share="10",
                    claim_id="dividend-claim", pay_date="2030-01-10", ex_date=effective_date,
                ))

    def test_verified_but_approximate_ratio_cannot_create_exact_child_and_fraction(self):
        previous = m("2030-01-01", Phase.MARK)
        verified = Evidence(EvidenceStatus.VERIFIED,
                            "Synthetic verified source explicitly labels ratio approximate", previous)
        instance = Ledger(
            [Instrument(A, "A"), Instrument(B, "B")], cash="0", positions={A: "100"},
            marks={A: p("50", evidence=verified, observed_at=previous)},
            data_mode=DataMode.HISTORICAL, as_of=m("2030-01-01", Phase.PAYMENT),
        )
        self.rejected(instance, SpinOff(
            event_id="approximate-distribution", when=m("2030-01-02", Phase.BEFORE_OPEN),
            evidence=verified, parent_id=A, child_id=B, ratio="0.124079",
            ratio_precision="approximate", ex_date="2030-01-02",
            legal_distribution_date="2030-01-01", parent_ex_price=None,
        ), UnconfirmedData)
        self.assertEqual(instance.state.positions[A], D("100"))
        self.assertEqual(instance.state.positions.get(B, D("0")), D("0"))
        self.assertEqual(instance.state.receivables, {})


if __name__ == "__main__":
    unittest.main()
