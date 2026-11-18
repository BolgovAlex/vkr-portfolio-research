"""Check the annual module against the shared Decimal ledger and held-out draws."""

from datetime import date, timedelta
from decimal import localcontext

import numpy as np
from threadpoolctl import threadpool_limits

from integration.ledger_adapter import B, D, LedgerAdapter, decimal_from_float
from tools.s07.allocation import portfolio_gross, portfolio_objective, solve_allocation
from tools.s07.execution import current_weights, decide_gate, executable_batch, marks
from tools.s08.risk import RiskConfig, SimulationBatch, run_grid
from tools.s08.run import CONFIG, OUT, REPORT, scaled
from tools.s08.simulation import make_factors, origin_inputs, sleeve_path, trade_plan
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


PROTOCOL = REPORT / 'ledger_protocol.json'


def valuation(snapshot, keys, closing):
    with localcontext() as context:
        context.prec = 50
        return (snapshot.active_cash + snapshot.receivables +
                sum((snapshot.positions.get(key, D(0)) * value for key, value in zip(keys, closing)), D(0)))


def nominal_replay(factors, context, settings, checks, fraction, *, event_mode=False):
    keys = context['keys']
    capital = D(settings['capital'])
    active = capital * D(str(fraction))
    reserve = capital - active
    unit_price = D(checks['initial_nominal_price'])
    ledger = LedgerAdapter([B.Instrument(key, key) for key in keys], cash=active, quantity_mode='fractional')
    series = [[unit_price] * len(keys)]
    series += [[unit_price * decimal_from_float(float(value)) for value in row] for row in factors]
    opens = [row.copy() for row in series[:-1]]
    sessions = settings['horizon_sessions']
    block = settings['decision_step_sessions']
    dates = [date(2030, 1, 2) + timedelta(days=i) for i in range(sessions)]
    event_days = {}
    if event_mode:
        target, _, _, _ = trade_plan(np.zeros(len(keys)), context['caps'][0], context, first=True)
        first = int(np.argmax(target))
        assert target[first] > 0
        instrument = keys[first]
        sd, ex, pay = (checks[name] for name in ('split_day', 'dividend_ex_day', 'dividend_pay_day'))
        assert 1 < sd < ex < pay <= block
        ratio, dividend = D(checks['split_ratio']), D(checks['dividend_usd_per_post_split_share'])
        for row in series[sd:]:
            row[first] /= ratio
        for row in opens[sd-1:]:
            row[first] /= ratio
        factor = 1 - dividend / opens[ex-1][first]
        assert 0 < factor < 1
        for row in series[ex:]:
            row[first] *= factor
        for row in opens[ex-1:]:
            row[first] *= factor
        sample = B.Evidence(B.EvidenceStatus.SYNTHETIC, 'Declared S08 nominal event control')
        claim = 'control_cash_dividend'
        event_days[sd] = B.Split(event_id='control_split', when=B.Moment(dates[sd-1], B.Phase.BEFORE_OPEN),
                                 evidence=sample, instrument_id=instrument, ratio=ratio, trading_effective_date=dates[sd-1])
        event_days[ex] = B.DividendEntitlement(
            event_id='control_dividend', when=B.Moment(dates[ex-1], B.Phase.BEFORE_OPEN), evidence=sample,
            instrument_id=instrument, amount_per_nominal_share=dividend, pay_date=dates[pay-1], claim_id=claim, ex_date=dates[ex-1])
        event_days[pay] = B.PayClaim(event_id='control_pay', when=B.Moment(dates[pay-1], B.Phase.PAYMENT), evidence=sample,
                                     claim_id=claim)

    moves = []
    nav = [capital]
    events = []
    snapshot = ledger.snapshot()
    for session, day in enumerate(dates, 1):
        at_decision = (session - 1) % block == 0
        step = (session - 1) // block + 1
        cap = context['caps'][int(step in context['stress_steps'])]
        event = event_days.get(session)
        if not at_decision and event is None:
            nav.append(reserve + valuation(snapshot, keys, series[session]))
            continue
        opened = marks(keys, opens[session-1], day, B.Phase.OPEN)
        closed = marks(keys, series[session], day, B.Phase.CLOSE)
        old_snapshot = snapshot
        decision = {}

        def decide(opening):
            if not at_decision:
                if isinstance(event, B.Split):
                    assert opening.positions[event.instrument_id] == old_snapshot.positions[event.instrument_id] * event.ratio
                if isinstance(event, B.DividendEntitlement):
                    equal_claim = opening.positions[event.instrument_id] * event.amount_per_nominal_share
                    assert opening.receivables == equal_claim and opening.active_cash == old_snapshot.active_cash
                if isinstance(event, (B.Split, B.DividendEntitlement)):
                    assert abs(reserve + opening.nav - nav[-1]) < D('1e-12')
                return ()
            before = current_weights(opening, keys)
            returns, probabilities, fees = (context[key] for key in ('optimization_law', 'probabilities', 'fee'))
            target = solve_allocation('kelly', returns, probabilities, max_weight=context['name_limit'], max_risky_weight=cap,
                                      current_weights=before, fee_rate=fees)
            assert target.success and target.optimality_gap <= 1e-7
            batch = executable_batch(opening, keys, target.weights, fees, context['name_limit'], cap)
            gain = (portfolio_objective('kelly', portfolio_gross(returns, batch.weights, current_weights=before,
                                                               fee_rate=fees), probabilities) -
                    portfolio_objective('kelly', portfolio_gross(returns, before), probabilities))
            breach = before.max() > context['name_limit'] + 2e-9 or before.sum() > cap + 2e-9
            reason, _ = decide_gate('utility', context['threshold'], before, batch, initial=step == 1, breach=breach, utility=gain)
            orders = () if reason in ('no_delta', 'utility_hold') else batch.orders
            decision.update(step=step, session=session, gain=gain, reason=reason, transactions=len(orders),
                            open_nav=str(opening.nav + reserve), fee_usd=str(batch.fees if orders else D(0)))
            return orders

        before_open = (event,) if event is not None and event.when.phase == B.Phase.BEFORE_OPEN else ()
        payments = (event,) if event is not None and event.when.phase == B.Phase.PAYMENT else ()
        snapshot = ledger.run_day(day, opened, decide, closed, events_before=before_open, payments=payments)
        if at_decision:
            moves.append(decision)
        if event is not None:
            if isinstance(event, B.PayClaim):
                assert snapshot.receivables == 0 and snapshot.active_cash == old_snapshot.active_cash + old_snapshot.receivables
            events.append({'session': session, 'event': type(event).__name__, 'claim': str(snapshot.receivables),
                           'active_cash': str(snapshot.active_cash), 'nav': str(snapshot.nav + reserve)})
        separate = valuation(snapshot, keys, series[session])
        assert abs(separate - snapshot.nav) < D('1e-40')
        nav.append(reserve + separate)
    return np.array([float(value) for value in nav]), moves, events


def control_checks():
    settings, checks = load_json(CONFIG), load_json(PROTOCOL)
    context, receipts = origin_inputs(settings['origin'])
    horizon, block = settings['horizon_sessions'], settings['decision_step_sessions']
    factors, indices = make_factors(context, horizon, block, checks['path_index']+1, checks['draw_seed'])
    sample = factors[checks['path_index']]
    wealth, _, _, trace = sleeve_path(sample, context, block, audit=True)
    replay = []
    for fraction in checks['direct_replay_fractions']:
        direct, moves, _ = nominal_replay(sample, context, settings, checks, fraction)
        expected = scaled(wealth[None], settings['capital'], fraction)[0]
        assert [item['reason'] for item in moves] == [item['reason'] for item in trace]
        difference = max(abs(direct - expected))
        assert difference <= checks['max_proxy_ledger_difference_usd']
        replay.append({'fraction': fraction, 'checkpoints': len(moves), 'daily_marks': len(direct),
                       'max_abs_usd': float(difference), 'terminal_nav': float(direct[-1])})
    fraction = checks['event_replay_fraction']
    with_event, moves, events = nominal_replay(sample, context, settings, checks, fraction, event_mode=True)
    pure, _, pure_events = nominal_replay(sample, context, settings, checks, fraction)
    assert len(moves) == horizon // block and len(events) == 3 and not pure_events
    cut = checks['causality_cut_session']
    future = sample.copy()
    future[cut:] *= checks['future_mark_shock']
    changed, _, _, second_trace = sleeve_path(future, context, block, audit=True)
    np.testing.assert_array_equal(wealth[:cut+1], changed[:cut+1])
    prefixes = ('reason', 'cost', 'positions', 'gain', 'open_nav')
    assert all(all(left[key] == right[key] for key in prefixes)
               for left, right in zip(trace[:cut//block + 1], second_trace))
    assert changed[-1] != wealth[-1]
    missing = sample.copy()
    missing[cut, 0] = np.nan
    try:
        sleeve_path(missing, context, block)
    except ValueError as error:
        refusal = str(error)
    else:
        raise AssertionError('The unknown mark was silently admitted')
    risk = RiskConfig(capital=settings['capital'], horizon_sessions=horizon, alpha=settings['alpha'],
                      loss_limit=10000.0, confidence=settings['confidence'])

    def failed_callback(fraction, seed, count):
        values = np.full((count, horizon+1), settings['capital'], dtype=float)
        return SimulationBatch(values, {0: refusal}) if fraction else values

    refused = run_grid(risk, [0, 1], failed_callback, selection_seed=1, validation_seed=2,
                       selection_paths=60, validation_paths=60)
    assert refused.status == 'calculation_error'
    return {'status': 'passed', 'inputs': receipts, 'ledger_protocol': file_info(PROTOCOL),
            'code': file_info(ROOT / 'tools/s08/verify.py'), 'blocks': indices[checks['path_index']].tolist(),
            'direct_replays': replay, 'day_mutation': cut+1, 'expected_unknown_refusal': refusal,
            'incomplete_grid_status': refused.status,
            'event_path': {'fraction': fraction, 'daily_marks': len(with_event), 'terminal_nav': float(with_event[-1]),
                           'paired_no_event_nav': float(pure[-1]), 'events': events, 'decisions': moves},
            'reserved_outcomes_read': False}


def main():
    with threadpool_limits(1):
        report = control_checks()
    save_json(REPORT / 'ledger_verification.json', report)
    report.pop('inputs')
    print(report)


if __name__ == '__main__':
    main()
