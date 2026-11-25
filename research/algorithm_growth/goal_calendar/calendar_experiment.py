"""Сравнение замороженного DP с календарной квотой и фиксированным входом NAV."""

from argparse import ArgumentParser
import json
from pathlib import Path
import sys

import numpy as np

HERE = Path(__file__).resolve().parent
TRANSFER = HERE.parent / 'goal_transfer'
if not (TRANSFER / 'transfer_experiment.py').is_file():
    TRANSFER = HERE.parent / 'transfer'
sys.path.insert(0, str(TRANSFER))
from transfer_experiment import (
    BASE, Game, MODEL, PROTOCOL as MARKET_PROTOCOL, digest, freeze_original, ledger,
    macro_scenarios, mean_and_mc_interval, monthly_input, summary,
)

PROTOCOL = HERE / 'protocol.json'


def calendar_candidates(levels, plan):
    months = plan['months']
    remaining = 1. - np.arange(months) / (months - 1)
    candidates = {}
    for start in range(levels):
        candidates[(start,) * months] = {'constant_units': start}
        for end in range(start):
            for switch in plan['calendar_step_months']:
                units = (start,) * switch + (end,) * (months - switch)
                candidates.setdefault(units, {'initial_units': start, 'final_units': end, 'first_lower_month': switch + 1})
            for power in plan['calendar_curve_powers']:
                curve = end + (start - end) * remaining**power
                units = tuple(np.floor(curve + .5 + 1e-12).astype(int).tolist())
                candidates.setdefault(units, {'initial_units': start, 'final_units': end, 'power': power})
    return candidates


def risk(trace, market):
    return {
        'mean_exposure_pct': float(100 * trace['exposure'].mean()),
        'drawdown_p95_pct': float(100 * np.quantile(trace['drawdown'], market['drawdown_quantile'], method='inverted_cdf')),
        'annual_exposure_pct': (100 * trace['monthly_exposure'].reshape(-1, 12).mean(axis=1)).tolist(),
    }


def distance(challenger, reference, plan):
    exposure_gap = challenger['mean_exposure_pct'] - reference['mean_exposure_pct']
    drawdown_gap = challenger['drawdown_p95_pct'] - reference['drawdown_p95_pct']
    yearly = np.subtract(challenger['annual_exposure_pct'], reference['annual_exposure_pct'])
    ceiling = max(challenger['drawdown_p95_pct'], reference['drawdown_p95_pct'])
    normal = max(abs(exposure_gap) / plan['max_exposure_gap_pp'],
                 abs(drawdown_gap) / plan['max_drawdown_p95_gap_pp'], ceiling / plan['max_drawdown_p95_pct'])
    return {
        'exposure_gap_pp': exposure_gap,
        'p95_drawdown_gap_pp': drawdown_gap,
        'yearly_exposure_gaps_pp': yearly.tolist(),
        'annual_exposure_rms_gap_pp': float(np.sqrt(np.mean(yearly**2))),
        'max_abs_yearly_exposure_gap_pp': float(np.max(np.abs(yearly))),
        'max_standardised_risk_distance': normal,
        'passes_risk_gate': normal <= 1.,
        'passes_annual_profile_gate': bool(np.max(np.abs(yearly)) <= plan['max_yearly_exposure_gap_pp']),
    }


def pick_calendar(game, market, plan, rows, blocked, candidates, baseline):
    baseline_risk = risk(baseline, market)
    ranking = []
    drawdowns_close_to_exposure = []
    for units, parameters in candidates.items():
        candidate_risk = risk(ledger(game, market, rows, blocked, calendar_units=units, capture_profile=True), market)
        match = distance(candidate_risk, baseline_risk, plan)
        close = match['passes_risk_gate']
        if abs(match['exposure_gap_pp']) <= plan['max_exposure_gap_pp']:
            drawdowns_close_to_exposure.append(candidate_risk['drawdown_p95_pct'])
        score = (
            (0, match['annual_exposure_rms_gap_pp'], match['max_standardised_risk_distance'], units)
            if close else (1, match['max_standardised_risk_distance'], match['annual_exposure_rms_gap_pp'], units)
        )
        ranking.append((score, units, parameters, candidate_risk, match))
    _, chosen, parameters, trial, fit = min(ranking, key=lambda item: item[0])
    return chosen, {
        'total_candidates': len(ranking),
        'risk_matched_candidates': sum(r[-1]['passes_risk_gate'] for r in ranking),
        'risk_and_yearly_matched_candidates': sum(r[-1]['passes_risk_gate'] and r[-1]['passes_annual_profile_gate'] for r in ranking),
        'exposure_matched_candidates': len(drawdowns_close_to_exposure),
        'p95_drawdown_range_at_matched_exposure_pct':
            [min(drawdowns_close_to_exposure), max(drawdowns_close_to_exposure)] if drawdowns_close_to_exposure else None,
        'schedule_units': list(chosen),
        'schedule_shape': parameters,
        'calibration_dynamic_risk': baseline_risk,
        'calibration_calendar_risk': trial,
        'calibration_match': fit,
    }


def outcome(trace, market):
    return {
        **summary(trace, market),
        'mean_annual_turnover_pct': float(100 * trace['annual_turnover'].mean()),
        'annual_exposure_pct': risk(trace, market)['annual_exposure_pct'],
    }


def compare(active, control, market, plan):
    delta = active['shortfall'] - control['shortfall']
    return {
        'evaluation_risk_match': distance(risk(control, market), risk(active, market), plan),
        'paired_shortfall_delta_dynamic_minus_control_usd': mean_and_mc_interval(delta),
        'paired_goal_probability_delta_dynamic_minus_control_pp':
            mean_and_mc_interval(100. * (active['reached'].astype(float) - control['reached'])),
        'paired_terminal_delta_dynamic_minus_control_usd': mean_and_mc_interval(active['terminal'] - control['terminal']),
    }


def evaluate(game, market, plan, monthly, law, policy):
    months = plan['months']
    cal = macro_scenarios(law, game, monthly, months, plan['calibration_paths'], plan['calibration_seed'])
    trial = macro_scenarios(law, game, monthly, months, plan['evaluation_paths'], plan['evaluation_seed'])
    options = calendar_candidates(game.levels, plan)
    report = {}
    for scenario in market['execution_scenarios']:
        blocked = scenario == 'two_uniformly_blocked_months'
        assert blocked or scenario == 'full_execution'
        baseline_cal = ledger(game, market, cal, blocked, policy=policy, capture_profile=True)
        schedule, fit = pick_calendar(game, market, plan, cal, blocked, options, baseline_cal)
        wealth_reference = baseline_cal['pretrade_median_wealth']
        active = ledger(game, market, trial, blocked, policy=policy, capture_profile=True)
        calendar = ledger(game, market, trial, blocked, calendar_units=schedule, capture_profile=True)
        ablation = ledger(game, market, trial, blocked, policy=policy, wealth_reference=wealth_reference, capture_profile=True)
        comparison = compare(active, calendar, market, plan)
        eval_match = comparison['evaluation_risk_match']
        report[scenario] = {
            'dynamic': outcome(active, market),
            'calendar': outcome(calendar, market),
            'median_nav_lookup': outcome(ablation, market),
            'calendar_selection': fit,
            'nav_lookup_path_usd': wealth_reference,
            'dynamic_vs_calendar': {
                **comparison,
                'both_samples_match_risk': fit['calibration_match']['passes_risk_gate'] and eval_match['passes_risk_gate'],
                'both_samples_match_risk_and_yearly_profile': (
                    fit['calibration_match']['passes_risk_gate'] and fit['calibration_match']['passes_annual_profile_gate']
                    and eval_match['passes_risk_gate'] and eval_match['passes_annual_profile_gate']
                ),
            },
            'dynamic_vs_median_nav_lookup': compare(active, ablation, market, plan),
        }
    return report


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--monthly', type=Path, default=TRANSFER / 'monthly_inputs.csv')
    parser.add_argument('--law', choices=('original_markov', 'empirical_block_6', 'empirical_block_3'), required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    plan = json.loads(PROTOCOL.read_text())
    market = json.loads(MARKET_PROTOCOL.read_text())
    assert (plan['months'], plan['goal_real_usd']) == (market['months'], market['goal_real_usd'])
    receipts = json.loads((TRANSFER / 'evidence.json').read_text())
    assert receipts['protocol_sha256'] == digest(MARKET_PROTOCOL)
    monthly_sha = digest(args.monthly)
    assert receipts['monthly_data_sha256'] == monthly_sha
    monthly = monthly_input(args.monthly, market)
    game = Game.from_plan(json.loads((MODEL / 'protocol.json').read_text()))
    policy = freeze_original(game, market, policy_names=(BASE,))[BASE]
    payload = {
        'law': args.law,
        'study_sha256': digest(PROTOCOL),
        'transfer_protocol_sha256': digest(MARKET_PROTOCOL),
        'frozen_solver_sha256': digest(MODEL / 'goal_game.py'),
        'monthly_donors_sha256': monthly_sha,
        'scenarios': evaluate(game, market, plan, monthly, args.law, policy),
    }
    rendered = json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + '\n'
    path = HERE / f'evidence_{args.law}.json'
    if args.check:
        assert path.read_text() == rendered
    else:
        path.write_text(rendered)


if __name__ == '__main__':
    main()
