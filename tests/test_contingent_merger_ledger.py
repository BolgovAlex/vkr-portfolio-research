from datetime import date
from decimal import Decimal as D
import unittest

from integration import corporate_events_i1 as base
from integration.contingent_merger_ledger import ContingentMergerLedger, ContingentSettlementEvidence


WBA = 'CUSIP.931427108'
ABMD = 'CUSIP.003654100'
BEFORE = date(2025, 8, 27)
MERGER = date(2025, 8, 28)
NEXT = date(2025, 8, 29)
LATER = date(2025, 9, 2)


def action(kind, day, phase, event_id, *, seq=0, final=None, **terms):
    when = base.Moment(day, phase, seq)
    source = (base.Evidence(base.EvidenceStatus.VERIFIED, 'Фикстура учета', when) if final is None else
              ContingentSettlementEvidence(base.EvidenceStatus.VERIFIED, 'Фикстура учета', when,
                                           all_payments_resolved=final))
    return kind(event_id=event_id, when=when, evidence=source, **terms)


def conversion(instrument=WBA, cash='11.45', day=MERGER):
    return action(base.MandatoryMerger, day, base.Phase.CLOSE, 'merger',
                  predecessor_id=instrument, effective_date=day, cash_per_old_share=D(cash))


def book_for(instrument=WBA, *, cap='3', quantity=100, before=BEFORE):
    return ContingentMergerLedger([base.Instrument(instrument, instrument)],
                                  cash=0, positions={instrument: quantity},
                                  as_of=base.Moment(before, base.Phase.CLOSE),
                                  data_mode=base.DataMode.HISTORICAL,
                                  contingent_cash_caps={instrument: D(cap)})


class ContingentMergerTests(unittest.TestCase):
    def test_fixed_and_contingent_are_distinct_and_strict_replay_stops(self):
        for instrument, rate, cap, fixed, maximum, before_day, merger_day in (
            (WBA, '11.45', '3', '1145', '300', BEFORE, MERGER),
            (ABMD, '380', '35', '38000', '3500', date(2022, 12, 21), date(2022, 12, 22)),
        ):
            with self.subTest(instrument=instrument):
                book = book_for(instrument, cap=cap, before=before_day)
                event = conversion(instrument, rate, merger_day)
                before = book.state
                with self.assertRaises(base.IncompleteValuation):
                    book.run([event])
                self.assertEqual(book.state, before)
                self.assertFalse(book.journal)

                entry, = book.run([event], allow_incomplete_end=True)
                fixed_claim = book.state.receivables['merger:cash']
                contingent = book.state.receivables['merger:contingent_cash']
                self.assertEqual(fixed_claim.amount, D(fixed))
                self.assertIsNone(fixed_claim.pay_date)
                self.assertIsNone(contingent.amount)
                self.assertIsNone(contingent.pay_date)
                self.assertEqual(contingent.maximum_cash, D(maximum))
                self.assertEqual(contingent.underlying_quantity, D(100))
                self.assertEqual(book.state.cash, 0)
                self.assertEqual(book.state.positions, {})
                self.assertIsNone(entry.nav_after.total)
                self.assertEqual(entry.nav_after.known_subtotal, D(fixed))
                self.assertEqual(entry.nav_after.unknown_components, ('claim:merger:contingent_cash',))

    def test_payment_of_fixed_claim_leaves_contingent_cap_open(self):
        book = book_for()
        book.apply(conversion())
        book.apply(action(base.ConfirmClaim, NEXT, base.Phase.BEFORE_OPEN, 'fixed-date',
                          claim_id='merger:cash', amount=D('1145'), pay_date=NEXT))
        book.apply(action(base.PayClaim, NEXT, base.Phase.PAYMENT, 'fixed-credit', claim_id='merger:cash'))
        self.assertEqual(book.state.cash, D('1145'))
        self.assertEqual(set(book.state.receivables), {'merger:contingent_cash'})
        with self.assertRaises(base.IncompleteValuation):
            book.valuation()

    def test_cap_is_not_a_payment_and_final_amount_cannot_exceed_it(self):
        book = book_for()
        book.apply(conversion())
        claim_id = 'merger:contingent_cash'
        before = book.state
        with self.assertRaises(base.UnknownClaimAmount):
            book.apply(action(base.PayClaim, NEXT, base.Phase.PAYMENT, 'unconfirmed-credit', claim_id=claim_id))
        with self.assertRaises(base.ValidationError):
            book.apply(action(base.ConfirmClaim, NEXT, base.Phase.BEFORE_OPEN, 'over-cap', final=True,
                              claim_id=claim_id, amount=D('300.01'), pay_date=LATER))
        self.assertEqual(book.state, before)
        book.apply(action(base.ConfirmClaim, NEXT, base.Phase.BEFORE_OPEN, 'final', final=True,
                          claim_id=claim_id, amount=D(0), pay_date=LATER))
        self.assertEqual(book.valuation().total, D('1145'))
        with self.assertRaises(base.PaymentNotDue):
            book.apply(action(base.PayClaim, NEXT, base.Phase.PAYMENT, 'early', claim_id=claim_id))
        book.apply(action(base.PayClaim, LATER, base.Phase.PAYMENT, 'credit', claim_id=claim_id))
        self.assertEqual(book.state.cash, 0)
        with self.assertRaises(base.ValidationError):
            book.apply(action(base.PayClaim, LATER, base.Phase.PAYMENT, 'duplicate', seq=1, claim_id=claim_id))

    def test_verified_installment_cannot_close_the_outstanding_right(self):
        book = book_for()
        book.apply(conversion())
        claim_id = 'merger:contingent_cash'
        before, journal = book.state, book.journal
        payment = action(base.PayClaim, NEXT, base.Phase.PAYMENT, 'credit', claim_id=claim_id)
        for final in (None, False):
            confirm = action(base.ConfirmClaim, NEXT, base.Phase.BEFORE_OPEN, 'installment', final=final,
                             claim_id=claim_id, amount=D(10), pay_date=NEXT)
            with self.assertRaises(base.UnconfirmedData):
                book.run([confirm, payment])
            self.assertEqual(book.state, before)
            self.assertEqual(book.journal, journal)

        confirm = action(base.ConfirmClaim, NEXT, base.Phase.BEFORE_OPEN, 'final', final=True,
                         claim_id=claim_id, amount=D(10), pay_date=NEXT)
        book.run([confirm, payment])
        self.assertEqual(book.state.cash, D(10))
        self.assertEqual(book.valuation().total, D(1155))

    def test_merger_without_a_position_does_not_create_a_claim(self):
        book = book_for(quantity=0)
        book.run([conversion()])
        self.assertEqual(book.state.receivables, {})
        self.assertEqual(book.valuation().total, D(0))


if __name__ == '__main__':
    unittest.main()
