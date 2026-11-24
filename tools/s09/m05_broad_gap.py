"""Run the M03 feedback rules on a two-gap stress for the whole origin roster."""

from argparse import ArgumentParser
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from tools.s09 import m05_policy_year as annual
from tools.s09 import m05_realized_windows as observed
from tools.s09 import wide_2020_risk_gate as gate
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


OUT = observed.OUT.with_name('broad_gap.json')
ORIGIN = date(2019, 12, 31)
M03 = ROOT / 'research/completion/m03_wide_development/year_end_summary.json'


def run():
    protocol = load_json(annual.PROTOCOL)
    settings, config, rule, gate_protocol = annual.execution_settings(protocol)
    horizon = protocol['horizon']
    dates = annual.exchange_dates(ORIGIN, horizon, protocol['settlement_sessions'] + 3)
    tape, windows = gate.shared_inputs(settings, rule, dates[horizon])
    cohort, history = windows[ORIGIN]
    assert len(cohort) == load_json(M03)['roster_by_signal'][str(ORIGIN)] == 268
    targets = tape[2][ORIGIN].set_index('security_id', verify_integrity=True)
    origin_prices = targets.loc[list(cohort), 'close_nominal_candidate_usd'].to_numpy(copy=True)
    source = SimpleNamespace(names=cohort, history=history, origin_levels=origin_prices)
    scenario, gaps = annual.double_gap(source, dates, horizon)
    assert not scenario.events and len(gaps) == 2
    cases = annual.play_path(source, scenario, dates, protocol, settings, config, rule, gate_protocol)
    profiles = {}
    for name, policies in cases.items():
        profiles[name] = {}
        for policy, row in policies.items():
            path = np.asarray(row['nav_usd'])
            assert row['completed'] and len(path) == horizon + 1
            profiles[name][policy] = {
                **row, 'terminal_loss_usd': float(path[0] - path[-1]),
                'maximum_drawdown': float((1 - path / np.maximum.accumulate(path)).max()),
            }
    s09 = load_json(gate.replay.PROTOCOL)
    inputs = [M03, annual.PROTOCOL, gate.PROTOCOL, gate.released.MANIFEST, gate.released.ADMISSIONS,
              gate.released.BARS, ROOT / s09['s04_protocol'], ROOT / s09['path_protocol'],
              ROOT / s09['s06_protocol'], gate.replay.s06_scenarios.CALENDAR]
    code = [Path(__file__), Path(annual.__file__), Path(gate.__file__)]
    return {
        'scope': 'Deterministic market-wide gaps without dividends, on a fixed 268-issue date-of-origin universe. The monthly policies, prices, gate and whole-share ledger were re-run. This scenario has no frequency estimate.',
        'origin': str(ORIGIN), 'terminal_close': str(dates[horizon]), 'sessions_after_origin': horizon,
        'first_gap': gaps[0], 'second_gap': gaps[1], 'cumulative_equity_shock': -0.5,
        'names': list(cohort), 'probability_estimated': False, 'profiles': profiles,
        'inputs': list(map(file_info, inputs)), 'code': list(map(file_info, code)),
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = run()
    if args.check:
        assert load_json(OUT) == result
    else:
        save_json(OUT, result)


if __name__ == '__main__':
    main()
