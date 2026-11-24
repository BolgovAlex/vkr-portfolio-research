"""Rerun two full-width M03 signal pipelines with altered later raw snapshots."""

import argparse
from contextlib import nullcontext
from datetime import date
from hashlib import sha256
import json
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from tools.s09 import m03_long_common as common
from tools.s09 import m03_long_entry_probe as entry
from tools.s09 import wide_2020_risk_gate as gate
from tools.stage_close.s03 import ROOT, file_info, load_json


OUT = common.OUT / 'raw_causality.json'
PROBE_DATES = (date(2017, 3, 31), date(2018, 5, 31))
PRIOR_EXECUTION_TEST = ROOT / 'research/completion/m03_wide_development/causality.json'


def build_signal(signal, day, design_rule, cut, *, mutation=None):
    released = gate.released
    read_parquet = pd.read_parquet
    row_counts = {}

    def read(path, *args, **kwargs):
        frame = read_parquet(path, *args, **kwargs)
        if path == released.BARS:
            available = pd.to_datetime(frame.assumed_available_at_utc, utc=True, format='mixed')
            selected = available.gt(cut) if mutation == 'future' else frame.session_date.eq(pd.Timestamp(day))
            if mutation == 'current_bar':
                selected &= available.le(cut)
            frame.loc[selected, 'adjusted_close_archive'] *= 7 if mutation == 'future' else 1.01
        elif path == released.ADMISSIONS and mutation == 'future':
            selected = frame.signal_date.gt(pd.Timestamp(day))
            frame.loc[selected, 'membership_available_at_utc'] += pd.Timedelta(days=366)
        elif path == released.WINDOWS and mutation == 'future':
            selected = frame.signal_date.gt(pd.Timestamp(day))
            frame.loc[selected, 'first_session'] += pd.Timedelta(days=366)
        else:
            return frame
        row_counts[path.name] = int(selected.sum())
        return frame

    with patch.object(pd, 'read_parquet', read) if mutation else nullcontext():
        inputs = {day: signal}
        names, history = common.scenario_windows(inputs, design_rule, entry.START, entry.END)[day]
        if mutation != 'current_bar':
            nominations, _ = entry.nominations(inputs)
            assert names == nominations[day]
    return names, history, row_counts


def design_receipt(names, history, rule, config, seed):
    _, _, law, covariance, targets, _, draws = gate.design_for((names, history), rule, config, seed)
    return {
        'roster_sha256': gate.ledger_hash(names),
        'warmup_sha256': sha256(history.tobytes()).hexdigest(),
        'block_law_sha256': sha256(law.tobytes()).hexdigest(),
        'covariance_sha256': sha256(covariance.tobytes()).hexdigest(),
        'targets_sha256': {method: sha256(weights.tobytes()).hexdigest() for method, weights in targets.items()},
        'draws_sha256': draws,
    }


def run():
    plan = load_json(gate.replay.PROTOCOL)
    s06_path, allocation_path = (ROOT / plan[key] for key in ('s06_protocol', 'path_protocol'))
    rule, config = load_json(s06_path), load_json(allocation_path)
    seed_base = load_json(gate.PROTOCOL)['selection_seed']
    _, tape = entry.stage_inputs()
    signals = tape[2]
    sequence = {day: index for index, day in enumerate(signals)}
    archive = load_json(common.OUT / 'holding_edition_summary.json')['coverage']
    checks = []
    with threadpool_limits(limits=1):
        for day in PROBE_DATES:
            signal = signals[day]
            timestamps = pd.to_datetime(signal.signal_at_utc, utc=True).unique()
            assert len(timestamps) == 1
            cut = timestamps[0]
            names, history, _ = build_signal(signal, day, rule, cut)
            assert len(names) == archive[str(day)]['candidates_price_only']
            changed_names, changed_history, changed_rows = build_signal(signal, day, rule, cut, mutation='future')
            assert set(changed_rows) == {path.name for path in (gate.released.ADMISSIONS, gate.released.BARS, gate.released.WINDOWS)}
            assert all(count > 0 for count in changed_rows.values())
            assert names == changed_names
            np.testing.assert_array_equal(history, changed_history)
            seed = seed_base + sequence[day]
            baseline = design_receipt(names, history, rule, config, seed)
            assert baseline == design_receipt(changed_names, changed_history, rule, config, seed)

            observed_names, observed_history, observed_rows = build_signal(signal, day, rule, cut, mutation='current_bar')
            assert observed_names == names and all(count > 0 for count in observed_rows.values())
            np.testing.assert_array_equal(history[:-1], observed_history[:-1])
            np.testing.assert_allclose(observed_history[-1], history[-1] * 1.01, rtol=1e-12, atol=0)
            checks.append({'signal_date': str(day), 'decision_at_utc': cut.isoformat(), 'eligible': len(names),
                           'selection_seed': seed, 'future_rows_perturbed': changed_rows,
                           'same_window_and_target_receipts': baseline, 'current_bar_positive_control': True})

    released = gate.released
    return {
        'scope': 'Two M03 full-width signal dates. Rerun native S02/S04 nominations, 253-session windows, S06 law and all M03 target weights. The distinct prior next-Close mutation covers actual submitted orders and refusals.',
        'checks': checks,
        'inputs_and_code': list(map(file_info, (
            released.BARS, released.MANIFEST, released.ADMISSIONS, released.WINDOWS, entry.CFO_PROVENANCE,
            gate.replay.s06_scenarios.CALENDAR, s06_path, allocation_path, gate.PROTOCOL,
            common.OUT / 'holding_edition_summary.json', PRIOR_EXECUTION_TEST,
            Path(common.__file__), Path(entry.__file__), Path(gate.__file__), Path(__file__),
        ))),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    payload = json.dumps(run(), indent=2, allow_nan=False) + '\n'
    if args.check:
        assert OUT.read_text() == payload
    else:
        OUT.write_text(payload)
    print('PASS: two full-width M03 raw signal pipelines preserve exact past targets')


if __name__ == '__main__':
    main()
