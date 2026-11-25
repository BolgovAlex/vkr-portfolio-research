"""Run the real order/ledger/verifier modules on a declared synthetic tape."""

from argparse import ArgumentParser
from datetime import date
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd

from harness import (D, HERE, METHODS, MODES, SOURCE, archive_fields, fixture_modules,
                     matched_summary, risk_laws, risk_router, run_fixed)


SESSIONS = tuple(date.fromisoformat(value) for value in (
    '2020-01-06', '2020-01-07', '2020-01-08', '2020-01-09', '2020-01-10', '2020-01-13',
))
A, B = 'SMOKE-A', 'SMOKE-B'
NAMES = (A, B)
PRICES = ((100, 100), (103, 101), (105, 99), (104, 102), (106, 103), (110, 106))
SIGNAL_INDEX = (0, 2, 4)
TARGETS = {
    'kelly': [{A: '.75', B: '.10'}, {A: '.20', B: '.68'}, {A: '.65', B: '.20'}],
    'markowitz': [{A: '.57', B: '.30'}, {A: '.27', B: '.55'}, {A: '.60', B: '.25'}],
}


def tape(ledger):
    marks = pd.DataFrame(
        [(pd.Timestamp(day), issue, price, 'known_synthetic_close')
         for day, prices in zip(SESSIONS, PRICES) for issue, price in zip(NAMES, prices)],
        columns=['date', 'security_id', 'nominal_close_candidate_usd', 'quote_status'],
    ).set_index(['date', 'security_id'])
    clocks = {day: pd.Timestamp(f'{day}T21:00:00Z') for day in SESSIONS}
    signals = {
        SESSIONS[i]: pd.DataFrame({
            'security_id': NAMES,
            'close_nominal_candidate_usd': PRICES[i],
            'signal_date': pd.Timestamp(SESSIONS[i]),
            'next_scheduled_session': pd.Timestamp(SESSIONS[i + 1]),
            'signal_at_utc': clocks[SESSIONS[i]] + pd.Timedelta(minutes=15),
        })
        for i in SIGNAL_INDEX
    }
    releases = {
        SESSIONS[1]: SESSIONS[3], SESSIONS[3]: SESSIONS[5], SESSIONS[5]: date(2020, 1, 15),
    }
    event = SimpleNamespace(security_id=A, split_ratio=1, cash_usd=D('.50'),
                            payable_on=pd.Timestamp(SESSIONS[4]), event_evidence='synthetic fixture terms',
                            event_status='known_cash_distribution', basis_failure=False, cash_failure=False)
    actions = {SESSIONS[2]: {A: event}}
    halts = set()
    trading = {(day, issue) for day in SESSIONS for issue in NAMES} - {(SESSIONS[3], B)}
    universe = [ledger.Instrument(issue, issue) for issue in NAMES]
    return marks, actions, signals, clocks, releases, {}, halts, trading, universe, []


def causal_windows():
    rng = np.random.default_rng(440036)
    returns = rng.multivariate_normal([.0001, .0003], [[.0014, .00016], [.00016, .00032]], 252)
    prices = 100 * np.exp(np.cumsum(np.vstack([np.zeros(2), returns]), axis=0))
    prices *= 100 / prices[-1]
    windows = {}
    for i in SIGNAL_INDEX:
        known = np.vstack([prices, np.array(PRICES[1:i + 1]).reshape(-1, 2)])
        windows[SESSIONS[i]] = NAMES, known[-253:]
    return windows


def run():
    modules = fixture_modules()
    inputs = tape(modules[2])
    settings = {
        'first_session': str(SESSIONS[0]),
        'last_session': str(SESSIONS[-1]),
        'last_signal': str(SESSIONS[-2]),
        'initial_capital_usd': '10000',
        'commission_bps_per_side': '5',
        'limit_band': '0.05',
    }
    router = risk_router()
    windows = causal_windows()
    law = risk_laws(router, windows, {day: i for i, day in enumerate(inputs[2])})
    outcomes = {}
    for method in METHODS:
        targets = dict(zip(inputs[2], TARGETS[method]))
        original_no_hook, _ = run_fixed(inputs, settings, method, targets, module_set=modules)
        runs, logs = {}, {}
        for mode in MODES:
            runs[mode], logs[mode] = run_fixed(
                inputs, settings, method, targets, module_set=modules,
                mode=mode, router=router, law_by_date=law,
            )
        assert runs['original'] == original_no_hook
        assert logs['original'][SESSIONS[0]]['original_packet'] == logs['static_75'][SESSIONS[0]]['original_packet']
        assert logs['original'][SESSIONS[2]]['held'] != logs['static_75'][SESSIONS[2]]['held']
        assert logs['original'][SESSIONS[2]]['original_packet'] != logs['static_75'][SESSIONS[2]]['original_packet']
        assert any(row['unsettled_sales_usd'] for row in runs['original'][2])
        assert any(row['dividend_receivables_usd'] for row in runs['original'][2])
        assert runs['original'][0][0]['refusals']['no_independent_positive_volume_on_session']
        assert (SESSIONS[3], B) not in {(row[0], row[1]) for row in runs['original'][0][2]}
        for mode in MODES:
            variant, variant_log = run_fixed(
                inputs, settings, method, targets, module_set=modules, mode=mode, router=router,
                law_by_date=law, mutation=(SESSIONS[1], A),
            )
            assert variant_log[SESSIONS[0]] == logs[mode][SESSIONS[0]]
            if mode != 'h43':
                assert variant[0][2] != runs[mode][0][2]
            assert archive_fields(variant, SESSIONS[0]) == archive_fields(runs[mode], SESSIONS[0])
        outcomes[method] = {
            **matched_summary(runs),
            'identity_parity': {key: len(rows) for key, rows in archive_fields(original_no_hook).items()},
            'signal_packets': {mode: {str(day): state for day, state in log.items()} for mode, log in logs.items()},
        }
    return {'source_git_blobs': SOURCE, 'scope': 'synthetic historical-engine closed-loop technical test',
            'historical_monetary_hypothesis_tested': False, 'future_execution_mark_perturbation_prefix_unchanged': True,
            'bank_cash_sale_settlement_and_dividend_receipts_checked': True, 'outcomes': outcomes}


if __name__ == '__main__':
    cli = ArgumentParser(description=__doc__)
    cli.add_argument('--check', action='store_true')
    cli.add_argument('--output', type=Path, default=HERE / 'smoke_result.json')
    args = cli.parse_args()
    payload = run()
    content = json.dumps(payload, indent=2, default=str) + '\n'
    if args.check:
        assert args.output.read_text() == content
    else:
        args.output.write_text(content)
    print({method: {mode: row['terminal_nav_usd'] for mode, row in result['modes'].items()}
           for method, result in payload['outcomes'].items()})
