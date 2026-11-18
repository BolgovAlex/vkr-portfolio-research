"""Control paths for failures excluded from clean historical case coverage."""
from dataclasses import replace
from decimal import Decimal as D

from integration import corporate_events_i1 as B
from tools.stage_close.s04_execution import NextOpen


def verify_edge_cases(sessions):
    dates = [s.day for s in sessions[:5]]
    instruments = [B.Instrument('A', 'A'), B.Instrument('B', 'B')]
    results = []

    def price(day, value='10', phase=B.Phase.OPEN, executable=True):
        when = B.Moment(day, phase)
        evidence = B.Evidence(B.EvidenceStatus.SYNTHETIC, 'controlled scenario quote', available_at=when)
        return B.Price(D(value), B.PriceBasis.NOMINAL, evidence, observed_at=when, executable=executable)

    def run(engine, i, *, opens=None, closes=None, status=None, **kwargs):
        day = dates[i]
        return engine.run(day=day,
            opens=opens if opens is not None else {key: price(day) for key in ('A', 'B')},
            closes=closes if closes is not None else {key: price(day, phase=B.Phase.CLOSE, executable=False)
                                                      for key in ('A', 'B')},
            status=status if status is not None else dict.fromkeys(('A', 'B'), 'quoted_regular_way'), **kwargs)

    def fixture(cash='100', positions=None, length=5):
        core = B.Ledger(instruments, cash=cash, positions=positions, fractional_nominal=True)
        engine = NextOpen(core, sessions[:length], active_fraction='1', cost_bps=10, sale_settlement_sessions=2)
        run(engine, 0)
        return engine

    def order(engine, items, eligible=('A', 'B')):
        engine.submit(lambda *_: [(*x, 'synthetic control') for x in items], eligible=eligible)

    def refusals(engine):
        return [e['reason'] for e in engine.trace if e['kind'] == 'order_refused']

    for name, quote in [
        ('missing_open_with_close', None),
        ('other_session_open', price(dates[0])),
        ('same_day_close_cannot_fill_open', price(dates[1], phase=B.Phase.CLOSE)),
        ('adjusted_open_cannot_fill', replace(price(dates[1]), basis=B.PriceBasis.ADJUSTED)),
        ('unverified_open_cannot_fill', replace(price(dates[1]), evidence=B.Evidence(
            B.EvidenceStatus.UNCONFIRMED, 'unverified observation', available_at=B.Moment(dates[1], B.Phase.OPEN)))),
        ('future_evidence_cannot_fill', replace(price(dates[1]), evidence=price(dates[2]).evidence)),
        ('mark_only_open_cannot_fill', price(dates[1], executable=False)),
    ]:
        engine = fixture()
        order(engine, [('A', D(1))])
        closing = run(engine, 1, opens={'A': quote} if quote is not None else {})
        assert refusals(engine) == ['unconfirmed_open'] and closing['nav'] == D(100)
        assert closing['positions'] == {} and not any(e['kind'] == 'fill' for e in engine.trace)
        results.append(name)

    engine = fixture(cash='20', positions={'A': '2'})
    order(engine, [('A', D(-2))], eligible=('B',))
    stopped = run(engine, 1, opens={}, closes={}, status={'A': 'halted'})
    assert refusals(engine) == ['halted'] and stopped['positions'] == {'A': D(2)} and stopped['nav'] is None
    try:
        order(engine, [('B', D(1))])
    except B.UnconfirmedData:
        pass
    else:
        raise AssertionError('Valuation-based decisions must stop during unpriced holding')
    recovered = run(engine, 2)
    assert recovered['nav'] == D(40) and recovered['positions'] == {'A': D(2)}
    results.extend(['halt_preserves_held_security', 'unknown_terminal_nav_is_not_zero', 'fresh_marks_restore_nav'])

    engine = fixture(cash='0', positions={'A': '2'})
    order(engine, [('A', D(-2)), ('B', D(1))], eligible=('B',))
    after_sale = run(engine, 1)
    assert refusals(engine) == ['insufficient_available_cash']
    assert after_sale['positions'] == {} and after_sale['settled_cash'] == 0 and after_sale['active_cash'] == 0
    assert after_sale['occupied_sale_proceeds'] == D('19.98') and after_sale['nav'] == D('19.98')
    order(engine, [('B', D(1))])
    assert run(engine, 2)['active_cash'] == 0
    assert refusals(engine) == ['insufficient_available_cash', 'insufficient_available_cash']
    order(engine, [('B', D(1))])
    after_settlement = run(engine, 3)
    assert after_settlement['active_cash'] == D('9.97') and after_settlement['nav'] == D('19.97')
    assert after_settlement['positions'] == {'B': D(1)}
    assert [entry['day'] for entry in engine.trace if entry['kind'] == 'sales_settled'] == [dates[3]]
    results.extend(['sell_after_index_exit_uses_trade_status', 'sale_proceeds_count_once_in_nav',
                    'sale_proceeds_cannot_fund_cash_purchase_until_t_plus_two'])

    engine = fixture(cash='15', positions={'A': '2'})
    order(engine, [('A', D(-2))], eligible=('B',))
    end = run(engine, 1, unresolved=('A',))
    assert refusals(engine) == ['unresolved_event'] and end['nav'] is None
    assert end['positions'] == {'A': D(2)} and end['unknown'] == ['unresolved_event:A']
    assert run(engine, 2)['nav'] is None
    results.append('unresolved_event_does_not_silently_dispose_position_or_reenter')

    engine = fixture(cash='0', positions={'A': '2'})
    pay_at = B.Moment(dates[2], B.Phase.PAYMENT)
    claim_at = B.Moment(dates[1], B.Phase.BEFORE_OPEN)
    evidence = B.Evidence(B.EvidenceStatus.SYNTHETIC, 'controlled scenario distribution', available_at=claim_at)
    claim = B.DividendEntitlement(event_id='dividend', when=claim_at, evidence=evidence,
        instrument_id='A', amount_per_nominal_share=D('5.5'), pay_date=dates[2], claim_id='right', ex_date=dates[1])
    payment = B.PayClaim(event_id='pay', when=pay_at, evidence=evidence, claim_id='right')
    before_pay = run(engine, 1, before=(claim,))
    assert before_pay['receivables'] == {'right': D(11)} and before_pay['active_cash'] == 0
    assert before_pay['nav'] == D(31)
    order(engine, [('B', D(1))])
    after_pay = run(engine, 2, payments=(payment,))
    assert after_pay['nav'] == D(31) and after_pay['active_cash'] == D(11) and not after_pay['receivables']
    assert refusals(engine) == ['insufficient_available_cash']
    order(engine, [('B', D(1))])
    assert run(engine, 3)['positions'] == {'A': D(2), 'B': D(1)}
    results.extend(['dividend_claim_counts_once_in_nav', 'dividend_payment_available_after_payment_phase'])

    engine = fixture(cash='0', positions={'A': '2'}, length=2)
    order(engine, [('A', D(-2))])
    liquidated = run(engine, 1)
    assert liquidated['positions'] == {} and liquidated['nav'] == D('19.98')
    assert liquidated['occupied_sale_proceeds'] == D('19.98') and liquidated['settled_cash'] == 0
    try:
        order(engine, [('B', D(1))])
    except B.UnconfirmedData:
        pass
    else:
        raise AssertionError('A terminal session cannot manufacture an opening')
    results.extend(['terminal_sale_retains_unsettled_claim', 'no_synthetic_fill_beyond_calendar'])

    engine = fixture()
    order(engine, [('A', D(1))])
    original, trace, pending = engine.ledger.state, engine.trace.copy(), engine.orders
    evidence = B.Evidence(B.EvidenceStatus.SYNTHETIC, 'invalid settlement, rollback probe')
    wrong_payment = B.PayClaim(event_id='wrong', when=B.Moment(dates[1], B.Phase.PAYMENT),
                               evidence=evidence, claim_id='not_in_ledger')
    try:
        run(engine, 1, payments=(wrong_payment,))
    except B.ValidationError:
        pass
    else:
        raise AssertionError('Unknown payment must fail')
    assert (engine.ledger.state, engine.trace, engine.orders) == (original, trace, pending)
    assert run(engine, 1)['positions'] == {'A': D(1)}
    results.append('invalid_late_event_rolls_back_earlier_fill_and_allows_retry')

    engine = NextOpen(B.Ledger(instruments, cash='100'), sessions[:2], active_fraction='1',
                      cost_bps=10, sale_settlement_sessions=2)
    run(engine, 0)
    order(engine, [('A', D('0.5'))])
    assert run(engine, 1)['positions'] == {} and refusals(engine) == ['quantity_requires_whole_lot']
    results.append('whole_lot_rejection_preserves_cash')
    return results
