from datetime import date
from decimal import Decimal as D
import unittest

from integration import corporate_events_i1 as ledger


EFFECTIVE = date(2025, 7, 17)
NEXT = date(2025, 7, 18)
LATER = date(2025, 7, 21)
OLD = 'CUSIP.03662Q105'
NEW = 'CUSIP.871607107'


def evidence(when, status=ledger.EvidenceStatus.VERIFIED):
    return ledger.Evidence(status, 'Контрольная запись', when)


def make_book():
    return ledger.Ledger(
        [ledger.Instrument(OLD, 'ANSS'), ledger.Instrument(NEW, 'SNPS')],
        cash=100, positions={OLD: 100, NEW: 2},
        as_of=ledger.Moment(date(2025, 7, 16), ledger.Phase.CLOSE),
        data_mode=ledger.DataMode.HISTORICAL,
    )


def merger(*, ratio='0.3399', cash='199.91', successor=NEW, known=None):
    when = ledger.Moment(EFFECTIVE, ledger.Phase.CLOSE)
    return ledger.MandatoryMerger(
        event_id='merger', when=when, evidence=evidence(known or when),
        effective_date=EFFECTIVE, predecessor_id=OLD, successor_id=successor,
        successor_ratio=D(ratio), cash_per_old_share=D(cash),
    )


class MandatoryMergerTests(unittest.TestCase):
    def test_mixed_terms_lock_new_shares_and_leave_claims(self):
        book = make_book()
        journal = book.apply(merger())
        state = book.state
        self.assertEqual(state.positions, {NEW: D(35)})
        self.assertEqual(state.sellable, {NEW: D(2)})
        self.assertEqual(state.cash, 100)
        self.assertEqual(state.retired_instruments, {OLD})
        self.assertEqual(state.receivables['merger:cash'].amount, D('19991'))
        self.assertIsNone(state.receivables['merger:cash'].pay_date)
        self.assertEqual(state.receivables['merger:cash_in_lieu'].underlying_quantity, D('0.99'))
        self.assertIsNone(state.receivables['merger:cash_in_lieu'].amount)
        self.assertIn('retired', {p.account for p in journal.postings})
        with self.assertRaises(ledger.IncompleteValuation):
            book.valuation()
        with self.assertRaises(ledger.DuplicateEvent):
            book.apply(merger())

    def test_cash_only_requires_confirmation_and_payment_separately(self):
        book = make_book()
        book.apply(merger(ratio='0', cash='40', successor=None))
        self.assertNotIn(OLD, book.state.positions)
        self.assertEqual(book.state.positions, {NEW: D(2)})
        self.assertEqual(set(book.state.receivables), {'merger:cash'})

        payment = ledger.Moment(NEXT, ledger.Phase.PAYMENT)
        action = ledger.PayClaim(event_id='payment', when=payment, evidence=evidence(payment),
                                 claim_id='merger:cash')
        before = book.state
        with self.assertRaises(ledger.PaymentNotDue):
            book.apply(action)
        self.assertEqual(book.state, before)

        confirm = ledger.Moment(NEXT, ledger.Phase.BEFORE_OPEN)
        book.apply(ledger.ConfirmClaim(event_id='clearing-confirmed', when=confirm,
                                      evidence=evidence(confirm), claim_id='merger:cash',
                                      amount=D(4000), pay_date=LATER))
        self.assertEqual(book.state.cash, 100)
        with self.assertRaises(ledger.PaymentNotDue):
            book.apply(action)

        later = ledger.Moment(LATER, ledger.Phase.PAYMENT)
        final = ledger.PayClaim(event_id='payment', when=later, evidence=evidence(later),
                                claim_id='merger:cash')
        book.apply(final)
        self.assertEqual(book.state.cash, D(4100))
        self.assertFalse(book.state.receivables)
        with self.assertRaises(ledger.DuplicateEvent):
            book.apply(final)

    def test_fraction_amount_can_be_confirmed_without_cash_access(self):
        book = make_book()
        book.apply(merger())
        confirm = ledger.Moment(NEXT, ledger.Phase.BEFORE_OPEN)
        book.apply(ledger.ConfirmClaim(event_id='fraction-form', when=confirm,
                                      evidence=evidence(confirm), claim_id='merger:cash_in_lieu',
                                      amount=D('565.49'), pay_date=None))
        self.assertEqual(book.state.cash, 100)
        payment = ledger.Moment(NEXT, ledger.Phase.PAYMENT)
        with self.assertRaises(ledger.PaymentNotDue):
            book.apply(ledger.PayClaim(event_id='payment', when=payment, evidence=evidence(payment),
                                       claim_id='merger:cash_in_lieu'))
        release = ledger.Moment(LATER, ledger.Phase.BEFORE_OPEN)
        with self.assertRaises(ledger.UnconfirmedData):
            book.apply(ledger.ReleaseShares(event_id='released', when=release,
                                             evidence=evidence(release, ledger.EvidenceStatus.UNCONFIRMED),
                                             instrument_id=NEW, quantity=D(33)))
        book.apply(ledger.ReleaseShares(event_id='released', when=release, evidence=evidence(release),
                                         instrument_id=NEW, quantity=D(33)))
        self.assertEqual(book.state.sellable, {NEW: D(35)})

    def test_preserve_previous_dividend_and_rollback_on_duplicate_claim_id(self):
        book = make_book()
        when = ledger.Moment(EFFECTIVE, ledger.Phase.BEFORE_OPEN)
        book.apply(ledger.DividendEntitlement(
            event_id='old-dividend', when=when, evidence=evidence(when),
            instrument_id=OLD, amount_per_nominal_share=D(1), pay_date=NEXT,
            claim_id='merger:cash_in_lieu', ex_date=EFFECTIVE,
        ))
        before = book.state
        journal_before = book.journal
        with self.assertRaises(ledger.ValidationError):
            book.apply(merger())
        self.assertEqual(book.state, before)
        self.assertEqual(book.journal, journal_before)

        book.apply(merger(ratio='0', cash='40', successor=None))
        self.assertEqual(book.state.receivables['merger:cash_in_lieu'].kind, 'cash_dividend')
        payment = ledger.Moment(NEXT, ledger.Phase.PAYMENT)
        book.apply(ledger.PayClaim(event_id='dividend-paid', when=payment, evidence=evidence(payment),
                                   claim_id='merger:cash_in_lieu'))
        self.assertEqual(book.state.cash, D(200))
        self.assertEqual(set(book.state.receivables), {'merger:cash'})

    def test_future_evidence_and_retired_ticker_fail_without_mutation(self):
        book = make_book()
        before = book.state
        with self.assertRaises(ledger.UnconfirmedData):
            book.apply(merger(known=ledger.Moment(NEXT, ledger.Phase.BEFORE_OPEN)))
        self.assertEqual(book.state, before)

        book.apply(merger())
        before = book.state
        when = ledger.Moment(NEXT, ledger.Phase.OPEN)
        price = ledger.Price(D(5), ledger.PriceBasis.NOMINAL, evidence(when), observed_at=when)
        with self.assertRaises(ledger.ValidationError):
            book.apply(ledger.SetMark(event_id='stale-feed', when=when, evidence=evidence(when),
                                      instrument_id=OLD, price=price))
        self.assertEqual(book.state, before)


if __name__ == '__main__':
    unittest.main()
