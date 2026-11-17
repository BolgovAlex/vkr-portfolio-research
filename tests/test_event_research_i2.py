import unittest
from decimal import Decimal as D
from integration import corporate_events_i1 as B
from integration.event_research_i2 import FractionalResearchLedger, DistributionSession, CasePriceAdapter

E=B.Evidence(B.EvidenceStatus.SYNTHETIC,'explicit retrospective I2 research model')

def price(value,day,phase=B.Phase.OPEN,executable=False):
    when=B.Moment(day,phase)
    evidence=B.Evidence(B.EvidenceStatus.SYNTHETIC,'dated test observation',available_at=when)
    return B.Price(D(value),B.PriceBasis.NOMINAL,evidence,executable=executable,observed_at=when)

def session(ratio='.1240788849'):
    l=FractionalResearchLedger([B.Instrument('PFE','PFE'),B.Instrument('VTRS','VTRS')],cash='0',positions={'PFE':'100'},marks={'PFE':price('37.33','2020-11-16',B.Phase.CLOSE)},as_of=B.Moment('2020-11-16',B.Phase.CLOSE))
    l.apply(B.SpinOff(event_id='actual_distribution',when=B.Moment('2020-11-17',B.Phase.BEFORE_OPEN),evidence=E,parent_id='PFE',child_id='VTRS',ratio=D(ratio),ex_date='2020-11-17',delivered=False))
    for i,(key,value) in enumerate([('PFE','36.49'),('VTRS','15.39')]):
        l.apply(B.SetMark(event_id='open17:'+key,when=B.Moment('2020-11-17',B.Phase.OPEN,i),evidence=E,instrument_id=key,price=price(value,'2020-11-17')))
    return DistributionSession(l)


class EventResearchI2Tests(unittest.TestCase):
    def test_case_blackout_cannot_be_relaxed(self):
        for kwargs in [{'usable_from':'2020-11-17','delivery_day':'2020-11-17'},{'blackout_from':'2020-11-21'},{'usable_from':'2020-11-19'},{'delivery_day':'2020-11-19'}]:
            with self.assertRaises(B.UnconfirmedData):DistributionSession(session()._ledger,**kwargs)
    def ready_session(self):
        s=session();s.release('VTRS','2020-11-20',E)
        for i,(key,value) in enumerate([('PFE','36.75'),('VTRS','18.32')]):
            s._ledger.apply(B.SetMark(event_id='ready:'+key,when=B.Moment('2020-11-20',B.Phase.OPEN,i),evidence=E,instrument_id=key,price=price(value,'2020-11-20')))
        return s
    def test_undated_execution_refused(self):
        s=self.ready_session();before=s._ledger.state
        p=B.Price(D('36'),B.PriceBasis.NOMINAL,E,executable=True)
        action=B.Trade(event_id='undated',when=B.Moment('2020-11-20',B.Phase.TRADE),evidence=E,instrument_id='PFE',quantity=-1,price=p)
        with self.assertRaises(B.UnconfirmedData):s.policy_trade(action)
        self.assertEqual(s._ledger.state,before)
    def test_stale_or_future_execution_refused(self):
        for p in [price('36','2020-11-19',executable=True),price('36','2020-11-20',B.Phase.CLOSE,True)]:
            s=self.ready_session();before=s._ledger.state
            a=B.Trade(event_id='badtime',when=B.Moment('2020-11-20',B.Phase.TRADE),evidence=E,instrument_id='PFE',quantity=-1,price=p)
            with self.assertRaises(B.UnconfirmedData):s.policy_trade(a)
            self.assertEqual(s._ledger.state,before)
    def test_future_price_evidence_refused(self):
        s=self.ready_session();p=price('36','2020-11-20',executable=True)
        future=B.Evidence(B.EvidenceStatus.SYNTHETIC,'late price',available_at=B.Moment('2020-11-21',B.Phase.OPEN))
        from dataclasses import replace
        a=B.Trade(event_id='lateprice',when=B.Moment('2020-11-20',B.Phase.TRADE),evidence=E,instrument_id='PFE',quantity=-1,price=replace(p,evidence=future))
        with self.assertRaises(B.UnconfirmedData):s.policy_trade(a)
    def test_post_disclosure_parent_trade_works(self):
        s=self.ready_session();p=price('36.75','2020-11-20',executable=True)
        s.policy_trade(B.Trade(event_id='parent_sell',when=B.Moment('2020-11-20',B.Phase.TRADE),evidence=p.evidence,instrument_id='PFE',quantity=-1,price=p))
        self.assertEqual(s.retrospective_state()[0].positions['PFE'],99)
    def test_undated_or_future_order_evidence_rejected_atomically(self):
        for evidence in [E,B.Evidence(B.EvidenceStatus.SYNTHETIC,'future order source',available_at=B.Moment('2020-11-21',B.Phase.OPEN))]:
            s=self.ready_session();before=s._ledger.state;journal=s._ledger.journal
            p=price('36.75','2020-11-20',executable=True)
            action=B.Trade(event_id='bad_order_evidence',when=B.Moment('2020-11-20',B.Phase.TRADE),evidence=evidence,instrument_id='PFE',quantity=-1,price=p)
            with self.assertRaises(B.UnconfirmedData):s.policy_trade(action)
            self.assertEqual(s._ledger.state,before);self.assertEqual(s._ledger.journal,journal)
    def test_case_adapter_reconstructed_nominal_open(self):
        p=CasePriceAdapter().price('PFE','2020-11-16')
        self.assertTrue(p.executable);self.assertTrue(abs(p.value-D('37.86'))<D('.00001'));self.assertEqual(p.basis,B.PriceBasis.NOMINAL)
    def test_case_adapter_close_and_low_not_early_executable(self):
        for field in ['close','low','high']:
            p=CasePriceAdapter().price('PFE','2020-11-16',field)
            self.assertFalse(p.executable);self.assertEqual(p.observed_at.phase,B.Phase.CLOSE)
    def test_case_adapter_rejects_adjusted_or_child_proxy(self):
        with self.assertRaises(B.PriceBasisError):CasePriceAdapter().price('PFE','2020-11-16','adjclose')
        with self.assertRaises(B.UnconfirmedData):CasePriceAdapter().price('VTRS','2020-11-17')
    def test_actual_apple_dividends_and_split(self):
        l=FractionalResearchLedger([B.Instrument('AAPL','AAPL')],cash=0,positions={'AAPL':100})
        l.apply(B.DividendEntitlement(event_id='aug_div',when=B.Moment('2020-08-07',B.Phase.BEFORE_OPEN),evidence=E,instrument_id='AAPL',amount_per_nominal_share=D('.82'),pay_date='2020-08-13',claim_id='aug_claim',ex_date='2020-08-07'))
        self.assertEqual(l.state.cash,0);self.assertEqual(l.state.receivables['aug_claim'].amount,82)
        l.apply(B.PayClaim(event_id='aug_pay',when=B.Moment('2020-08-13',B.Phase.PAYMENT),evidence=E,claim_id='aug_claim'))
        l.apply(B.Split(event_id='actual_aapl_split',when=B.Moment('2020-08-31',B.Phase.BEFORE_OPEN),evidence=E,instrument_id='AAPL',ratio=4,trading_effective_date='2020-08-31'))
        self.assertEqual(l.state.positions['AAPL'],400);self.assertEqual(l.state.cash,82)
        l.apply(B.DividendEntitlement(event_id='nov_div',when=B.Moment('2020-11-06',B.Phase.BEFORE_OPEN),evidence=E,instrument_id='AAPL',amount_per_nominal_share=D('.205'),pay_date='2020-11-12',claim_id='nov_claim',ex_date='2020-11-06'))
        self.assertEqual(l.state.receivables['nov_claim'].amount,82)
        l.apply(B.PayClaim(event_id='nov_pay',when=B.Moment('2020-11-12',B.Phase.PAYMENT),evidence=E,claim_id='nov_claim'))
        self.assertEqual(l.state.cash,164)
    def test_actual_pfizer_dividend_cannot_arrive_early(self):
        l=FractionalResearchLedger([B.Instrument('PFE','PFE')],cash=0,positions={'PFE':100})
        l.apply(B.DividendEntitlement(event_id='pfe_div',when=B.Moment('2020-11-05',B.Phase.BEFORE_OPEN),evidence=E,instrument_id='PFE',amount_per_nominal_share=D('.38'),pay_date='2020-12-01',claim_id='pfe_claim',ex_date='2020-11-05'))
        self.assertEqual(l.state.receivables['pfe_claim'].amount,38)
        with self.assertRaises(B.PaymentNotDue):l.apply(B.PayClaim(event_id='too_early',when=B.Moment('2020-11-30',B.Phase.PAYMENT),evidence=E,claim_id='pfe_claim'))
        self.assertEqual(l.state.cash,0)
        l.apply(B.PayClaim(event_id='pfe_pay',when=B.Moment('2020-12-01',B.Phase.PAYMENT),evidence=E,claim_id='pfe_claim'))
        self.assertEqual(l.state.cash,38)
    def test_parent_quantity_unchanged(self):
        s=session();self.assertEqual(s.retrospective_state()[0].positions['PFE'],100)
    def test_fractional_child_is_security_not_cash(self):
        st,v=session().retrospective_state();self.assertEqual(st.positions['VTRS'],D('12.40788849'));self.assertFalse(st.receivables);self.assertEqual(st.cash,0)
    def test_distribution_locked_until_delivery(self):
        self.assertEqual(session().retrospective_state()[0].sellable.get('VTRS',0),0)
    def test_open_nav_exact(self):
        self.assertEqual(session().retrospective_state()[1].total,D(100)*D('36.49')+D('12.40788849')*D('15.39'))
    def test_blackout_all_three_days(self):
        for day in ['2020-11-17','2020-11-18','2020-11-19']:
            with self.assertRaises(B.UnconfirmedData):session().policy_snapshot(day)
    def test_blackout_no_quantity_leak(self):
        for ratio in ['.1240788849','.124079']:
            with self.assertRaises(B.UnconfirmedData):session(ratio).policy_snapshot('2020-11-17')
    def test_early_delivery_rejected(self):
        with self.assertRaises(B.UnavailableSale):session().release('VTRS','2020-11-19',E)
    def test_delivery_and_fresh_marks(self):
        s=session();s.release('VTRS','2020-11-20',E)
        for i,(key,value) in enumerate([('PFE','36.75'),('VTRS','18.32')]):
            s._ledger.apply(B.SetMark(event_id='open20:'+key,when=B.Moment('2020-11-20',B.Phase.OPEN,i),evidence=E,instrument_id=key,price=price(value,'2020-11-20')))
        st,v=s.policy_snapshot('2020-11-20');self.assertEqual(st.sellable['VTRS'],D('12.40788849'));self.assertTrue(v.total>0)
    def test_stale_prices_unusable(self):
        s=session();s.release('VTRS','2020-11-20',E)
        with self.assertRaises(B.IncompleteValuation):s.policy_snapshot('2020-11-20')
    def test_trade_blocked_before_disclosure(self):
        s=session();action=B.Trade(event_id='forbidden',when=B.Moment('2020-11-17',B.Phase.TRADE),evidence=E,instrument_id='VTRS',quantity=-1,price=price('16','2020-11-17',executable=True))
        before=s._ledger.state
        with self.assertRaises(B.UnconfirmedData):s.policy_trade(action)
        self.assertEqual(s._ledger.state,before)
    def test_cash_in_lieu_cannot_be_paid(self):
        s=session()
        with self.assertRaises(B.ValidationError):s._ledger.apply(B.PayClaim(event_id='no_fictitious_cash',when=B.Moment('2020-11-17',B.Phase.PAYMENT),evidence=E,claim_id='actual_distribution:cash_in_lieu'))
    def test_unknown_basis_refused(self):
        with self.assertRaises(B.PriceBasisError):
            FractionalResearchLedger([B.Instrument('PFE','PFE')],cash=0,positions={'PFE':100},marks={'PFE':B.Price(D('36.489'),B.PriceBasis.UNKNOWN,E)})
    def test_double_distribution_refused(self):
        s=session();before=s._ledger.state
        with self.assertRaises(B.DuplicateEvent):s._ledger.apply(B.SpinOff(event_id='actual_distribution',when=B.Moment('2020-11-20',B.Phase.BEFORE_OPEN),evidence=E,parent_id='PFE',child_id='VTRS',ratio=D('.1240788849'),ex_date='2020-11-20'))
        self.assertEqual(s._ledger.state,before)
    def test_historical_broker_mode_not_impersonated(self):
        with self.assertRaises(B.UnsupportedConvention):FractionalResearchLedger([],cash=0,data_mode=B.DataMode.HISTORICAL)

if __name__=='__main__':unittest.main()
