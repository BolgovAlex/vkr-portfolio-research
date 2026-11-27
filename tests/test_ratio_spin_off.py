from datetime import date
from decimal import Decimal as D, ROUND_FLOOR, localcontext
from fractions import Fraction
import unittest

from integration import corporate_events_i1 as ledger
from tools.data_foundation.s04_r5_replay import FractionMarkLedger
from tools.s04_final.terminal import (
    FractionRounding, TerminalCashConfirmation, TerminalFractionValuation, TerminalLedger,
)


def post(book, action, day, event_id, **values):
    when = ledger.Moment(day, ledger.Phase.BEFORE_OPEN)
    evidence = ledger.Evidence(ledger.EvidenceStatus.SYNTHETIC, "Контрольная запись")
    book.apply(action(event_id=event_id, when=when, evidence=evidence, **values))


def fund(quantity):
    return TerminalLedger([ledger.Instrument('FTV', 'FTV'), ledger.Instrument('RAL', 'RAL')],
                          positions={'FTV': quantity}, cash=0)


def spin_off(book, day, **values):
    post(book, ledger.SpinOff, day, 'ralliant', parent_id='FTV', child_id='RAL',
         ratio=Fraction(1, 3), ex_date=day, delivered=False, **values)


class RationalSpinOffTests(unittest.TestCase):
    def test_exact_one_third_does_not_round_down_whole_share(self):
        book = fund(3)
        spin_off(book, date(2025, 6, 30))
        self.assertEqual(book.state.positions['RAL'], 1)
        self.assertEqual(book.state.sellable['RAL'], 0)
        self.assertFalse(book.state.receivables)

    def test_fraction_stays_exact_until_a_currency_rounding_rule_is_applied(self):
        for rule, expected in ((FractionRounding.DOWN_CENT, D('0.66')),
                               (FractionRounding.NEAREST_CENT, D('0.67'))):
            with self.subTest(rule=rule):
                book = fund(5)
                spin_off(book, date(2025, 6, 30))
                key = 'ralliant:cash_in_lieu'
                claim = book.state.receivables[key]
                self.assertIsNone(claim.amount)
                self.assertEqual(claim.underlying_quantity, Fraction(2, 3))
                post(book, TerminalFractionValuation, date(2025, 7, 1), 'fraction-value', claim_id=key,
                     cash_per_share=D(1), rounding=rule)
                self.assertEqual(book.state.receivables[key].amount, expected)
                self.assertEqual(book.state.cash, 0)

    def test_terminal_credit_cannot_bypass_the_distribution_floor(self):
        book = fund(5)
        legal = date(2025, 7, 3)
        spin_off(book, date(2025, 6, 30), legal_distribution_date=legal)
        initial = book.state
        key = 'ralliant:cash_in_lieu'
        with self.assertRaises(ledger.PaymentNotDue):
            post(book, TerminalCashConfirmation, date(2025, 7, 2), 'premature-cash', claim_id=key,
                 credited_amount=D('0.67'), credit_date=date(2025, 7, 2))
        self.assertEqual(book.state, initial)
        post(book, TerminalCashConfirmation, legal, 'credit-confirmed', claim_id=key,
             credited_amount=D('0.67'), credit_date=legal)
        self.assertEqual(book.state.cash, 0)
        self.assertFalse(book.state.deferred_share_delivery)

    def test_indicative_fraction_mark_keeps_cash_locked(self):
        book = FractionMarkLedger([ledger.Instrument('FTV', 'FTV'), ledger.Instrument('RAL', 'RAL')],
                                  positions={'FTV': 5}, cash=0)
        day = date(2025, 6, 30)
        spin_off(book, day)
        moment = ledger.Moment(day, ledger.Phase.CLOSE)
        evidence = ledger.Evidence(ledger.EvidenceStatus.SYNTHETIC, 'Контрольная отметка')
        quote = ledger.Price(D(1), ledger.PriceBasis.NOMINAL, evidence, observed_at=moment)
        entry = book.apply(ledger.SetMark(event_id='ral-close', when=moment, evidence=evidence,
                                         instrument_id='RAL', price=quote))
        with localcontext() as context:
            context.prec = 18
            context.rounding = ROUND_FLOOR
            observed = book.valuation(allow_incomplete=True)
        self.assertEqual(observed, entry.nav_after)
        self.assertEqual(observed.known_subtotal, D('1.' + '6' * 48 + '7'))
        self.assertIsNone(book.state.receivables['ralliant:cash_in_lieu'].amount)
        self.assertEqual(book.state.cash, 0)
