"""Дневная калибровка календаря SPY до 2011 года и независимый календарный тест."""

from argparse import ArgumentParser
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal as D, localcontext
import json
from pathlib import Path
import sys

import numpy as np

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
if (REPO / 'tools/s09/conditional_path_2020.py').is_file():
    sys.path.insert(0, str(REPO))
CALENDAR = HERE.parent / 'goal_calendar'
if not (CALENDAR / 'calendar_experiment.py').is_file():
    CALENDAR = HERE.parent / 'calendar'
sys.path.insert(0, str(CALENDAR))
from calendar_experiment import PROTOCOL as CALENDAR_PROTOCOL, calendar_candidates
from transfer_experiment import BASE, Game, MODEL, PROTOCOL as MARKET_PROTOCOL, freeze_original
from daily_spy import (
    BAND, CAPITAL_TAX, DEPOSIT, FEE, INITIAL, WITHHOLDING, Tape, csv_rows, digest, make_chooser, simulate,
)

PROTOCOL = HERE / 'protocol.json'


def uniquely_index(rows, field):
    indexed = {row[field]: row for row in rows}
    if len(indexed) != len(rows) or list(indexed) != sorted(indexed):
        raise ValueError(f'Ключ {field} должен быть уникальным и идти по порядку')
    return indexed


def load_period(folder, start, end, evaluate_real):
    sources = [folder / f'{name}.csv' for name in ('prices', 'dividends', 'cpi_as_of')]
    prices, dividends, as_of = (csv_rows(path) for path in sources)
    market = uniquely_index(prices, 'date')
    assert (min(market), max(market)) == (start, end)
    assert all(D(row['close_usd']) > 0 and int(row['provider_volume']) >= 0
               and datetime.fromisoformat(row['known_close_at_utc']).date().isoformat() == day
               for day, row in market.items())
    month_end = {day[:7]: day for day in market}
    signals = tuple(month_end.values())
    events = uniquely_index(dividends, 'ex_date')
    assert all(start <= ex <= end and ex in market and row['cusip'] == '78462F103'
               and row['pay_date'] >= ex and D(row['gross_dividend_per_share']) > 0 for ex, row in events.items())
    releases = uniquely_index(as_of, 'as_of')
    assert set(releases) == set(signals)
    assert all(row['observation_month'] < signal[:7] and D(row['index']) > 0
               and date.fromisoformat(row['vintage_date']) < date.fromisoformat(signal)
               for signal, row in releases.items())
    actual = {}
    if evaluate_real:
        actual_file = folder / 'cpi_actual.csv'
        values = uniquely_index(csv_rows(actual_file), 'observation_month')
        assert set(values) == set(month_end) and all(D(row['index']) > 0 for row in values.values())
        actual = {month: D(row['index']) for month, row in values.items()}
        sources.append(actual_file)
    return Tape(market, events, signals, {s: D(row['index']) for s, row in releases.items()}, actual,
                {source.name: digest(source) for source in sources})


def window(tape, start, end, months):
    signals = tuple(day for day in tape.signals if start <= day <= end)
    assert (signals[0], signals[-1]) == (start, end) and len(signals) == months + 1
    return Tape(
        {day: row for day, row in tape.market.items() if start <= day <= end},
        {day: row for day, row in tape.dividends.items() if start < day <= end},
        signals,
        {day: tape.known_cpi[day] for day in signals},
        {day[:7]: tape.actual_cpi[day[:7]] for day in signals} if tape.actual_cpi else {},
        tape.receipts,
    )


def yearly_stock_fraction(book):
    values = defaultdict(list)
    for day in book['days'][1:]:
        values[day['date'][:4]].append(day['equity_usd'] / day['nav_usd'])
    return [100 * sum(shares) / len(shares) for shares in values.values()]


def risk(book):
    return {
        'mean_stock_pct': 100 * book['mean_equity_fraction'],
        'daily_drawdown_pct': 100 * book['flow_neutral_drawdown'],
        'yearly_stock_pct': yearly_stock_fraction(book),
    }


def pooled_risk(books):
    return {
        'mean_stock_pct': sum(b['mean_stock_pct'] for b in books) / len(books),
        'daily_drawdown_pct': max(b['daily_drawdown_pct'] for b in books),
        'yearly_stock_pct': [sum(values) / len(values) for values in zip(*(b['yearly_stock_pct'] for b in books), strict=True)],
    }


def match(calendar, dynamic, plan):
    exposure = calendar['mean_stock_pct'] - dynamic['mean_stock_pct']
    drawdown = calendar['daily_drawdown_pct'] - dynamic['daily_drawdown_pct']
    yearly = [a - b for a, b in zip(calendar['yearly_stock_pct'], dynamic['yearly_stock_pct'], strict=True)]
    distance = max(abs(exposure) / plan['max_exposure_gap_pp'], abs(drawdown) / plan['max_drawdown_gap_pp'],
                   max(calendar['daily_drawdown_pct'], dynamic['daily_drawdown_pct']) / plan['max_drawdown_pct'])
    return {
        'calendar_minus_dynamic_exposure_pp': exposure,
        'calendar_minus_dynamic_drawdown_pp': drawdown,
        'calendar_minus_dynamic_yearly_exposure_pp': yearly,
        'max_yearly_gap_pp': max(map(abs, yearly)),
        'yearly_rms_gap_pp': (sum(x*x for x in yearly) / len(yearly)).sqrt(),
        'risk_distance': distance,
        'passes_risk_gate': distance <= 1,
        'passes_yearly_gate': max(map(abs, yearly)) <= plan['max_yearly_exposure_gap_pp'],
    }


def calendar_chooser(game, actions, units, budget):
    schedule = [np.broadcast_to(np.uint8(q), action.shape) for q, action in zip(units, actions, strict=True)]
    return make_chooser(game, schedule, budget)


def boundary(tape, day):
    return {
        'date': day, 'close_usd': D(tape.market[day]['close_usd']),
        'known_close_at_utc': datetime.fromisoformat(tape.market[day]['known_close_at_utc']).isoformat(),
        'known_cpi': tape.known_cpi[day],
    }


def calibrate(tape, game, actions, plan, budget):
    ends = {int(day[:4]): day for day in tape.signals if day[5:7] == '12'}
    windows = [window(tape, ends[year], ends[year + 5], plan['months']) for year in plan['calibration_opening_years']]
    selector = make_chooser(game, actions, budget)
    baseline = [risk(simulate(w, selector, evaluate_real=False)) for w in windows]
    baseline_risk = pooled_risk(baseline)
    grid = calendar_candidates(game.levels, json.loads(CALENDAR_PROTOCOL.read_text()))
    selected, best_key, count, profile_count = None, None, 0, 0
    closest_drawdown_at_stock = []
    for units, parameters in grid.items():
        chooser = calendar_chooser(game, actions, units, budget)
        books = [risk(simulate(w, chooser, evaluate_real=False)) for w in windows]
        aggregate = pooled_risk(books)
        gates = match(aggregate, baseline_risk, plan)
        if abs(gates['calendar_minus_dynamic_exposure_pp']) <= plan['max_exposure_gap_pp']:
            closest_drawdown_at_stock.append(aggregate['daily_drawdown_pct'])
        count += gates['passes_risk_gate']
        profile_count += gates['passes_risk_gate'] and gates['passes_yearly_gate']
        scores = (gates['yearly_rms_gap_pp'], gates['risk_distance'])
        ranking = (0, *scores, units) if gates['passes_risk_gate'] else (1, *reversed(scores), units)
        if best_key is None or ranking < best_key:
            selected = (units, parameters, books, aggregate, gates)
            best_key = ranking
    units, parameters, books, aggregate, gates = selected
    return {
        'selection_candidates': len(grid), 'risk_matched_candidates': count, 'risk_and_profile_matched_candidates': profile_count,
        'calibration_stock_matched_calendar_drawdown_range_pct':
            [min(closest_drawdown_at_stock), max(closest_drawdown_at_stock)] if closest_drawdown_at_stock else None,
        'schedule_units': list(units), 'schedule_shape': parameters,
        'pooled_dynamic': baseline_risk, 'pooled_calendar': aggregate, 'pooled_match': gates,
        'windows': [{'start': w.signals[0], 'end': w.signals[-1], 'daily_closes': len(w.market),
                     'dynamic': bd, 'calendar': bc, 'match': match(bc, bd, plan)}
                    for w, bd, bc in zip(windows, baseline, books, strict=True)],
    }


def result_metrics(book, goal):
    return {
        **risk(book),
        'nominal_contributions_usd': book['nominal_contributions'],
        'real_contributions_usd': book['real_deposits_usd'],
        'real_terminal_usd': book['terminal_real_usd'],
        'real_shortfall_usd': max(D(0), goal - book['terminal_real_usd']),
        'real_conditional_exit_usd': book['hypothetical_exit']['real_net_nav_usd'] if book['hypothetical_exit'] else None,
        'goal_met_at_mark': book['goal_met'],
        'nominal_fees_usd': book['broker_fees_usd'],
        'filled_purchases': sum(fill['shares'] > 0 for fill in book['fills']),
        'filled_sales': sum(fill['shares'] < 0 for fill in book['fills']),
        'execution_misses': book['execution_failures'],
        'closing_dividend_receivable_usd': book['days'][-1]['dividend_receivable'],
        'closing_sales_receivable_usd': book['days'][-1]['sales_receivable'],
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('phase', choices=('calibrate', 'test'))
    parser.add_argument('--inputs', type=Path, required=True)
    parser.add_argument('--calibration', type=Path, default=HERE / 'calibration.json')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    plan = json.loads(PROTOCOL.read_text(), parse_float=D)
    market = json.loads(MARKET_PROTOCOL.read_text())
    assert (plan['initial_usd'], plan['reference_monthly_contribution_usd'], plan['fee_per_side'], plan['limit_offset'],
            plan['payout_withholding'], plan['annual_realized_gain_rate']) == (INITIAL, DEPOSIT, FEE, BAND, WITHHOLDING, CAPITAL_TAX)
    assert (plan['months'], plan['goal_real_usd'], plan['maximum_target_stock_real_usd']) == (
        market['months'], market['goal_real_usd'], market['max_target_stock_usd'])
    game = Game.from_plan(json.loads((MODEL / 'protocol.json').read_text()))
    metadata = {
        'study_sha256': digest(PROTOCOL), 'solver_sha256': digest(MODEL / 'goal_game.py'),
        'calendar_family_sha256': digest(CALENDAR_PROTOCOL), 'market_protocol_sha256': digest(MARKET_PROTOCOL),
    }
    budget = market['miss_budget']
    actions = freeze_original(game, market, policy_names=(BASE,))[BASE]
    with localcontext() as money:
        money.prec = 42
        if args.phase == 'calibrate':
            tape = load_period(args.inputs, plan['calibration_first_close'], plan['calibration_last_close'], False)
            cuts = calibrate(tape, game, actions, plan, budget)
            evidence = {**metadata, 'boundary': boundary(tape, plan['calibration_last_close']), 'inputs_sha256': tape.receipts,
                        'first_close': tape.signals[0], 'last_close': tape.signals[-1], 'daily_closes': len(tape.market), **cuts}
            output = args.output if args.output is not None else args.calibration
        else:
            cal = json.loads(args.calibration.read_text(), parse_float=D)
            assert all(cal[k] == v for k, v in metadata.items())
            units = cal['schedule_units']
            assert tuple(units) in calendar_candidates(game.levels, json.loads(CALENDAR_PROTOCOL.read_text()))
            tape = load_period(args.inputs, plan['test_first_close'], plan['test_last_close'], True)
            previous = {**cal['boundary'], 'close_usd': D(cal['boundary']['close_usd']), 'known_cpi': D(cal['boundary']['known_cpi'])}
            assert previous == boundary(tape, plan['test_first_close'])
            assert len(tape.signals) == plan['months'] + 1
            goal = D(plan['goal_real_usd'])
            dynamic = result_metrics(simulate(tape, make_chooser(game, actions, budget), goal=goal), goal)
            calendar = result_metrics(simulate(tape, calendar_chooser(game, actions, units, budget), goal=goal), goal)
            assert (dynamic['nominal_contributions_usd'], dynamic['real_contributions_usd']) == (
                calendar['nominal_contributions_usd'], calendar['real_contributions_usd'])
            gates = match(calendar, dynamic, plan)
            evidence = {
                **metadata, 'calibration_receipt_sha256': digest(args.calibration), 'inputs_sha256': tape.receipts,
                'first_close': tape.signals[0], 'last_close': tape.signals[-1], 'daily_closes': len(tape.market),
                'schedule_units': units, 'dynamic': dynamic, 'calendar': calendar, 'test_match': gates,
                'test_comparable': gates['passes_risk_gate'] and gates['passes_yearly_gate'],
                'calibration_comparable': cal['pooled_match']['passes_risk_gate'] and cal['pooled_match']['passes_yearly_gate'],
                'dynamic_minus_calendar_terminal_usd': dynamic['real_terminal_usd'] - calendar['real_terminal_usd'],
                'dynamic_minus_calendar_shortfall_usd': dynamic['real_shortfall_usd'] - calendar['real_shortfall_usd'],
            }
            output = args.output if args.output is not None else HERE / 'holdout.json'
    rendered = json.dumps(evidence, ensure_ascii=False, default=str, indent=2, allow_nan=False) + '\n'
    if args.check:
        assert output.read_text() == rendered
    else:
        output.write_text(rendered)


if __name__ == '__main__':
    main()
