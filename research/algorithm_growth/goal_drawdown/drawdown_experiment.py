"""Подбор защищенной календарной квоты и отложенный тест SPY 1995–1999."""

from argparse import ArgumentParser
from dataclasses import replace
from decimal import Decimal as D, localcontext
import json
from pathlib import Path
import sys

import numpy as np

HERE = Path(__file__).resolve().parent
EARLY = HERE.parent / 'goal_early_spy'
if not (EARLY / 'early_experiment.py').is_file():
    EARLY = HERE.parent / 'early_spy'
sys.path.insert(0, str(EARLY))
from early_experiment import CALENDAR_PROTOCOL, calendar_chooser, calendar_candidates, load_period, match, result_metrics
from calendar_experiment import distance, risk
from transfer_experiment import BASE, Game, MODEL, PROTOCOL as MARKET_PROTOCOL, freeze_original, macro_scenarios
from daily_spy import FEE, csv_rows, digest, make_chooser, simulate, stock_order
from drawdown_guard import Guard, guard_daily
from protected_monthly import replay

PROTOCOL = HERE / 'protocol.json'


def early_monthly(path, plan, setup):
    data = csv_rows(path)
    months = [f'1993-{m:02d}' for m in range(2, 13)] + [f'1994-{m:02d}' for m in range(1, 12)]
    assert (months[0], months[-1]) == (plan['calibration_first_return'], plan['calibration_last_return'])
    if [row['month'] for row in data] != months:
        raise ValueError('Ожидаются 22 наблюдения SPY с февраля 1993 по ноябрь 1994')
    values = np.array([[float(row['real_total_return']), float(row['nominal_price_return'])] for row in data])
    if not np.isfinite(values).all() or not ((1 + values[:, 0] >= float(setup.low)) & (1 + values[:, 0] <= float(setup.high))).all():
        raise ValueError('Донорский ряд выходит за заранее утвержденный диапазон сценариев')
    return values


def protection_counts(trace):
    return {key: trace[key] for key in ('signals_overridden', 'signals_with_no_admissible_action',
                                        'monthly_paths_over_cap', 'returns_outside_support',
                                        'wealth_grid_clips', 'effective_refusals')}


def select_calendar(game, market, plan, setup, policy, monthly):
    rows = macro_scenarios(
        f"empirical_block_{plan['calibration_block_months']}", game, monthly, plan['months'],
        plan['calibration_paths'], plan['calibration_seed'],
    )
    target = replay(game, plan, rows, setup, policy=policy)
    target_risk = risk(target, market)
    thresholds = {
        'max_exposure_gap_pp': plan['max_exposure_gap_pp'],
        'max_drawdown_p95_gap_pp': plan['max_drawdown_gap_pp'],
        'max_drawdown_p95_pct': float(100 * setup.cap),
        'max_yearly_exposure_gap_pp': plan['max_yearly_exposure_gap_pp'],
    }
    candidates = calendar_candidates(game.levels, json.loads(CALENDAR_PROTOCOL.read_text()))
    winner, best_key, count, annual_count = None, None, 0, 0
    for q, shape in candidates.items():
        book = replay(game, plan, rows, setup, calendar=q)
        book_risk = risk(book, market)
        gates = distance(book_risk, target_risk, thresholds)
        count += gates['passes_risk_gate']
        annual_count += gates['passes_risk_gate'] and gates['passes_annual_profile_gate']
        rms, worst = gates['annual_exposure_rms_gap_pp'], gates['max_standardised_risk_distance']
        score = (0, rms, worst, q) if gates['passes_risk_gate'] else (1, worst, rms, q)
        if best_key is None or score < best_key:
            winner, best_key = (q, shape, book, book_risk, gates), score
    q, shape, book, book_risk, gates = winner
    stress = {
        'dynamic': protection_counts(replay(game, plan, rows, setup, policy=policy, block=True)),
        'calendar': protection_counts(replay(game, plan, rows, setup, calendar=q, block=True)),
    }
    return {
        'calendar_schedule_units': list(q), 'calendar_shape': shape,
        'candidate_count': len(candidates), 'risk_matched_candidates': count, 'risk_and_yearly_matched_candidates': annual_count,
        'dynamic_risk': target_risk, 'calendar_risk': book_risk, 'calibration_match': gates,
        'full_execution_protection': {'dynamic': protection_counts(target), 'calendar': protection_counts(book)},
        'two_blocked_months_diagnostic': stress,
    }


def total_cash_payouts(tape):
    payouts = {}
    for day, row in tape.dividends.items():
        total = D(row['gross_cash_distribution_per_share'])
        assert total >= D(row['gross_dividend_per_share'])
        payouts[day] = {**row, 'gross_dividend_per_share': str(total)}
    return replace(tape, dividends=payouts)


def daily_report(book, setup, plan):
    peak = D(1)
    first_breach = None
    for row in book['days']:
        peak = max(peak, row['unit_index'])
        if 1 - row['unit_index'] / peak > setup.cap and first_breach is None:
            first_breach = row['date']
    return {
        **result_metrics(book, D(plan['goal_real_usd'])),
        'first_day_over_drawdown_cap': first_breach,
        'guarded_signals_overridden': sum(bool(o.get('guard_overrode')) for o in book['orders']),
        'guarded_signals_infeasible': sum(bool(o.get('guard_no_admissible_order')) for o in book['orders']),
        'overridden_signal_days': [o['signal'] for o in book['orders'] if o.get('guard_overrode')],
        'infeasible_signal_days': [o['signal'] for o in book['orders'] if o.get('guard_no_admissible_order')],
        'nominal_total_capital_gain_tax_usd': sum(t['capital_gain_tax'] for t in book['taxes']),
    }


def historical(game, plan, setup, policy, schedule, raw):
    tape = total_cash_payouts(raw)
    dynamic = make_chooser(game, policy, setup.budget)
    calendar = calendar_chooser(game, policy, schedule, setup.budget)
    with localcontext() as arithmetic:
        arithmetic.prec = 42
        books = {
            'guarded_dynamic': simulate(tape, guard_daily(dynamic, game, setup, stock_order), goal=D(plan['goal_real_usd'])),
            'guarded_calendar': simulate(tape, guard_daily(calendar, game, setup, stock_order), goal=D(plan['goal_real_usd'])),
            'unguarded_dynamic_diagnostic': simulate(tape, dynamic, goal=D(plan['goal_real_usd'])),
        }
        report = {key: daily_report(book, setup, plan) for key, book in books.items()}
        assert len({book['nominal_contributions_usd'] for book in report.values()}) == 1
        first, second = (report[key] for key in ('guarded_dynamic', 'guarded_calendar'))
        gates = match(second, first, {**plan, 'max_drawdown_pct': 100 * setup.cap})
        return {
            'book_results': report, 'test_match': gates,
            'test_comparable': gates['passes_risk_gate'] and gates['passes_yearly_gate'],
            'dynamic_minus_calendar_real_terminal_usd': first['real_terminal_usd'] - second['real_terminal_usd'],
            'dynamic_minus_calendar_real_shortfall_usd': first['real_shortfall_usd'] - second['real_shortfall_usd'],
        }


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument('phase', choices=('calibrate', 'test'))
    cli.add_argument('--inputs', type=Path, required=True)
    cli.add_argument('--calibration', type=Path, default=HERE / 'calibration.json')
    cli.add_argument('--output', type=Path)
    cli.add_argument('--check', action='store_true')
    args = cli.parse_args()
    plan = json.loads(PROTOCOL.read_text(), parse_float=D)
    market = json.loads(MARKET_PROTOCOL.read_text())
    setup = Guard.from_plan(plan)
    assert setup.fee == FEE and setup.budget == market['miss_budget']
    assert (plan['months'], plan['initial_real_usd'], plan['reference_monthly_deposit_usd'], plan['goal_real_usd']) == (
        market['months'], market['initial_real_usd'], market['monthly_real_contribution_usd'], market['goal_real_usd'])
    game = Game.from_plan(json.loads((MODEL / 'protocol.json').read_text()))
    policy = freeze_original(game, market, policy_names=(BASE,))[BASE]
    hashes = {
        'study_sha256': digest(PROTOCOL), 'ledger_sha256': digest(EARLY / 'daily_spy.py'),
        'calendar_family_sha256': digest(CALENDAR_PROTOCOL), 'frozen_solver_sha256': digest(MODEL / 'goal_game.py'),
        'guard_sha256': digest(HERE / 'drawdown_guard.py'), 'calibration_book_sha256': digest(HERE / 'protected_monthly.py'),
    }
    if args.phase == 'calibrate':
        donors = early_monthly(args.inputs, plan, setup)
        results = select_calendar(game, market, plan, setup, policy, donors)
        evidence = {**hashes, 'calibration_monthly_input_sha256': digest(args.inputs), 'donor_months': len(donors), **results}
        path = args.output or args.calibration
    else:
        calibration = json.loads(args.calibration.read_text())
        assert all(calibration[k] == v for k, v in hashes.items())
        schedule = calibration['calendar_schedule_units']
        assert tuple(schedule) in calendar_candidates(game.levels, json.loads(CALENDAR_PROTOCOL.read_text()))
        tape = load_period(args.inputs, plan['test_first_close'], plan['test_last_close'], True)
        assert len(tape.signals) == plan['months'] + 1
        results = historical(game, plan, setup, policy, schedule, tape)
        cal_gates = calibration['calibration_match']
        evidence = {
            **hashes, 'calibration_receipt_sha256': digest(args.calibration), 'calendar_schedule_units': schedule,
            'first_close': tape.signals[0], 'last_close': tape.signals[-1], 'daily_closes': len(tape.market),
            'inputs_sha256': tape.receipts, 'calibration_comparable': cal_gates['passes_risk_gate'] and cal_gates['passes_annual_profile_gate'],
            **results,
        }
        path = args.output or HERE / 'holdout.json'
    rendered = json.dumps(evidence, indent=2, default=str, ensure_ascii=False, allow_nan=False) + '\n'
    if args.check:
        assert rendered == path.read_text()
    else:
        path.write_text(rendered)


if __name__ == '__main__':
    main()
