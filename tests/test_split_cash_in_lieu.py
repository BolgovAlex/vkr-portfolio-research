from datetime import date
from decimal import Decimal as D, localcontext
import unittest

from integration import corporate_events_i1 as B
from tools.s04_final.terminal import TerminalCashConfirmation, TerminalFractionValuation, TerminalLedger


CUSIP = 'CUSIP.754730109'
OTHER = 'CUSIP.other'
EVIDENCE = B.Evidence(B.EvidenceStatus.SYNTHETIC, 'Контрольная запись')
DAY = date(2025, 7, 1)


def action(cls, day=DAY, phase=B.Phase.BEFORE_OPEN, event_id='event', **fields):
    return cls(event_id=event_id, when=B.Moment(day, phase), evidence=EVIDENCE, **fields)


def book(quantity=3, **kwargs):
    return TerminalLedger([B.Instrument(CUSIP, 'RJF'), B.Instrument(OTHER, 'O')],
                          cash=100, positions={CUSIP: quantity}, **kwargs)


def split(**fields):
    return action(B.Split, instrument_id=CUSIP, ratio=D('1.5'), **fields)


class SplitCashInLieuTests(unittest.TestCase):
    def test_odd_holding_separates_claim_and_payment(self):
        mark = B.Price(D(150), B.PriceBasis.NOMINAL, EVIDENCE)
        ledger = book(marks={CUSIP: mark})
        entry = ledger.apply(split(fraction_claim_id='fraction'))
        state = ledger.state
        self.assertEqual((state.positions[CUSIP], state.sellable[CUSIP], state.cash), (4, 4, 100))
        claim = state.receivables['fraction']
        self.assertEqual((claim.kind, claim.underlying_id, claim.underlying_quantity),
                         (B.SPLIT_CASH_IN_LIEU, CUSIP, D('0.5')))
        self.assertEqual((claim.amount, claim.pay_date, claim.source_event_id, claim.evidence),
                         (None, None, 'event', EVIDENCE))
        self.assertEqual(entry.cash_delta, 0)
        valuation = ledger.valuation(allow_incomplete=True)
        self.assertEqual(valuation.unknown_components, ('claim:fraction',))
        self.assertEqual(valuation.known_subtotal, 500)
        with self.assertRaises(B.IncompleteValuation):
            ledger.valuation()
        before, journal = ledger.state, ledger.journal
        with self.assertRaises(B.UnknownClaimAmount):
            ledger.apply(action(B.PayClaim, phase=B.Phase.PAYMENT, event_id='payment', claim_id='fraction'))
        self.assertEqual((ledger.state, ledger.journal), (before, journal))

        ledger.apply(action(TerminalFractionValuation, date(2025, 7, 2), event_id='value',
                            claim_id='fraction', amount=D('12.50')))
        before, journal = ledger.state, ledger.journal
        with self.assertRaises(B.PaymentNotDue):
            ledger.apply(action(B.PayClaim, date(2025, 7, 2), B.Phase.PAYMENT,
                                'payment', claim_id='fraction'))
        self.assertEqual((ledger.state, ledger.journal), (before, journal))
        self.assertEqual(ledger.state.cash, 100)
        ledger.apply(action(TerminalCashConfirmation, date(2025, 7, 3), event_id='confirm',
                            claim_id='fraction', credited_amount=D('12.50'), credit_date=date(2025, 7, 3)))
        self.assertEqual(ledger.state.cash, 100)
        ledger.apply(action(B.PayClaim, date(2025, 7, 3), B.Phase.PAYMENT,
                            'payment', claim_id='fraction'))
        self.assertEqual(ledger.state.cash, D('112.50'))
        self.assertEqual(ledger.state.positions[CUSIP], 4)
        self.assertNotIn('fraction', ledger.state.receivables)

    def test_projected_pay_date_does_not_confirm_cash_credit(self):
        confirmation_day = date(2025, 7, 2)
        projected_day = date(2025, 7, 3)
        for cls in (B.Ledger, TerminalLedger):
            with self.subTest(ledger=cls.__name__):
                ledger = cls([B.Instrument(CUSIP, 'RJF')], cash=100, positions={CUSIP: 3})
                ledger.apply(split(fraction_claim_id='fraction'))
                before, journal = ledger.state, ledger.journal
                with self.assertRaisesRegex(B.ValidationError, 'requires confirmed cash credit'):
                    ledger.apply(action(B.ConfirmClaim, confirmation_day, event_id='forecast',
                                        claim_id='fraction', amount=D('43.62'), pay_date=projected_day))
                self.assertEqual((ledger.state, ledger.journal), (before, journal))
                with self.assertRaises(B.UnknownClaimAmount):
                    ledger.apply(action(B.PayClaim, projected_day, B.Phase.PAYMENT,
                                        'payment', claim_id='fraction'))
                self.assertEqual((ledger.state, ledger.journal), (before, journal))

    def test_split_credit_date_cannot_precede_recognition(self):
        ledger = book()
        ledger.apply(split(fraction_claim_id='fraction'))
        before, journal = ledger.state, ledger.journal
        with self.assertRaisesRegex(B.TimeOrderError, 'cannot precede'):
            ledger.apply(action(TerminalCashConfirmation, date(2025, 7, 4), event_id='premature',
                                claim_id='fraction', credited_amount=D('43.62'), credit_date=date(2025, 6, 30)))
        self.assertEqual((ledger.state, ledger.journal), (before, journal))
        ledger.apply(action(TerminalCashConfirmation, date(2025, 7, 4), event_id='late_confirmation',
                            claim_id='fraction', credited_amount=D('43.62'), credit_date=date(2025, 7, 2)))
        ledger.apply(action(B.PayClaim, date(2025, 7, 4), B.Phase.PAYMENT, 'payment', claim_id='fraction'))
        self.assertEqual(ledger.state.cash, D('143.62'))

    def test_historical_cash_evidence_must_follow_credit(self):
        split_time = B.Moment(DAY, B.Phase.BEFORE_OPEN)
        credited_day = date(2025, 7, 3)
        confirmation_time = B.Moment(date(2025, 7, 4), B.Phase.BEFORE_OPEN)
        prior_notice = B.Evidence(B.EvidenceStatus.VERIFIED, 'Split terms available before credit', split_time)
        ledger = TerminalLedger([B.Instrument(CUSIP, 'RJF')], cash=100, positions={CUSIP: 3},
                                data_mode=B.DataMode.HISTORICAL, as_of=B.Moment(date(2025, 6, 30), B.Phase.CLOSE))
        ledger.apply(B.Split(event_id='split', when=split_time, evidence=prior_notice,
                             instrument_id=CUSIP, ratio=D('1.5'), trading_effective_date=DAY,
                             fraction_claim_id='fraction'))
        before, journal = ledger.state, ledger.journal
        with self.assertRaisesRegex(B.TimeOrderError, 'evidence predates'):
            ledger.apply(TerminalCashConfirmation(event_id='expected', when=confirmation_time, evidence=prior_notice,
                                                  claim_id='fraction', credited_amount=D('43.62'),
                                                  credit_date=credited_day))
        self.assertEqual((ledger.state, ledger.journal), (before, journal))
        credit_receipt = B.Evidence(B.EvidenceStatus.VERIFIED, 'Actual account posting received after credit',
                                   confirmation_time)
        ledger.apply(TerminalCashConfirmation(event_id='receipt', when=confirmation_time, evidence=credit_receipt,
                                              claim_id='fraction', credited_amount=D('43.62'), credit_date=credited_day))
        ledger.apply(B.PayClaim(event_id='payment', when=B.Moment(confirmation_time.day, B.Phase.PAYMENT),
                                evidence=credit_receipt, claim_id='fraction'))
        self.assertEqual(ledger.state.cash, D('143.62'))

    def test_selling_whole_shares_keeps_fraction_claim_separate(self):
        ledger = book(marks={CUSIP: B.Price(D(150), B.PriceBasis.NOMINAL, EVIDENCE)})
        ledger.apply(split(fraction_claim_id='fraction'))
        ledger.apply(action(TerminalFractionValuation, date(2025, 7, 2), event_id='value',
                            claim_id='fraction', amount=D('12.50')))
        price = B.Price(D(100), B.PriceBasis.NOMINAL, EVIDENCE, executable=True)
        ledger.apply(action(B.Trade, date(2025, 7, 2), phase=B.Phase.TRADE, event_id='sale',
                            instrument_id=CUSIP, quantity=D(-4), price=price))
        self.assertEqual((ledger.state.positions[CUSIP], ledger.state.sellable[CUSIP], ledger.state.cash),
                         (0, 0, 500))
        self.assertEqual(ledger.state.receivables['fraction'].underlying_quantity, D('0.5'))
        self.assertEqual(ledger.state.receivables['fraction'].amount, D('12.50'))

    def test_even_and_zero_holdings_create_no_claim(self):
        for quantity, expected in ((2, 3), (0, 0)):
            with self.subTest(quantity=quantity):
                ledger = book(quantity)
                ledger.apply(split(fraction_claim_id='fraction'))
                self.assertEqual((ledger.state.positions[CUSIP], ledger.state.sellable[CUSIP]), (expected, expected))
                self.assertEqual(ledger.state.cash, 100)
                self.assertFalse(ledger.state.receivables)
                self.assertNotIn('fraction', ledger.state.used_claim_ids)

    def test_legacy_and_other_unit_modes(self):
        ledger = book()
        before = ledger.state
        with self.assertRaises(B.NonIntegralNominalQuantity):
            ledger.apply(split())
        self.assertEqual(ledger.state, before)
        continuous = book(fractional_nominal=True)
        continuous.apply(split())
        self.assertEqual(continuous.state.positions[CUSIP], D('4.5'))
        self.assertFalse(continuous.state.receivables)
        normalized = book(unit_mode=B.UnitMode.NORMALIZED, fractional_nominal=True)
        normalized.apply(split())
        self.assertEqual(normalized.state.positions[CUSIP], 3)
        with localcontext() as context:
            context.prec = 50
            self.assertEqual(normalized.state.unit_scales[CUSIP], D(1) / D('1.5'))
        for kwargs in ({'fractional_nominal': True}, {'unit_mode': B.UnitMode.NORMALIZED}):
            ledger = book(**kwargs)
            before, journal = ledger.state, ledger.journal
            with self.assertRaises(B.UnsupportedConvention):
                ledger.apply(split(fraction_claim_id='fraction'))
            self.assertEqual((ledger.state, ledger.journal), (before, journal))

    def test_locked_deferred_and_duplicate_fail_atomically(self):
        ledger = book(sellable={CUSIP: 2})
        before, journal = ledger.state, ledger.journal
        with self.assertRaises(B.UnavailableSale):
            ledger.apply(split(fraction_claim_id='fraction'))
        self.assertEqual((ledger.state, ledger.journal), (before, journal))

        ledger = book()
        ledger.apply(action(B.SpinOff, event_id='distribution', parent_id=CUSIP, child_id=OTHER,
                            ratio=D(1), ex_date=DAY, legal_distribution_date=date(2025, 7, 10)))
        before, journal = ledger.state, ledger.journal
        with self.assertRaises(B.UnavailableSale):
            ledger.apply(action(B.Split, date(2025, 7, 2), event_id='split', instrument_id=OTHER,
                                ratio=D('1.5'), fraction_claim_id='fraction'))
        self.assertEqual((ledger.state, ledger.journal), (before, journal))

        ledger = book()
        ledger.apply(action(B.DividendEntitlement, event_id='dividend', instrument_id=CUSIP,
                            amount_per_nominal_share=D(1), pay_date=date(2025, 7, 3), claim_id='fraction'))
        before, journal = ledger.state, ledger.journal
        with self.assertRaises(B.ValidationError):
            ledger.apply(action(B.Split, date(2025, 7, 2), event_id='split', instrument_id=CUSIP,
                                ratio=D('1.5'), fraction_claim_id='fraction'))
        self.assertEqual((ledger.state, ledger.journal), (before, journal))
        for invalid in ('', ' ', 0):
            ledger = book(0)
            before, journal = ledger.state, ledger.journal
            with self.assertRaises(B.ValidationError):
                ledger.apply(split(fraction_claim_id=invalid))
            self.assertEqual((ledger.state, ledger.journal), (before, journal))


if __name__ == '__main__':
    unittest.main()
