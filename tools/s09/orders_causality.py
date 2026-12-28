import argparse
import gzip
import hashlib
import json
from datetime import date
from decimal import Decimal as D, localcontext
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits
from tools.s09 import m03_raw_causality as raw, m03_long_common as common
from tools.s09 import m03_long_entry_probe as entry, m03_wide_development as development
from tools.s09 import wide_2020_risk_gate as gate
from tools.stage_close.s03 import ROOT, load_json

EXPECTED_SHA256 = {
    'research/data_foundation/s02_daily/development_warmup_closes.parquet': 'eb4813346f6ae899a82273d53cfbda25e76839584475fa00ed238d0bd466b762',
    'research/data_foundation/s02/admissions.parquet': 'a131cef774e4ef629487019f2d4a063b44c571ae3a6ec223eed759a965682ffa',
    'research/data_foundation/s02_daily/development_signal_windows.parquet': 'ed5de681b0d01f7ec00731b827f69d35862413bbafd69438197f6ca198d45de4',
    'research/data_foundation/s02_daily/manifest.json': '77a1325314012d347eb6b56c5a8f710632b6f74bea2a498ca07d0343873ece18',
    'research/stages/s06/scenarios/protocol.json': '788bf8f708261176d8e9f1ee4c3ebf65855807cc194057b65b1196ae6e12682f',
    'research/studies/path_allocation/protocol.json': 'cbabe60e51d5c0c3e212ff793c414b45d5aa1e92e3e562f806ae982a22987c91',
    'research/completion/wide_2020_risk_gate_protocol.json': '4916d11458393b47eb558eefa89865ef189ced6ece6479c332c75f50797a3373',
    'research/completion/m03_long_common/protocol.json': 'f210355a7d2eeae09ca55a879553472f8a782d73a5f127f4c177e12b613944f4',
    'research/data_foundation/s03/provenance_development.parquet': '670226c9631db40d856cd9fa02a915275a4d296ddbb84741146f2df71e7e9653',
    'data/long_history/market/sessions.csv': 'd3e827134a0ea25309a5406c259a0d95a63160e7384d037ecaaa77659da8d838',
    'research/completion/m03_long_common/holding_edition.json.gz': 'cda3ab071d8091688673f5c8bcde7f13824492dc5e4c1a221445f121890e7fcd',
}


def verify_inputs():
    for relative_path, expected in EXPECTED_SHA256.items():
        digest = hashlib.sha256()
        with (ROOT / relative_path).open('rb') as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b''):
                digest.update(chunk)
        actual = digest.hexdigest()
        if actual != expected:
            raise ValueError(f'SHA-256 mismatch for {relative_path}: {actual} != {expected}')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('day')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    day = date.fromisoformat(args.day)
    out = args.output
    verify_inputs()
    with gzip.open(common.OUT / 'holding_edition.json.gz', 'rt') as f:
        archive = json.load(f)
    plan = load_json(gate.replay.PROTOCOL)
    rule = load_json(ROOT / plan['s06_protocol'])
    config = load_json(ROOT / plan['path_protocol'])
    protocol = load_json(common.PROTOCOL)
    gp = load_json(gate.PROTOCOL)
    settings, tape = entry.stage_inputs()
    signal = tape[2][day]
    idx = list(tape[2]).index(day)
    selection_seed = gp['selection_seed'] + idx
    evaluation_seed = gp['evaluation_seed'] + 100 * idx
    cut = pd.to_datetime(signal.signal_at_utc, utc=True).unique()
    assert len(cut) == 1
    cut = cut[0]
    names, history, _ = raw.build_signal(signal, day, rule, cut)
    assert len(names) == archive['coverage'][str(day)]['candidates_price_only']
    prices0 = {key: D(str(value)) for key, value in signal.set_index('security_id').close_nominal_candidate_usd.items()}
    marks = tape[0].xs(pd.Timestamp(day), level='date')
    states = {}
    for method in ('markowitz', 'kelly'):
        case = archive['methods'][method]
        audit = case['decisions'][str(day)]
        held = {k: D(v) for k, v in audit['signal_positions'].items()}
        close = marks.loc[list(held)] if held else marks.iloc[0:0]
        assert close.index.is_unique and close.nominal_close_candidate_usd.notna().all()
        assert not close.cash_failure.any() and not close.basis_failure.any()
        held_marks = {key: D(str(v)) for key, v in close.nominal_close_candidate_usd.items()}
        assert all(prices0[key] == value for key, value in held_marks.items())
        daily = next(r for r in case['daily_common'] if r['date'] == str(day))
        with localcontext() as ctx:
            ctx.prec = 40
            marked = sum((held[k] * v for k, v in held_marks.items()), D(0))
            assert marked == D(daily['marked_positions_usd'])
            assert D(audit['signal_nav_usd']) == D(daily['nav_usd'])
            assert D(audit['settled_cash_on_signal_usd']) == D(daily['settled_cash_usd'])
        prices = {**prices0, **held_marks}
        expected = next(rows for stamp, rows in case['orders_common'] if stamp == str(day))
        states[method] = (held, prices, D(audit['signal_nav_usd']), D(audit['settled_cash_on_signal_usd']), expected, audit, str(marked))

    def order_repr(orders):
        return [[key, str(qty), str(price)] for key, qty, price in orders]

    def compute(n, h, label):
        print('design', label, day, flush=True)
        context = gate.design_for((n, h), rule, config, selection_seed)
        results = {}
        for method, (held, prices, nav, cash, expected, audit, marked) in states.items():
            print('orders', label, day, method, flush=True)
            weights, orders, got = gate.choose_orders(context, config['profiles'][protocol['profile']], config,
                  method, held, prices, nav, cash, D(protocol['fee_bps_per_side']) / D(10000),
                  D(settings['limit_band']), gp['grid'], evaluation_seed)
            result = {'orders': order_repr(orders), 'weights': {k: str(v) for k,v in sorted(weights.items())},
                      'status': got['status'], 'fraction': got['submitted_fraction'],
                      'target_hash': hashlib.sha256(context[4][method].tobytes()).hexdigest()}
            if label == 'original':
                assert result['orders'] == expected, (method, result['orders'], expected)
                assert got['status'] == audit['status'] and got['submitted_fraction'] == audit['submitted_fraction']
            results[method] = result
        return results

    released = gate.released
    def future_input():
        read_parquet = pd.read_parquet
        changed = {}
        end = pd.Timestamp('2021-12-31')
        def read(path, *args, **kwargs):
            if path in (released.BARS, released.ADMISSIONS, released.WINDOWS):
                bounds = kwargs.get('filters')
                if bounds:
                    kwargs['filters'] = [(k, op, (end + pd.Timedelta(days=1) if op == '<' else end)
                                          if k in ('signal_date','session_date') and op in ('<','<=') else v)
                                         for k, op, v in bounds]
                frame = read_parquet(path, *args, **kwargs)
                if path == released.BARS:
                    available = pd.to_datetime(frame.assumed_available_at_utc, utc=True, format='mixed')
                    mask = available.gt(cut) & frame.session_date.le(end)
                    frame.loc[mask, 'adjusted_close_archive'] *= 7
                elif path == released.ADMISSIONS:
                    mask = frame.signal_date.gt(pd.Timestamp(day)) & frame.signal_date.le(end)
                    frame.loc[mask, 'membership_available_at_utc'] += pd.Timedelta(days=366)
                else:
                    mask = frame.signal_date.gt(pd.Timestamp(day)) & frame.signal_date.le(end)
                    frame.loc[mask, 'first_session'] += pd.Timedelta(days=366)
                changed[path.name] = int(mask.sum())
                return frame
            return read_parquet(path, *args, **kwargs)
        with patch.object(pd, 'read_parquet', read):
            windows = common.scenario_windows({day: signal}, rule, entry.START, entry.END)
            nominees, _ = entry.nominations({day: signal})
        n, h = windows[day]
        assert n == nominees[day] and n == names
        np.testing.assert_array_equal(h, history)
        assert len(changed) == 3 and all(changed.values())
        return n, h, changed

    with localcontext() as ctx, threadpool_limits(limits=1), patch.object(gate, 'independent_assess', development.active_independent_assess):
        ctx.prec = 40
        baseline = compute(names, history, 'original')
        n, h, altered_rows = future_input()
        future = compute(n, h, 'future')
        assert future == baseline
        n, h, current_rows = raw.build_signal(signal, day, rule, cut, mutation='current_bar')
        assert n == names and all(current_rows.values())
        np.testing.assert_array_equal(history[:-1], h[:-1])
        np.testing.assert_allclose(h[-1], history[-1] * 1.01, rtol=1e-12, atol=0)
        positive = compute(n, h, 'current_bar')
        payload = {'day': str(day), 'decision_utc': str(cut), 'eligible': len(names), 'selection_seed': selection_seed,
           'evaluation_seed': evaluation_seed, 'future_rows': altered_rows, 'current_rows': current_rows,
           'marked_positions_usd': {m: x[-1] for m,x in states.items()}, 'baseline_equals_archive': True,
           'future_equals_baseline': True, 'baseline': baseline, 'positive_control': positive,
           'positive_target_changed': {m: baseline[m]['target_hash'] != positive[m]['target_hash'] for m in baseline},
           'positive_orders_changed': {m: baseline[m]['orders'] != positive[m]['orders'] for m in baseline}}
    out.write_text(json.dumps(payload, indent=2) + '\n')
    print('PASS', out, flush=True)


if __name__ == '__main__':
    main()
