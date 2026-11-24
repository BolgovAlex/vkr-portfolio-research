"""Compare the S01 target objectives with the same observed incoming shares."""

from argparse import ArgumentParser
from datetime import date
from decimal import Decimal, localcontext
from gzip import decompress
import json
from pathlib import Path

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from tools.s09 import m01_s01_control_bridge as bridge
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


OUT = bridge.OUT
PROTOCOL = OUT / 'transition_protocol.json'
LEDGER = bridge.development.OUT / 'holding_edition.json.gz'


def weights_on_signal(tape, state, day):
    with localcontext() as precision:
        precision.prec = 40
        close_prices = tape[2][day].set_index('security_id', verify_integrity=True).close_nominal_candidate_usd
        nav = Decimal(state['signal_nav_usd'])
        assert nav > 0
        positions = {}
        for key, quantity in state['signal_positions'].items():
            # This signal's case is usable only with the audited same-day quote.
            if key not in close_prices.index or not np.isfinite(close_prices.at[key]) or close_prices.at[key] <= 0:
                raise ValueError(f'No same-day nominal close for held issue {key}')
            marked = Decimal(quantity) * Decimal(str(close_prices.at[key]))
            assert marked > 0
            positions[key] = str(marked / nav)
    return positions


def evaluate(law, eligible, held, config, frozen):
    # Expectation of a zero-weight exit dimension is irrelevant for portfolio
    # returns. Its incumbent weight must still enter the turnover charge.
    exits = sorted(held.keys() - set(eligible))
    names = (*eligible, *exits)
    scenarios = np.column_stack((law, np.zeros((len(law), len(exits)))))
    cap = np.array([config['max_name_fraction']] * len(eligible) + [0.] * len(exits))
    current = np.array([float(held.get(key, 0)) for key in names])
    p = np.full(len(scenarios), 1 / len(scenarios))
    fee = frozen['commission_bps_per_side'] / 10000
    choices = [('markowitz', gamma) for gamma in frozen['markowitz_gamma']] + [('kelly', None)]
    cases = []
    for method, gamma_or_none in choices:
        gamma = config['markowitz_gamma'] if gamma_or_none is None else gamma_or_none
        result = bridge.allocation.solve_allocation(
            method, scenarios, p, gamma=gamma, max_weight=cap, max_risky_weight=config['max_equity_fraction'],
            current_weights=current, fee_rate=fee,
        )
        snapshot = {'method': method, 'gamma': gamma_or_none, 'status': result.status,
                    'certificate_gap': result.optimality_gap}
        if result.success:
            target = result.weights
            assert (target[len(eligible):] == 0).all()
            charge = fee * np.abs(target - current).sum()
            np.testing.assert_allclose(result.fee_fraction, charge, atol=1e-13, rtol=0)
            gross = (1 - charge) + scenarios @ target
            objective = bridge.allocation.portfolio_objective(method, gross, p, gamma=gamma)
            np.testing.assert_allclose(objective, result.objective, atol=1e-13, rtol=0)
            assert min(gross) > 0 and result.optimality_gap <= bridge.allocation.OPTIMALITY_TOLERANCE
            snapshot.update(
                turnover=result.turnover, charge_fraction=result.fee_fraction, objective=objective,
                target_equity_fraction=float(target.sum()), minimum_gross_multiplier=float(min(gross)),
                nonzero_target_weights={key: float(w) for key, w in zip(names, target, strict=True) if w > 1e-9},
            )
        else:
            snapshot['message'] = result.message
        cases.append(snapshot)
    return {'forced_zero_target': exits, 'cases': cases}


def run():
    own, protocol = load_json(PROTOCOL), load_json(bridge.PROTOCOL)
    _, tape = bridge.entry.stage_inputs()
    day = date.fromisoformat(own['signal'])
    stamp = pd.Timestamp(day)
    config_paths = load_json(bridge.gate.replay.PROTOCOL)
    rule_path, model_path = [ROOT / config_paths[key] for key in ('s06_protocol', 'path_protocol')]
    rule, config = load_json(rule_path), load_json(model_path)
    calendar = bridge.forecast.calendar_inputs()
    labels = bridge.known_labels(protocol, calendar)
    starts, ends = bridge.mature_months(calendar, stamp, calendar.at[stamp, 'signal_at_utc'],
                                       protocol['completed_cohorts'])
    names, history = bridge.development.scenario_windows({day: tape[2][day]}, rule, day, bridge.entry.END)[day]
    panel = bridge.historical_matrix(labels, starts, ends, names, calendar.at[stamp, 'signal_at_utc'])
    eligible = panel.columns[panel.notna().all()]
    raw = panel[eligible].to_numpy()
    mean = raw.mean(axis=0)
    shrink = protocol['mean_shrinkage']
    shrunk = (1 - shrink) * mean + shrink * mean.mean()
    source = json.loads(decompress(LEDGER.read_bytes()))
    cached = {day: quote for day, quote in source['coverage'].items()}
    assert len(names) == cached[str(day)]['candidates_price_only']
    output = {}
    with threadpool_limits(limits=1):
        mask = panel.notna().all().to_numpy()
        scenarios = {'calendar_month': bridge.scenario_law(raw, shrunk),
                     's06_21_sessions': bridge.scenario_law(bridge.gate.replay.blocks(history[:, mask], rule, False), shrunk)}
        for key in own['initial_states']:
            state = source['methods'][key]['decisions'][str(day)]
            held = weights_on_signal(tape, state, day)
            output[key] = {
                'incoming_issue_weights': held, 'signal_nav_usd': state['signal_nav_usd'],
                'cash_available_recorded_usd': state['settled_cash_on_signal_usd'],
                'target_laws': {name: evaluate(law, tuple(eligible), held, config, protocol)
                                for name, law in scenarios.items()},
            }
    return {'id': own['id'], 'signal': str(day), 'eligible_forecasts': len(eligible), 'actual_fills_simulated': False,
            'scope': own['interpretation'], 'incoming_cases': output,
            'inputs': [file_info(path) for path in (PROTOCOL, LEDGER, bridge.PROTOCOL, bridge.LABELS, rule_path, model_path)],
            'code': [file_info(Path(__file__)), file_info(Path(bridge.__file__)), file_info(Path(bridge.allocation.__file__))]}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    path = OUT / 'transition.json'
    report = run()
    if args.check:
        assert load_json(path) == report
    else:
        save_json(path, report)
    print(report['signal'], report['eligible_forecasts'], list(report['incoming_cases']))


if __name__ == '__main__':
    main()
