import unittest
from decimal import Decimal, localcontext
from integration.ledger_adapter import LedgerAdapter, B, D, replay_historical, simulate_scenario, simulate_gross_return_scenario, decimal_from_float, float_from_decimal


def evidence():
    return B.Evidence(B.EvidenceStatus.SYNTHETIC, 'I1 synthetic fixture')


def price(value, day='2020-01-02', phase=B.Phase.OPEN):
    return B.Price(D(value), B.PriceBasis.NOMINAL, evidence(), executable=True,
                   observed_at=B.Moment(day, phase))


def account(**kwargs):
    return LedgerAdapter([B.Instrument('X', 'X'), B.Instrument('Y', 'Y')], **kwargs)


class AccountingRiskBridgeTests(unittest.TestCase):
    def test_open_trade_close_nav(self):
        a = account(cash='200')
        result = a.run_day('2020-01-02', {'X': price('100')}, lambda s: [('X', D(2), '0')],
                           {'X': price('110', phase=B.Phase.CLOSE)})
        self.assertEqual(result.nav, D(220))
        self.assertEqual([r['phase'] for r in a.trace], ['OPEN', 'TRADE', 'CLOSE'])

    def test_future_close_does_not_change_orders(self):
        observations = []
        def decide(s):
            observations.append((s.active_cash, s.marks.copy()))
            return [('X', s.active_cash / s.marks['X'], '0')]
        a, b = account(cash='200'), account(cash='200')
        for x, close in [(a, '110'), (b, '900')]:
            x.run_day('2020-01-02', {'X': price('100')}, decide,
                      {'X': price(close, phase=B.Phase.CLOSE)})
        self.assertEqual(observations[0], observations[1])
        self.assertEqual(a.journal[1].action.quantity, b.journal[1].action.quantity)

    def test_reserve_and_payment(self):
        a = account(cash='90', risky_fraction='.5', positions={'X':'1'}, as_of=B.Moment('2020-01-01',B.Phase.BEFORE_OPEN),
                    marks={'X': price('0', day='2020-01-01', phase=B.Phase.BEFORE_OPEN)})
        a.apply_event(B.DividendEntitlement(event_id='div', when=B.Moment('2020-01-02', B.Phase.BEFORE_OPEN),
                     evidence=evidence(), instrument_id='X', amount_per_nominal_share=D(10),
                     pay_date='2020-01-02', claim_id='c', ex_date='2020-01-02'))
        a.mark('2020-01-02', {'X': price('0'), 'Y': price('1')})
        self.assertEqual(a.active_cash, D(45));self.assertEqual(a.reserve, D(45))
        self.assertEqual(a.snapshot().receivables, D(10));self.assertEqual(a.snapshot().nav, D(100))
        self.assertEqual(a.buy_quantity('Y', price('1')), D(45))
        a.apply_event(B.PayClaim(event_id='pay', when=B.Moment('2020-01-02', B.Phase.PAYMENT), evidence=evidence(), claim_id='c'))
        self.assertEqual(a.active_cash, D(50));self.assertEqual(a.reserve, D(50))
        self.assertEqual(a.snapshot().receivables, D(0));self.assertEqual(a.snapshot().nav, D(100))

    def test_reserve_cannot_finance_purchase(self):
        a = account(cash='100', risky_fraction='.5')
        a.mark('2020-01-02', {'X': price('10')})
        with self.assertRaises(B.InsufficientCash):a.trade('2020-01-02', 'X', '6', price('10'))
        self.assertEqual(a.snapshot().nav, D(100))

    def test_fees_actual_purchase_and_sale(self):
        a = account(cash='100', risky_fraction='.5', quantity_mode='fractional')
        p=price('10');a.mark('2020-01-02', {'X':p})
        a.trade('2020-01-02', 'X', '4', p, fee_rate='.01')
        self.assertEqual(a.active_cash, D('9.60'));self.assertEqual(a.reserve,D(50))
        a.trade('2020-01-02', 'X', '-4', p, fee_rate='.01')
        self.assertEqual(a.snapshot().nav,D('99.20'))

    def test_whole_vs_fractional(self):
        for mode in ['whole','fractional']:
            a=account(cash='100',quantity_mode=mode);p=price('10');a.mark('2020-01-02',{'X':p})
            if mode=='whole':
                with self.assertRaises(B.NonIntegralNominalQuantity):a.trade('2020-01-02','X','1.5',p)
            else:
                a.trade('2020-01-02','X','1.5',p);self.assertEqual(a.state.positions['X'],D('1.5'))

    def test_history_scenario_same_core_and_isolated(self):
        a=account(cash='200');b=a.clone()
        days=[{'day':'2020-01-02','open':{'X':price('100')},'close':{'X':price('110',phase=B.Phase.CLOSE)}}]
        decide=lambda s:[('X',D(2),'0')]
        self.assertEqual(replay_historical(a,days,decide),simulate_scenario(b,days,decide))
        self.assertEqual(a.trace,b.trace)
        c=a.clone();c._ledger._state.cash+=D(1)
        self.assertNotEqual(a.state.cash,c.state.cash)
        self.assertEqual(b.snapshot().nav,D(220))

    def test_unknown_nav_raises_not_drop_path(self):
        a=account(cash='100',positions={'X':'1'})
        with self.assertRaises(B.IncompleteValuation):a.snapshot()
        with self.assertRaises(B.IncompleteValuation):a.float_view()

    def test_future_execution_quote_rejected(self):
        a=account(cash='100');a.mark('2020-01-02',{'X':price('10')})
        with self.assertRaises(B.UnconfirmedData):a.trade('2020-01-02','X','1',price('10',phase=B.Phase.CLOSE))

    def test_no_trade_after_close(self):
        a=account(cash='100');a.mark('2020-01-02',{'X':price('10',phase=B.Phase.CLOSE)},phase=B.Phase.CLOSE)
        with self.assertRaises(B.TimeOrderError):a.trade('2020-01-02','X','1',price('10'))

    def test_bad_close_rolls_back_entire_day(self):
        a=account(cash='100')
        with self.assertRaises(B.UnconfirmedData):
            a.run_day('2020-01-02',{'X':price('10')},lambda s:[('X',D(2),'0')],{'X':price('20',day='2020-01-03')})
        self.assertEqual(a.state.cash,D(100));self.assertEqual(a.journal,());self.assertEqual(a.trace,())

    def test_fractional_budget_no_reserve_leak(self):
        a=account(cash='100',risky_fraction='.5',quantity_mode='fractional');p=price('3')
        a.mark('2020-01-02',{'X':p});q=a.buy_quantity('X',p,fee_rate='.01')
        a.trade('2020-01-02','X',q,p,fee_rate='.01')
        self.assertGreaterEqual(a.active_cash,D(0));self.assertEqual(a.reserve,D(50))

    def test_float_boundary(self):
        self.assertEqual(decimal_from_float(.1),D('.1'));self.assertEqual(float_from_decimal(D('.1')),.1)
        for bad in [float('nan'),float('inf'),True]:
            with self.assertRaises(B.ValidationError):decimal_from_float(bad)
        with self.assertRaises(B.ValidationError):float_from_decimal(D('1e1000'))

    def test_price_basis_guard_kept(self):
        a=account(cash='100')
        p=B.Price(D(10),B.PriceBasis.ADJUSTED,evidence(),executable=True)
        with self.assertRaises(B.PriceBasisError):a.mark('2020-01-02',{'X':p})

    def test_a_style_float_scenario_uses_same_nav(self):
        a=account(cash='200',quantity_mode='fractional')
        result=simulate_gross_return_scenario(a,[[1.1]],['2020-01-02'],{'X':100.0},lambda s:[('X',D(2),'0')])
        self.assertEqual(result[-1].nav,D(220));self.assertEqual(a.float_view()['nav'],220.0)

    def test_strategy_snapshot_is_copy(self):
        a=account(cash='100')
        def decide(s):
            s.marks['X']=D(999);s.positions['X']=D(1000)
            return []
        a.run_day('2020-01-02',{'X':price('10')},decide,{'X':price('10',phase=B.Phase.CLOSE)})
        self.assertEqual(a.snapshot().nav,D(100));self.assertNotIn('X',a.state.positions)

    def test_initial_reserve_uses_precision50(self):
        cash='12345678901234567890.12345678901234567890'
        fraction='.12345678901234567890123456789'
        a=account(cash=cash,risky_fraction=fraction)
        with localcontext() as ctx:
            ctx.prec=50
            expected=D(cash)*(1-D(fraction))
        self.assertEqual(a.reserve,expected)

    def test_rejected_trade_and_record_failure_are_atomic(self):
        a=account(cash='100');p=price('10');a.mark('2020-01-02',{'X':p})
        before=(a.state,a.journal,a.trace,a._sequences.copy())
        with self.assertRaises(B.NonIntegralNominalQuantity):a.trade('2020-01-02','X','1.5',p)
        self.assertEqual((a.state,a.journal,a.trace,a._sequences),before)
        original_record=a._record
        def fail(kind):raise RuntimeError('trace storage failure')
        a._record=fail
        with self.assertRaises(RuntimeError):a.trade('2020-01-02','X','1',p)
        self.assertEqual((a.state,a.journal,a.trace,a._sequences),before)
        a._record=original_record


if __name__ == '__main__':
    unittest.main()
