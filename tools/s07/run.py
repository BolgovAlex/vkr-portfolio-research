"""Common scenario comparison with the existing Decimal portfolio ledger."""

import argparse
from datetime import date, timedelta
from hashlib import sha256
from pathlib import Path
from traceback import format_exc

import numpy as np
import pandas as pd
import scipy
from threadpoolctl import threadpool_limits

from integration.ledger_adapter import B, D, LedgerAdapter, decimal_from_float
from tools.s06_scenarios import PROTOCOL as S06, joint_blocks, load_frozen_inputs, recenter_returns
from tools.s07.allocation import portfolio_gross, portfolio_objective, solve_allocation
from tools.s07.execution import current_weights, decide_gate, executable_batch, marks
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


REPORT = ROOT / 'research/stages/s07/base'
PROTOCOL = REPORT / 'protocol.json'
PREFIT = REPORT / 'preflight.json'
OUTPUTS = ROOT / 'runs/s07'
IDENTITY = ROOT / 'research/stages/s02/final/identity_adjudications.csv'
ACTIONS = ROOT / 'research/stages/s02/final/corporate_action_adjudications.csv'


def frozen_materials():
    return [file_info(path) for path in (PROTOCOL, S06, IDENTITY, ACTIONS, ROOT / 'tools/s06_scenarios.py',
            ROOT / 'integration/ledger_adapter.py', ROOT / 'integration/corporate_events_i1.py', Path(__file__),
            ROOT / 'tools/s07/execution.py', ROOT / 'tools/s07/allocation.py', ROOT / 'tools/s07/verify.py',
            ROOT / 'tools/s07/test_allocation.py')]


def inputs(config):
    s06 = load_json(S06)
    assert s06['horizon_sessions'] == 21 and config['development_end'] == s06['development_end']
    calendar, roster, prices, data_files = load_frozen_inputs(s06)
    assert prices.index.max() <= pd.Timestamp(config['development_end'])
    conflicts = pd.read_csv(IDENTITY, dtype=str)
    distributions = pd.read_csv(ACTIONS, parse_dates=['first_regular_way_date'])
    rng = np.random.default_rng(config['path_seed'])
    cases = []
    for origin in config['origins']:
        signal = pd.Timestamp(origin)
        position = calendar.index.get_loc(signal)
        begin = position + 1 - s06['historical_sessions']
        monthly = calendar.loc[(calendar.index < signal) & calendar.is_month_end.astype(bool)].iloc[
            -(config['forecast']['past_monthly_returns'] + 1):]
        assert len(monthly) == 25 and monthly.daily_bar_available_at_utc.lt(calendar.at[signal, 'signal_at_utc']).all()
        names = roster.loc[roster.signal_date.eq(signal)].copy()
        historical = prices.loc[monthly.index, names.provider_ticker]
        daily = prices.iloc[begin:position+1][names.provider_ticker]
        known = historical.notna().all(axis=0) & daily.notna().all(axis=0)
        earliest = min(monthly.index.min(), daily.index.min())
        names = names.loc[names.provider_ticker.isin(known[known].index)]
        for rule in conflicts.itertuples(index=False):
            if earliest < pd.Timestamp(rule.end_date_exclusive):
                names = names.loc[names.security_id.ne(rule.security_id) & names.provider_ticker.ne(rule.reused_symbol)]
        excludes = distributions.loc[distributions.first_regular_way_date.between(earliest, signal), 'security_id']
        names = names.loc[~names.security_id.isin(excludes)]
        assert len(names) >= 200 and names.security_id.is_monotonic_increasing
        history = np.ascontiguousarray(daily[names.provider_ticker].to_numpy())
        history_month = historical[names.provider_ticker].to_numpy()
        means = (history_month[1:] / history_month[:-1] - 1).mean(axis=0)
        (uniform, probabilities), _ = joint_blocks(history, s06['horizon_sessions'],
                                                 s06['recency_half_life_sessions'], s06['common_mean_shrinkage'])
        raw = history[21:] / history[:-21] - 1
        shrinkage = config['forecast']['shrinkage_to_cross_section']
        broad_expected = (1 - shrinkage) * means + shrinkage * means.mean()
        controlled = np.linspace(0, len(names) - 1, config['controlled_names'], dtype=int)
        sampled_expected = (1 - shrinkage) * means[controlled] + shrinkage * means[controlled].mean()
        broad = recenter_returns(raw, probabilities, broad_expected)
        narrow = recenter_returns(raw[:, controlled], probabilities, sampled_expected)
        draw = rng.integers(len(uniform), size=(config['paths_per_origin'], config['steps_per_path']))
        keys = tuple(names.security_id)
        cases.append({'origin': origin, 'keys': keys, 'probabilities': probabilities, 'broad': broad,
                      'narrow': narrow, 'narrow_keys': tuple(keys[i] for i in controlled),
                      'evaluations': 1 + uniform[:, controlled][draw], 'draw': draw,
                      'last_forecast_label': str(monthly.index[-1].date()), 'history_starts': str(earliest.date())})
    return cases, data_files


def grid(config):
    return ([('calendar', method, fee) for method in config['methods'] for fee in (0, config['base_fee_bps'], 50)] +
            [(rule, 'kelly', config['base_fee_bps']) for rule in config['rule_grid'] if rule != 'calendar'] +
            [(rule, 'kelly', fee) for rule in ('band_02', 'utility_5bp') for fee in (0, 50)] +
            [('calendar', 'kelly', fee) for fee in (5, 25)])


def allocate(method, scenarios, probabilities, before, fee, cap, config, *, equity_cap=None):
    result = solve_allocation(method, scenarios, probabilities, cash_return=config['cash_return_per_step'],
                              max_weight=config['equity_cap'] if equity_cap is None else equity_cap, max_risky_weight=cap,
                              gamma=config['markowitz_gamma_for_controls'], current_weights=before, fee_rate=fee)
    if not result.success:
        raise RuntimeError(f'{method}: {result.status}: {result.message}: gap={result.optimality_gap}')
    return result


def broad_allocations(cases, config):
    rows, positions = [], []
    fee = config['base_fee_bps'] / 10000
    for case in cases:
        scenarios, keys, probabilities = (case[field] for field in ('broad', 'keys', 'probabilities'))
        for method in config['methods']:
            result = allocate(method, scenarios, probabilities, np.zeros(len(keys)), fee, config['regular_risky_cap'], config)
            gross = portfolio_gross(scenarios, result.weights, fee_rate=fee)
            rows.append({'origin': case['origin'], 'method': method, 'names': len(keys), 'scenarios': len(scenarios),
                         'last_forecast_label': case['last_forecast_label'], 'history_starts': case['history_starts'],
                         'scenario_sha256': sha256(np.asarray(scenarios, dtype='<f8', order='C').tobytes()).hexdigest(),
                         'sum_equity_postfee': result.weights.sum() / (1 - result.fee_fraction),
                         'max_equity_postfee': result.weights.max() / (1 - result.fee_fraction),
                         'expected_simple': float(probabilities @ gross - 1), 'expected_log': float(probabilities @ np.log(gross)),
                         'min_gross': gross.min(), 'fee_fraction': result.fee_fraction, 'status': result.status,
                         'optimality_gap': result.optimality_gap, 'iterations': result.iterations})
            positions.extend({'origin': case['origin'], 'method': method, 'security_id': key,
                              'weight_pretrade_nav': w} for key, w in zip(keys, result.weights))
    return rows, positions


def simulate(case, path_index, rule_name, method, fee_bps, config):
    keys, scenarios, probabilities = (case[field] for field in ('narrow_keys', 'narrow', 'probabilities'))
    fee = fee_bps / 10000
    rule = config['rule_grid'][rule_name]
    equity_cap = config['equity_cap']
    target_fraction = config.get('target_fraction_of_hard_limits', 1.0)
    rows, trades, positions = [], [], []
    ledger = LedgerAdapter([B.Instrument(key, key) for key in keys], cash=str(config['cash_start']), quantity_mode='fractional')
    opened = [D(config['initial_fixture_price'])] * len(keys)
    cash_opening = D(config['cash_start'])
    run_key = {'origin': case['origin'], 'path': path_index, 'method': method, 'rule': rule_name, 'fee_bps': fee_bps}

    def record_trades(day, phase_name, fees):
        entries = [entry for entry in ledger.journal if entry.when.day == day and isinstance(entry.action, B.Trade)]
        assert abs(sum((entry.action.fee for entry in entries), D(0)) - fees) < D('1e-15')
        for entry in entries:
            order = entry.action
            trades.append({**run_key, 'step': phase_name, 'sequence': entry.when.sequence, 'security_id': order.instrument_id,
                           'qty': str(order.quantity), 'open': str(order.price.value), 'fee': str(order.fee),
                           'cash_delta': str(entry.cash_delta), 'nav_after_trade': str(entry.nav_after.total)})

    for step, factors in enumerate(case['evaluations'][path_index], 1):
        day = date(2030, 1, 2) + timedelta(days=30 * (step - 1))
        cap = config['stress_risky_cap'] if step in config['stress_steps'] else config['regular_risky_cap']
        closed = [price * decimal_from_float(float(factor)) for price, factor in zip(opened, factors)]
        info = {}

        def decide(snapshot):
            before = current_weights(snapshot, keys)
            target = allocate(method, scenarios, probabilities, before, fee, cap * target_fraction, config,
                              equity_cap=equity_cap * target_fraction)
            feasible = executable_batch(snapshot, keys, target.weights, fee, equity_cap, cap)
            before_gross = portfolio_gross(scenarios, before, current_weights=before, fee_rate=fee)
            after_gross = portfolio_gross(scenarios, feasible.weights, current_weights=before, fee_rate=fee)
            gain = (portfolio_objective('kelly', after_gross, probabilities) -
                    portfolio_objective('kelly', before_gross, probabilities))
            assert abs(float(feasible.fees / snapshot.nav) - fee * np.abs(feasible.weights - before).sum()) < 1e-12
            breach = before.max() > equity_cap + 2e-9 or before.sum() > cap + 2e-9
            gate, gap = decide_gate(rule['kind'], rule['threshold'], before, feasible, initial=step == 1,
                                    breach=breach, utility=gain)
            assert not breach or gate == 'risk_override'
            holding = gate.endswith('hold') or gate == 'no_delta'
            fees = D(0) if holding else feasible.fees
            traded = D(0) if holding else feasible.turnover_dollars
            achieved = before if holding else feasible.weights / float(feasible.nav / snapshot.nav)
            assert achieved.max() <= equity_cap + 2e-9 and achieved.sum() <= cap + 2e-9
            info.update(open_nav=snapshot.nav, fees=fees, turnover_dollars=traded, open_cash=snapshot.active_cash,
                        gate=gate, weight_gap=gap, utility_gain=gain, preexisting_breach=breach,
                        max_risky_cap=cap, risk_before=before.sum(), risk_after=achieved.sum(),
                        max_name_after=achieved.max(), solver_status=target.status, solver_message=target.message,
                        solver_gap=target.optimality_gap, solver_iterations=target.iterations, min_proposed_gross=after_gross.min())
            for i, key in enumerate(keys):
                existing = snapshot.positions.get(key, D(0))
                positions.append({**run_key, 'step': step, 'security_id': key, 'open': str(opened[i]),
                                  'close': None, 'before_qty': str(existing),
                                  'target_weight_pretrade_nav': target.weights[i],
                                  'proposal_qty': str(feasible.quantities[i]),
                                  'expected_qty': str(existing if holding else feasible.quantities[i]),
                                  'achieved_weight_postfee': achieved[i]})
            return () if holding else feasible.orders

        snap = ledger.run_day(day, marks(keys, opened, day, B.Phase.OPEN), decide, marks(keys, closed, day, B.Phase.CLOSE))
        record_trades(day, step, info['fees'])
        for item, close in zip(positions[-len(keys):], closed):
            item['close'] = str(close)
            assert snap.positions.get(item['security_id'], D(0)) == D(item['expected_qty'])
        rows.append({**run_key, 'step': step, 'sampled_block': int(case['draw'][path_index, step-1]), **info,
                     'close_cash': snap.active_cash, 'close_nav': snap.nav})
        opened = closed

    terminal = ledger.snapshot().nav
    day += timedelta(days=1)
    final_marks = marks(keys, opened, day, B.Phase.OPEN)
    liquidation = {}

    def liquidate(snapshot):
        closing = executable_batch(snapshot, keys, np.zeros(len(keys)), fee, equity_cap, config['regular_risky_cap'])
        liquidation.update(fees=closing.fees, turnover_dollars=closing.turnover_dollars, nav=closing.nav)
        return closing.orders

    liquidation_snapshot = ledger.run_day(day, final_marks, liquidate, marks(keys, opened, day, B.Phase.CLOSE))
    record_trades(day, 'liquidation', liquidation['fees'])
    assert liquidation_snapshot.nav == liquidation['nav'] and all(not q for q in liquidation_snapshot.positions.values())
    vals = np.r_[float(cash_opening), [float(row['close_nav']) for row in rows]]
    summary = {**run_key, 'close_return': float(terminal / cash_opening - 1),
               'liquidated_return': float(liquidation_snapshot.nav / cash_opening - 1),
               'mean_step_log_growth': float(np.log(vals[-1] / vals[0]) / len(rows)),
               'max_drawdown': float(np.max(1 - vals / np.maximum.accumulate(vals))),
               'total_fees': float(sum(row['fees'] for row in rows)), 'liquidation_fees': float(liquidation['fees']),
               'total_turnover': float(sum(row['turnover_dollars'] / row['open_nav'] for row in rows)),
               'trading_steps': sum(row['turnover_dollars'] > 0 for row in rows),
               'risk_overrides': sum(row['gate'] == 'risk_override' for row in rows),
               'holds': sum(row['gate'].endswith('hold') for row in rows), 'terminal_nav': str(terminal),
               'liquidated_nav': str(liquidation_snapshot.nav)}
    return summary, rows, trades, positions


def run(out, config, cases, source_files):
    assert config['cash_return_per_step'] == 0.0 and len(set(grid(config))) == 23
    out.mkdir(parents=True)
    receipt = load_json(ROOT / 'research/contracts/experiment_template.json')
    receipt.update(run_id=out.name, status='started', question_id='S07', stage='synthetic_control',
                   protocol_id=config['id'], reason_for_run=config['scope'], seed=config['path_seed'],
                   configuration=config, data_period=[min(case['history_starts'] for case in cases),
                                                       config['development_end']],
                   input_hashes=source_files, code_version_or_hash=frozen_materials(),
                   versions={'numpy': np.__version__, 'pandas': pd.__version__, 'scipy': scipy.__version__})
    save_json(out / 'run.json', receipt)
    try:
        broad, targets = broad_allocations(cases, config)
        pd.DataFrame(broad).to_csv(out / 'broad.csv', index=False)
        pd.DataFrame(targets).to_csv(out / 'broad_positions.csv', index=False)
        summary, decisions, trades, positions = [], [], [], []
        for case in cases:
            for path_index in range(config['paths_per_origin']):
                print(case['origin'], path_index, flush=True)
                for rule, method, fee in grid(config):
                    try:
                        result, trace, fills, quantities = simulate(case, path_index, rule, method, fee, config)
                    except Exception:
                        receipt['failed_configuration'] = [case['origin'], path_index, method, rule, fee]
                        raise
                    summary.append(result)
                    decisions.extend(trace)
                    trades.extend(fills)
                    positions.extend(quantities)
        pd.DataFrame(summary).to_csv(out / 'paths.csv', index=False)
        pd.DataFrame(decisions).to_csv(out / 'decisions.csv', index=False)
        pd.DataFrame(trades).to_csv(out / 'trades.csv', index=False)
        pd.DataFrame(positions).to_csv(out / 'positions.csv', index=False)
        combined = pd.DataFrame(summary).groupby(['method', 'rule', 'fee_bps'], sort=False)
        metrics = combined.agg(paths=('close_return', 'size'), avg_close_return=('close_return', 'mean'),
                               avg_liquidated_return=('liquidated_return', 'mean'), avg_max_drawdown=('max_drawdown', 'mean'),
                               avg_fees=('total_fees', 'mean'), avg_turnover=('total_turnover', 'mean'),
                               avg_trading_steps=('trading_steps', 'mean'), risk_overrides=('risk_overrides', 'sum'),
                               holds=('holds', 'sum'))
        metrics.to_csv(out / 'summary.csv')
        receipt.update(status='complete', metrics={'broad_joint_allocations': len(broad), 'policy_paths': len(summary),
                       'decisions': len(decisions), 'fills_including_liquidation': len(trades), 'positions_checked': len(positions),
                       'overrides': sum(row['risk_overrides'] for row in summary), 'reserved_outcomes_read': False})
    except Exception:
        receipt.update(status='failed', errors=[format_exc()])
        raise
    finally:
        receipt['outputs'] = [file_info(path) for path in sorted(out.glob('*.csv'))]
        save_json(out / 'run.json', receipt)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('freeze', 'run'))
    args = parser.parse_args()
    config = load_json(PROTOCOL)
    with threadpool_limits(1):
        cases, receipts = inputs(config)
        frozen = {'inputs': receipts, 'materials': frozen_materials(), 'protocol_id': config['id']}
        if args.action == 'freeze':
            if PREFIT.exists():
                raise FileExistsError('S07 preflight already frozen')
            frozen['prepared_at_utc'] = pd.Timestamp.now(tz='UTC').isoformat()
            save_json(PREFIT, frozen)
            return
        prefit = load_json(PREFIT)
        assert all(prefit[key] == value for key, value in frozen.items())
        number = len(list(OUTPUTS.glob('run[0-9][0-9]'))) + 1
        run(OUTPUTS / f'run{number:02d}', config, cases, receipts)


if __name__ == '__main__':
    main()
