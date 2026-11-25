"""Ранний подбор общего профиля доли SPY и отдельное пятилетнее сравнение."""

from argparse import ArgumentParser
from decimal import Decimal as D, localcontext
from itertools import accumulate
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
EARLY = HERE.parent / 'goal_early_spy'
if not (EARLY / 'early_experiment.py').is_file():
    EARLY = HERE.parent / 'early_spy'
PROTECTION = HERE.parent / 'goal_drawdown'
if not (PROTECTION / 'drawdown_guard.py').is_file():
    PROTECTION = HERE.parent / 'drawdown'
sys.path[:0] = [str(EARLY), str(PROTECTION)]
from early_experiment import boundary, load_period, match, pooled_risk, result_metrics, risk, window
from transfer_experiment import BASE, Game, MODEL, PROTOCOL as MARKET_PROTOCOL, freeze_original
from daily_spy import FEE, digest, make_chooser, simulate, stock_order
from drawdown_guard import Guard, guard_daily
from profile_order import choose_profile

PROTOCOL = HERE / 'protocol.json'


def candidate_profiles(early_exposure_pct, scales):
    profiles = {}
    for scale in scales:
        centres = tuple(accumulate((D(int(pct * scale)) / 100 for pct in early_exposure_pct), min))
        profiles[centres] = scale
    return profiles


def portfolio_rules(centres, setup, plan, market, baseline):
    settings = (centres, plan['annual_profile_half_width_pp'] / 100, D(market['max_target_stock_usd']),
                setup, stock_order)
    return {
        'dynamic': choose_profile(*settings, dynamic_preference=baseline),
        'calendar': choose_profile(*settings),
    }


def run_books(tape, rules, goal, *, evaluate_real=True):
    books = {}
    for key, choice in rules.items():
        book = simulate(tape, choice, goal=goal, evaluate_real=evaluate_real)
        assert all(order['shares'] == order['planned_share_delta'] for order in book['orders'])
        books[key] = book
    return books


def calibrate(tape, game, setup, plan, market, baseline):
    ends = {int(day[:4]): day for day in tape.signals if day[5:7] == '12'}
    windows = [window(tape, ends[y], ends[y + 5], plan['months']) for y in plan['calibration_opening_years']]
    no_profile = guard_daily(baseline, game, setup, stock_order)
    anchor = pooled_risk([risk(simulate(w, no_profile, evaluate_real=False)) for w in windows])
    profiles = candidate_profiles(anchor['yearly_stock_pct'], plan['profile_scales'])
    outcomes = []
    selected, best_key = None, None
    for centres, scale in profiles.items():
        rules = portfolio_rules(centres, setup, plan, market, baseline)
        pairs = [run_books(w, rules, plan['goal_real_usd'], evaluate_real=False) for w in windows]
        by_rule = {key: [risk(pair[key]) for pair in pairs] for key in rules}
        risks = {key: pooled_risk(values) for key, values in by_rule.items()}
        gates = match(risks['calendar'], risks['dynamic'], plan)
        passed = gates['passes_risk_gate'] and gates['passes_yearly_gate']
        distance = max(gates['risk_distance'], gates['max_yearly_gap_pp'] / plan['max_yearly_exposure_gap_pp'])
        row = {
            'centres': centres, 'scale': scale, 'pooled_risk': risks, 'match': gates,
            'passes_all_gates': passed,
        }
        outcomes.append(row)
        ranking = (0, -scale, distance, centres) if passed else (1, distance, -scale, centres)
        if best_key is None or ranking < best_key:
            selected, best_key = row, ranking
    return {
        'calibration_first_close': tape.signals[0], 'calibration_last_close': tape.signals[-1],
        'boundary': boundary(tape, tape.signals[-1]), 'inputs_sha256': tape.receipts,
        'anchor_guarded_dynamic_risk': anchor,
        'calibration_windows': [[w.signals[0], w.signals[-1]] for w in windows],
        'candidates_evaluated': len(outcomes), 'candidates_passing': sum(row['passes_all_gates'] for row in outcomes),
        'selected_profile': selected, 'candidates': outcomes,
    }


def observed_profile(book, centres, half_width):
    years = list(dict.fromkeys(row['date'][:4] for row in book['days'][1:]))
    indices = {year: i for i, year in enumerate(years)}
    counts = [[0, 0] for _ in centres]
    for row in book['days'][1:]:
        i = indices[row['date'][:4]]
        ratio = row['equity_usd'] / row['nav_usd']
        counts[i][0] += 1
        counts[i][1] += abs(ratio - centres[i]) > half_width
    return {
        'signal_requests_clipped_to_profile': sum(o['profile_clipped_original_target'] for o in book['orders']),
        'signals_guard_reduced_order': sum(o['profile_guard_reduced_order'] for o in book['orders']),
        'signals_lower_edge_unreachable': sum(o['profile_lower_not_reached'] for o in book['orders']),
        'signals_guard_no_admissible_order': sum(o['profile_guard_no_admissible_order'] for o in book['orders']),
        'daily_outside_corridor_by_year': [{'year': year, 'sessions': n, 'outside_sessions': bad}
                                           for year, (n, bad) in zip(years, counts, strict=True)],
    }


def test(tape, setup, plan, market, baseline, receipt):
    centres = tuple(D(value) for value in receipt['selected_profile']['centres'])
    rules = portfolio_rules(centres, setup, plan, market, baseline)
    books = run_books(tape, rules, D(plan['goal_real_usd']))
    d, c = (books[key] for key in ('dynamic', 'calendar'))
    assert d['nominal_contributions'] == c['nominal_contributions'] and d['real_deposits_usd'] == c['real_deposits_usd']
    gates = match(risk(c), risk(d), plan)
    results = {key: {**result_metrics(book, D(plan['goal_real_usd'])),
                    'observed_profile': observed_profile(book, centres, plan['annual_profile_half_width_pp'] / 100)}
               for key, book in books.items()}
    return {
        'test_first_close': tape.signals[0], 'test_last_close': tape.signals[-1], 'daily_closes': len(tape.market),
        'inputs_sha256': tape.receipts, 'centres': centres, 'test_match': gates,
        'test_comparable': gates['passes_risk_gate'] and gates['passes_yearly_gate'],
        'calibration_comparable': receipt['selected_profile']['passes_all_gates'],
        'results': results,
        'different_submitted_quantity_signals': sum(a['shares'] != b['shares']
                                                    for a, b in zip(d['orders'], c['orders'], strict=True)),
        'dynamic_minus_calendar_real_terminal_usd': d['terminal_real_usd'] - c['terminal_real_usd'],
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
    setup = Guard.from_plan(json.loads((PROTECTION / 'protocol.json').read_text(), parse_float=D))
    assert 100 * setup.cap == plan['max_drawdown_pct'] and setup.fee == FEE
    assert setup.budget == market['miss_budget'] and (plan['months'], plan['goal_real_usd']) == (
        market['months'], market['goal_real_usd'])
    game = Game.from_plan(json.loads((MODEL / 'protocol.json').read_text()))
    actions = freeze_original(game, market, policy_names=(BASE,))[BASE]
    baseline = make_chooser(game, actions, setup.budget)
    meta = {
        'study_sha256': digest(PROTOCOL), 'engine_sha256': digest(EARLY / 'daily_spy.py'),
        'guard_sha256': digest(PROTECTION / 'drawdown_guard.py'), 'guard_protocol_sha256': digest(PROTECTION / 'protocol.json'),
        'order_rule_sha256': digest(HERE / 'profile_order.py'), 'solver_sha256': digest(MODEL / 'goal_game.py'),
        'selector_sha256': digest(Path(__file__)),
    }
    with localcontext() as arithmetic:
        arithmetic.prec = 42
        if args.phase == 'calibrate':
            tape = load_period(args.inputs, plan['calibration_first_close'], plan['calibration_last_close'], False)
            evidence = {**meta, **calibrate(tape, game, setup, plan, market, baseline)}
            path = args.output or args.calibration
        else:
            receipt = json.loads(args.calibration.read_text(), parse_float=D)
            assert all(receipt[key] == value for key, value in meta.items())
            tape = load_period(args.inputs, plan['test_first_close'], plan['test_last_close'], True)
            prior = {**receipt['boundary'], 'close_usd': D(receipt['boundary']['close_usd']),
                     'known_cpi': D(receipt['boundary']['known_cpi'])}
            assert len(tape.signals) == plan['months'] + 1 and prior == boundary(tape, tape.signals[0])
            evidence = {**meta, 'calibration_receipt_sha256': digest(args.calibration), **test(tape, setup, plan, market, baseline, receipt)}
            path = args.output or HERE / 'holdout.json'
    payload = json.dumps(evidence, indent=2, default=str, ensure_ascii=False, allow_nan=False) + '\n'
    if args.check:
        assert path.read_text() == payload
    else:
        path.write_text(payload)


if __name__ == '__main__':
    main()
