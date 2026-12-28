"""Historical two-security case for the next-open interface, not a wide backtest."""

import json
from dataclasses import replace
from decimal import localcontext

import numpy as np
from threadpoolctl import threadpool_limits

from integration.event_research_i2 import CasePriceAdapter, FractionalResearchLedger
from tools.s07.allocation import solve_allocation
from tools.s07.run import PROTOCOL as S07, inputs as analytical_inputs
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json
from tools.stage_close.s04_check import (
    AAPL, B, CASE_CONTRACT, CASE_EVENTS, CASE_INSTRUMENTS, CASE_PRICES, CASE_PROXY, D, PFE, SESSIONS, VTRS,
    calendar, case_actions, csv_rows, moment_price,
)
from tools.stage_close.s04_execution import NextOpen


REPORT = ROOT / 'research/stages/s09/base'
POLICY_KEYS = (AAPL, PFE)
SCENARIO_IDS = ('CUSIP.037833100', 'CUSIP.717081103')


def case_replay(method, plan, control, case, sessions, *, mutate=False):
    adapter = CasePriceAdapter(ROOT / CASE_PRICES)
    proxy = {row['date']: row for row in csv_rows(CASE_PROXY) if row['ticker'] == 'VTRS'}
    instruments = [B.Instrument(row['instrument_id'], row['symbol']) for row in csv_rows(CASE_INSTRUMENTS)]
    ledger = FractionalResearchLedger(instruments, cash=plan['initial_capital'], selection_universe=POLICY_KEYS)
    engine = NextOpen(ledger, sessions, active_fraction=plan['active_fraction'], cost_bps=plan['cost_bps'],
                      sale_settlement_sessions=plan['sale_settlement_sessions'])
    before, payments, _ = case_actions()
    blackout_days = load_json(ROOT / CASE_CONTRACT)['research_policy_inputs_blocked_dates']
    scenarios = case['broad'][:, [case['keys'].index(key) for key in SCENARIO_IDS]]
    results, decisions, submitted = [], [], []
    daily_checks = 0
    fee = plan['cost_bps'] / 10000

    def choose(view, prices):
        available = view['active_cash']
        units = [view['positions'].get(key, D(0)) for key in POLICY_KEYS]
        scope = [quantity * prices[key] for quantity, key in zip(units, POLICY_KEYS)]
        decision_nav = available + sum(scope)
        weights = np.array([float(value / decision_nav) for value in scope])
        target = solve_allocation(method, scenarios, case['probabilities'], fee_rate=fee, current_weights=weights,
                                  gamma=control['markowitz_gamma_for_controls'], max_weight=control['equity_cap'],
                                  max_risky_weight=control['regular_risky_cap'])
        assert target.success
        decimals = [D(str(weight)) * decision_nav / prices[key] for weight, key in zip(target.weights, POLICY_KEYS)]
        deltas = [new - old for new, old in zip(decimals, units)]
        orders = [(key, qty, method) for key, qty in zip(POLICY_KEYS, deltas) if abs(qty) > D('1e-12')]
        decisions.append({'date': view['day'].isoformat(), 'target_weights': target.weights.tolist(),
                          'fundable_nav': str(decision_nav), 'n_orders': len(orders), 'solver_gap': target.optimality_gap})
        return orders

    for session in sessions:
        day = session.day.isoformat()
        opened = {key: adapter.price(symbol, day) for key, symbol in zip(POLICY_KEYS, ('AAPL', 'PFE'))}
        closed = {key: adapter.price(symbol, day, 'close') for key, symbol in zip(POLICY_KEYS, ('AAPL', 'PFE'))}
        if day in proxy and day >= '2020-11-17':
            opened[VTRS] = moment_price(proxy[day]['open'], day, B.Phase.OPEN, source='S04 valuation proxy', verified=True)
            closed[VTRS] = moment_price(proxy[day]['close'], day, B.Phase.CLOSE, source='S04 valuation proxy', verified=True)
        if mutate and day == plan['future_mutation']['date']:
            opened[AAPL] = replace(opened[AAPL], value=opened[AAPL].value * D(plan['future_mutation']['aapl_open_multiplier']))
        actions = []
        for action in before[day]:
            if isinstance(action, B.ReleaseShares):
                remaining = ledger.state.positions.get(VTRS, D(0)) - ledger.state.sellable.get(VTRS, D(0))
                if remaining > 0:
                    actions.append(replace(action, quantity=remaining))
            else:
                actions.append(action)
        status = {AAPL: 'quoted_regular_way', PFE: 'quoted_regular_way', VTRS: 'valuation_only'}
        blackout = day in blackout_days
        close = engine.run(day=session.day, opens=opened, closes=closed, status=status,
                           before=actions, payments=payments[day], blackout=blackout)
        assert not close['unknown'] and close['nav'] is not None and close['active_cash'] >= 0
        with localcontext() as ctx:
            ctx.prec = 50
            independent = (close['settled_cash'] + close['occupied_sale_proceeds'] + sum(close['receivables'].values()) +
                           sum(qty * closed[key].value for key, qty in close['positions'].items()))
            assert abs(independent - close['nav']) < D('1e-19')
        daily_checks += 1
        results.append({'day': day, 'nav': str(close['nav']), 'policy_blackout': blackout,
                        'cash': str(close['active_cash']), 'reserve': str(close['reserve']),
                        'unsettled_sale_proceeds': str(close['occupied_sale_proceeds']),
                        'receivables': close['receivables'], 'positions': close['positions']})
        if blackout:
            try:
                engine.submit(choose, eligible=set(POLICY_KEYS))
            except B.UnconfirmedData:
                pass
            else:
                raise AssertionError('The blackout admitted the policy')
        elif day in plan['signals']:
            orders = engine.submit(choose, eligible=set(POLICY_KEYS))
            submitted.extend(vars(order) for order in orders)

    fills = [row for row in engine.trace if row['kind'] == 'fill']
    refusals = [row for row in engine.trace if row['kind'] == 'order_refused']
    settles = [row for row in engine.trace if row['kind'] == 'sales_settled']
    for row in fills:
        assert abs(row['fee'] - abs(row['quantity'])*row['nominal_price']*D(plan['cost_bps'])/D(10000)) < D('1e-20')
    return {'method': method, 'terminal_nav': results[-1]['nav'], 'independent_nav_checks': daily_checks,
            'fees': str(sum(row['fee'] for row in fills)), 'fills': fills, 'refusals': refusals,
            'settlements': settles, 'submissions': submitted, 'decisions': decisions, 'daily': results,
            'blackout_sessions': sum(row['policy_blackout'] for row in results)}


def main():
    protocol = REPORT / 'case_protocol.json'
    plan = load_json(protocol)
    control = load_json(S07)
    with threadpool_limits(1):
        cases, receipts = analytical_inputs(control)
        case = next(row for row in cases if row['origin'] == plan['source_origin'])
        sessions = [session for session in calendar() if plan['start'] <= session.day.isoformat() <= plan['end']]
        runs = [case_replay(method, plan, control, case, sessions) for method in plan['methods']]
        perturbed = case_replay('kelly', plan, control, case, sessions, mutate=True)
    cutoff = plan['future_mutation']['date']
    original = runs[0]
    assert [x for x in original['daily'] if x['day'] < cutoff] == [x for x in perturbed['daily'] if x['day'] < cutoff]
    assert [x for x in original['decisions'] if x['date'] < cutoff] == [x for x in perturbed['decisions'] if x['date'] < cutoff]
    assert [x for x in original['submissions'] if x['signal_day'].isoformat() < cutoff] == [
        x for x in perturbed['submissions'] if x['signal_day'].isoformat() < cutoff]
    assert original['terminal_nav'] != perturbed['terminal_nav'] and len(sessions) == 117
    assert len({row['blackout_sessions'] for row in runs}) == 1
    cash = next(row for row in runs if row['method'] == 'cash')
    assert D(cash['terminal_nav']) == D(plan['initial_capital']) and not cash['fills']
    strict = ROOT / 'research/stages/s04/followup/result.json'
    coverage = load_json(strict)['population']
    assert not coverage['strictly_admitted_new_keys']
    checked = {'status': 'passed_control_case_broad_blocked', 'reserved_outcomes_read': False,
               'strict_wide_admission': coverage['strictly_admitted_new_keys'], 'wide_candidate_keys': coverage['keys'],
               'historical_sessions_per_method': len(sessions), 'mutated_open': plan['future_mutation'],
               'first_affected_day': cutoff, 'prefix_passed': True, 'arms': runs,
               'frozen_analytical_inputs': receipts,
               'code_and_case_inputs': [file_info(path) for path in (protocol, ROOT / 'tools/s09/control.py', S07, strict,
                   *[ROOT / path for path in (CASE_EVENTS, CASE_INSTRUMENTS, CASE_PRICES, CASE_PROXY, CASE_CONTRACT, SESSIONS,
                      'integration/event_research_i2.py', 'tools/stage_close/s04_execution.py', 'tools/stage_close/s04_check.py')])]}
    (REPORT / 'case_result.json').write_text(json.dumps(checked, default=str, ensure_ascii=False, indent=2) + '\n',
                                             encoding='utf-8')
    print({row['method']: [row['terminal_nav'], len(row['fills']), len(row['refusals'])] for row in runs})


if __name__ == '__main__':
    main()
