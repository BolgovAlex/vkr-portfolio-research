from datetime import date
from decimal import Decimal as D
import unittest

from integration import corporate_events_i1 as ledger
from integration.event_research_i2 import FractionalResearchLedger


LEN = 'CUSIP.526057104'
MRP = 'CUSIP.601137102'
EX = date(2025, 1, 21)
DISTRIBUTION = date(2025, 2, 7)


def evidence(when):
    return ledger.Evidence(ledger.EvidenceStatus.VERIFIED, 'Контрольная запись для теста', when)


class DeferredSpinOffTests(unittest.TestCase):
    def setUp(self):
        self.book = ledger.Ledger(
            [ledger.Instrument(LEN, 'LEN'), ledger.Instrument(MRP, 'MRP')],
            cash=0, positions={LEN: 101}, as_of=ledger.Moment(date(2025, 1, 17), ledger.Phase.CLOSE),
            data_mode=ledger.DataMode.HISTORICAL,
        )

    def apply(self, cls, day, event_id, *, phase=ledger.Phase.BEFORE_OPEN, sequence=0, **fields):
        when = ledger.Moment(day, phase, sequence)
        return self.book.apply(cls(event_id=event_id, when=when, evidence=evidence(when), **fields))

    def spin_off(self, *, delivered=False):
        return self.apply(
            ledger.SpinOff, EX, 'millrose', parent_id=LEN, child_id=MRP,
            ratio=D('0.5'), ex_date=EX, legal_distribution_date=DISTRIBUTION,
            eligible_nominal_qty=D(101), delivered=delivered,
        )

    def mark(self, instrument, day, amount, sequence=0):
        moment = ledger.Moment(day, ledger.Phase.CLOSE, sequence)
        quote = ledger.Price(D(amount), ledger.PriceBasis.NOMINAL, evidence(moment), observed_at=moment)
        self.apply(ledger.SetMark, day, f'mark:{instrument}:{day}', phase=ledger.Phase.CLOSE,
                   sequence=sequence, instrument_id=instrument, price=quote)

    def test_detached_entitlement_stays_locked_until_separate_confirmation(self):
        with self.assertRaises(ledger.UnavailableSale):
            self.spin_off(delivered=True)
        entry = self.spin_off()
        self.assertIn('deferred_delivery', {p.account for p in entry.postings})
        self.assertEqual(self.book.state.positions, {LEN: D(101), MRP: D(50)})
        self.assertEqual(self.book.state.sellable[MRP], 0)
        self.assertEqual(self.book.state.receivables['millrose:cash_in_lieu'].underlying_quantity, D('0.5'))
        self.mark(LEN, EX, '133.14')
        self.assertIn('mark:' + MRP, self.book.valuation(allow_incomplete=True).unknown_components)

        before = self.book.state
        with self.assertRaises(ledger.UnavailableSale):
            self.apply(ledger.ReleaseShares, date(2025, 2, 6), 'early-delivery', instrument_id=MRP, quantity=D(1))
        self.assertEqual(self.book.state, before)

        with self.assertRaises(ledger.PaymentNotDue):
            self.apply(ledger.ConfirmClaim, date(2025, 2, 6), 'early-cash', claim_id='millrose:cash_in_lieu',
                       amount=D('13.37'), pay_date=date(2025, 2, 6))
        self.apply(ledger.ReleaseShares, DISTRIBUTION, 'evidenced-delivery', instrument_id=MRP, quantity=D(30))
        self.assertEqual(self.book.state.sellable[MRP], 30)
        self.assertEqual(self.book.state.cash, 0)
        self.assertIsNone(self.book.state.receivables['millrose:cash_in_lieu'].amount)

    def test_split_preserves_delivery_floor_for_original_right(self):
        self.spin_off()
        split_day = date(2025, 1, 31)
        self.apply(ledger.Split, split_day, 'child-split', instrument_id=MRP, ratio=D(2),
                   trading_effective_date=split_day)
        self.assertEqual(self.book.state.deferred_share_delivery[MRP][DISTRIBUTION.isoformat()], 100)
        self.assertEqual(self.book.state.sellable[MRP], 0)
        with self.assertRaises(ledger.UnavailableSale):
            self.apply(ledger.ReleaseShares, date(2025, 2, 6), 'early-delivery', instrument_id=MRP, quantity=D(1))
        self.apply(ledger.ReleaseShares, DISTRIBUTION, 'late-delivery', instrument_id=MRP, quantity=D(100))
        self.assertEqual(self.book.state.sellable[MRP], 100)

    def test_whole_research_distribution_does_not_replace_an_existing_fraction(self):
        self.book = FractionalResearchLedger(
            [ledger.Instrument(key, key) for key in (LEN, MRP, 'old', 'new')],
            cash=0, positions={LEN: 2, 'old': 1},
        )
        self.apply(ledger.MandatoryMerger, date(2025, 1, 17), 'existing', predecessor_id='old',
                   successor_id='new', effective_date=date(2025, 1, 17), successor_ratio=D('0.5'))
        claim_id = 'existing:cash_in_lieu'
        original = self.book.state.receivables[claim_id]
        self.apply(ledger.SpinOff, EX, 'new-distribution', parent_id=LEN, child_id=MRP,
                   ratio=D('0.5'), ex_date=EX, legal_distribution_date=DISTRIBUTION, fraction_claim_id=claim_id)
        self.assertEqual(self.book.state.receivables[claim_id], original)
        self.assertEqual(self.book.state.positions[MRP], 1)
        self.assertEqual(self.book.state.sellable[MRP], 0)
