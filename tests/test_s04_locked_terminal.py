"""Regression checks for cash conversion of a locked economic shareholding."""

from datetime import date
from decimal import Decimal
import unittest

from integration import corporate_events_i1 as ledger
from tools.s04_final.terminal import TerminalCashConfirmation, TerminalConversion, TerminalLedger


class LockedTerminalTests(unittest.TestCase):
    def setUp(self):
        self.book = TerminalLedger([ledger.Instrument('APD', 'APD'), ledger.Instrument('VSM', 'VSM')],
                                   cash='100', positions={'APD': '16'}, data_mode=ledger.DataMode.SYNTHETIC)
        self.evidence = ledger.Evidence(ledger.EvidenceStatus.SYNTHETIC, 'dated scenario')
        spin = date(2016, 10, 3)
        self.book.apply(ledger.SpinOff(event_id='spin', when=ledger.Moment(spin, ledger.Phase.BEFORE_OPEN),
                        evidence=self.evidence, parent_id='APD', child_id='VSM', ratio=Decimal('0.5'), ex_date=spin))
        self.effective = date(2019, 10, 7)

    def conversion(self, **terms):
        return TerminalConversion(event_id='merge', when=ledger.Moment(self.effective, ledger.Phase.BEFORE_OPEN),
                                  evidence=self.evidence, old_id='VSM', effective_date=self.effective, **terms)

    def test_unknown_locked_conversion_requires_explicit_cash_only_terms(self):
        state = self.book.state
        with self.assertRaises(ledger.UnsupportedConvention):
            self.book.apply(self.conversion(cash_per_old_share=Decimal('53')))
        with self.assertRaises(ledger.UnsupportedConvention):
            self.book.apply(self.conversion(allow_locked_cash_only=True, successor_id='APD',
                                            successor_ratio=Decimal('1'), cash_per_old_share=Decimal('53')))
        self.assertEqual(self.book.state, state)

    def test_verified_cash_right_replaces_old_position_without_early_credit(self):
        event = self.conversion(allow_locked_cash_only=True, cash_per_old_share=Decimal('53'))
        self.book.apply(event)
        self.assertTrue(self.book.canceled('VSM'))
        self.assertNotIn('VSM', self.book.state.positions)
        self.assertEqual(self.book.state.cash, 100)
        claim = 'merge:merger_cash'
        self.assertEqual(self.book.state.receivables[claim].amount, 424)
        with self.assertRaises(ledger.PaymentNotDue):
            self.book.apply(ledger.PayClaim(event_id='pay', when=ledger.Moment(self.effective, ledger.Phase.PAYMENT),
                            evidence=self.evidence, claim_id=claim))
        expected_day = date(2019, 10, 9)
        self.book.apply(TerminalCashConfirmation(event_id='credit', evidence=self.evidence,
                        when=ledger.Moment(expected_day, ledger.Phase.BEFORE_OPEN), claim_id=claim,
                        credited_amount=Decimal('424'), credit_date=expected_day))
        self.assertEqual(self.book.state.cash, 100)
        self.book.apply(ledger.PayClaim(event_id='pay', when=ledger.Moment(expected_day, ledger.Phase.PAYMENT),
                        evidence=self.evidence, claim_id=claim))
        self.assertEqual(self.book.state.cash, 524)
        self.assertFalse(self.book.state.receivables)
