"""Accounting controls for dated mixed consideration and spin-off credits."""

from datetime import date
from decimal import Decimal as D, localcontext
import unittest

from integration import corporate_events_i1 as B
from tools.s04_final.terminal import (
    FractionRounding, TerminalCashConfirmation, TerminalConversion,
    TerminalFractionValuation, TerminalLedger,
)


class MixedTerminalTests(unittest.TestCase):
    def setUp(self):
        self.evidence = B.Evidence(B.EvidenceStatus.SYNTHETIC, 'documented terms and test assumptions')

    def post(self, book, action, day, event_id, *, phase=B.Phase.BEFORE_OPEN, sequence=0,
             evidence=None, **terms):
        book.apply(action(event_id=event_id, when=B.Moment(day, phase, sequence),
                          evidence=evidence or self.evidence, **terms))

    def mark_or_trade(self, book, action, day, security, price, *, quantity=None, phase=None):
        phase = phase or (B.Phase.CLOSE if action is B.SetMark else B.Phase.TRADE)
        quote = B.Price(D(price), B.PriceBasis.NOMINAL, self.evidence, executable=action is B.Trade,
                        observed_at=B.Moment(day, phase))
        terms = {} if quantity is None else {'quantity': D(quantity)}
        self.post(book, action, day, f'{action.__name__}:{day}:{phase.name}:{security}', phase=phase,
                  instrument_id=security, price=quote, **terms)

    def test_bxlt_shpg_tak_keeps_principal_fraction_and_delivery_separate(self):
        book = TerminalLedger([B.Instrument(key, key) for key in ('BXLT', 'SHPG', 'TAK')],
                              cash='100', positions={'BXLT': '35'}, data_mode=B.DataMode.SYNTHETIC)
        june3 = date(2016, 6, 3)
        self.post(book, TerminalConversion, june3, 'bxlt', old_id='BXLT', effective_date=june3,
                  successor_id='SHPG', successor_ratio=D('0.1482'), cash_per_old_share=D('18'),
                  fraction_cash_per_share=D('191.23'), fraction_rounding=FractionRounding.NEAREST_CENT)
        self.assertEqual(book.state.positions, {'SHPG': D(5)})
        self.assertEqual(book.state.sellable.get('SHPG', D(0)), 0)
        self.assertEqual(book.state.receivables['bxlt:cash_in_lieu'].underlying_quantity, D('0.187'))
        self.assertEqual(book.state.receivables['bxlt:cash_in_lieu'].amount, D('35.76'))
        self.assertEqual(book.state.receivables['bxlt:merger_cash'].amount, D('630'))
        self.assertEqual(book.state.cash, 100)
        self.mark_or_trade(book, B.SetMark, june3, 'SHPG', '190', phase=B.Phase.OPEN)
        with self.assertRaises(B.UnavailableSale):
            self.mark_or_trade(book, B.Trade, june3, 'SHPG', '190', quantity='-1')
        with self.assertRaises(B.InsufficientCash):
            self.mark_or_trade(book, B.Trade, june3, 'SHPG', '190', quantity='1')
        with self.assertRaises(B.UnavailableSale):
            self.mark_or_trade(book, B.Trade, june3, 'BXLT', '46.02', quantity='1')
        self.mark_or_trade(book, B.SetMark, june3, 'SHPG', '192.14')
        self.assertEqual(book.valuation().total, D('1726.46'))
        with self.assertRaises(B.PaymentNotDue):
            self.post(book, B.PayClaim, june3, 'early-bxlt', phase=B.Phase.PAYMENT, claim_id='bxlt:merger_cash')
        # The specific account's broker credit is unknown. Use an independently timed delivery scenario.
        self.post(book, B.ReleaseShares, date(2016, 6, 6), 'shpg-delivery-scenario',
                  instrument_id='SHPG', quantity=D(5))

        jan8 = date(2019, 1, 8)
        self.post(book, TerminalConversion, jan8, 'shpg', old_id='SHPG', effective_date=jan8,
                  successor_id='TAK', successor_ratio=D('5.034'), cash_per_old_share=D('90.99'))
        self.assertEqual(book.state.positions, {'TAK': D(25)})
        self.assertEqual(book.state.sellable.get('TAK', D(0)), 0)
        self.assertEqual(book.state.receivables['shpg:cash_in_lieu'].underlying_quantity, D('0.17'))
        self.assertEqual(book.state.receivables['shpg:merger_cash'].amount, D('454.95'))
        self.mark_or_trade(book, B.SetMark, jan8, 'TAK', '19')
        self.assertEqual(book.valuation(allow_incomplete=True).unknown_components,
                         ('claim:shpg:cash_in_lieu',))
        jan11 = date(2019, 1, 11)
        self.post(book, B.ReleaseShares, jan11, 'tak-delivery-scenario', instrument_id='TAK', quantity=D(25))
        self.assertEqual(book.state.sellable['TAK'], 25)
        self.assertEqual(book.state.cash, 100)

        rate_day = date(2019, 1, 22)
        later = B.Evidence(B.EvidenceStatus.SYNTHETIC, 'fraction rate availability scenario',
                           B.Moment(rate_day, B.Phase.BEFORE_OPEN))
        fraction = {'claim_id': 'shpg:cash_in_lieu', 'cash_per_share': D('19.0427'),
                    'rounding': FractionRounding.DOWN_CENT, 'evidence': later}
        with self.assertRaises(B.UnconfirmedData):
            self.post(book, TerminalFractionValuation, jan11, 'tak-fraction', sequence=1, **fraction)
        self.post(book, TerminalFractionValuation, rate_day, 'tak-fraction', **fraction)
        self.assertEqual(book.state.receivables['shpg:cash_in_lieu'].amount, D('3.23'))
        self.assertIsNone(book.state.receivables['shpg:cash_in_lieu'].pay_date)
        with self.assertRaises(B.PaymentNotDue):
            self.post(book, B.PayClaim, rate_day, 'early-cil', phase=B.Phase.PAYMENT, claim_id='shpg:cash_in_lieu')

        self.post(book, TerminalCashConfirmation, rate_day, 'cil-credit-scenario', sequence=1,
                  claim_id='shpg:cash_in_lieu', credited_amount=D('3.23'), credit_date=rate_day)
        self.assertEqual(book.state.cash, 100)
        self.post(book, B.PayClaim, rate_day, 'cil-payment', phase=B.Phase.PAYMENT, claim_id='shpg:cash_in_lieu')
        self.assertEqual(book.state.cash, D('103.23'))
        self.assertNotIn('shpg:cash_in_lieu', book.state.receivables)
        self.assertEqual(book.state.receivables['shpg:merger_cash'].amount, D('454.95'))
        with self.assertRaises(B.ValidationError):
            self.post(book, B.PayClaim, rate_day, 'duplicate-cil', phase=B.Phase.PAYMENT, sequence=1,
                      claim_id='shpg:cash_in_lieu')
        principal_day = date(2019, 1, 23)
        self.post(book, TerminalCashConfirmation, principal_day, 'shpg-principal-scenario',
                  claim_id='shpg:merger_cash', credited_amount=D('454.95'), credit_date=principal_day)
        self.post(book, B.PayClaim, principal_day, 'shpg-principal-payment', phase=B.Phase.PAYMENT,
                  claim_id='shpg:merger_cash')
        self.assertEqual(book.state.cash, D('558.18'))
        self.assertEqual(set(book.state.receivables), {'bxlt:cash_in_lieu', 'bxlt:merger_cash'})

    def test_cdk_direct_fraction_evidence_and_partial_delivery(self):
        book = TerminalLedger([B.Instrument('ADP', 'ADP'), B.Instrument('CDK', 'CDK')],
                              cash='0', positions={'ADP': '29'}, data_mode=B.DataMode.SYNTHETIC)
        spin = date(2014, 10, 1)
        with localcontext() as context:
            context.prec = 80
            ratio = D(1) / D(3)
        self.post(book, B.SpinOff, spin, 'adp-cdk', parent_id='ADP', child_id='CDK', ratio=ratio, ex_date=spin)
        self.assertEqual(book.state.positions['CDK'], 9)
        self.assertEqual(book.state.sellable['CDK'], 0)
        self.assertIsNone(book.state.receivables['adp-cdk:cash_in_lieu'].amount)
        with self.assertRaises(B.IncompleteValuation):
            self.mark_or_trade(book, B.Trade, spin, 'CDK', '31', quantity='-1')

        oct6 = date(2014, 10, 6)
        self.post(book, TerminalFractionValuation, oct6, 'cdk-cil-as-of-scenario',
                  claim_id='adp-cdk:cash_in_lieu', amount=D('19.73'))
        self.post(book, B.ReleaseShares, oct6, 'cdk-delivery-scenario', sequence=1,
                  instrument_id='CDK', quantity=D(4))
        state = book.state
        self.assertEqual(state.positions['CDK'], 9)
        self.assertEqual(state.sellable['CDK'], 4)
        self.assertEqual(state.receivables['adp-cdk:cash_in_lieu'].amount, D('19.73'))
        self.assertEqual(state.cash, 0)
        with self.assertRaises(B.UnavailableSale):
            self.post(book, B.ReleaseShares, oct6, 'excess', sequence=2,
                      instrument_id='CDK', quantity=D(6))
        with self.assertRaises(B.UnconfirmedData):
            self.post(book, B.ReleaseShares, oct6, 'unconfirmed', sequence=2,
                      evidence=B.Evidence(B.EvidenceStatus.UNCONFIRMED, 'no broker credit'),
                      instrument_id='CDK', quantity=D(5))
        self.assertEqual(book.state, state)

    def test_vtr_prorated_dividend_right_does_not_add_cash_before_payment(self):
        book = TerminalLedger([B.Instrument('VTR', 'VTR')], cash='0', positions={'VTR': '20'},
                              data_mode=B.DataMode.SYNTHETIC)
        ex_day = date(2015, 1, 20)
        payable = date(2015, 1, 27)
        claim_id = 'vtr-prorated'
        self.post(book, B.DividendEntitlement, ex_day, 'vtr-ex', instrument_id='VTR', ex_date=ex_day,
                  claim_id=claim_id, amount_per_nominal_share=D('0.2107'), pay_date=payable)
        self.assertEqual(book.state.receivables[claim_id].amount, D('4.2140'))
        self.assertEqual(book.state.cash, 0)
        with self.assertRaises(B.PaymentNotDue):
            self.post(book, B.PayClaim, ex_day, 'early-vtr', phase=B.Phase.PAYMENT, claim_id=claim_id)
        self.post(book, B.PayClaim, payable, 'vtr-payable-scenario', phase=B.Phase.PAYMENT, claim_id=claim_id)
        self.assertEqual(book.state.cash, D('4.2140'))
