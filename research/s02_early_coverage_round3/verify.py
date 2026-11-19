"""Verify file hashes, disjoint admissions, source clocks and all saved price features."""

import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools/data_foundation'))
import s02_early_coverage_round3 as stage


def main():
    out = stage.OUT
    manifests = ('run.json', 'cmu_gap_bridge_run.json', 'fingerprint_run.json')
    checked_hashes = 0
    for name in manifests:
        for file, expected in stage.read_json(out / name)['outputs'].items():
            assert stage.digest(out / file) == expected, file
            checked_hashes += 1
    limits = stage.read_json(out / 'protocol.json')
    calendar = stage.calendar_before_signals(limits['period_start'], limits['signal_end'])
    new = pd.read_csv(out / 'additional_analytical_rows.csv', parse_dates=['signal_date', 'first_warmup_bar'])
    assert not new.duplicated(stage.KEYS).any()
    cutoff = new.signal_date.map(calendar.signal_at_utc)
    for column in ('membership_available_at_utc', 'cusip_available_at_utc', 'symbol_available_at_utc'):
        assert pd.to_datetime(new[column], utc=True).le(cutoff).all(), column
    base = pd.concat([
        pd.read_parquet(stage.BASE, columns=stage.KEYS, filters=[('signal_date', '<=', calendar.index[-1])]),
        pd.read_csv(stage.ROUND2 / 'additional_admissions.csv', usecols=stage.KEYS, parse_dates=['signal_date']),
    ])
    assert base.merge(new, on=stage.KEYS).empty
    quotes = stage.frozen.load_quotes(calendar, new.assign(ticker=new.dated_symbol),
                                      stage.frozen.load_json('protocol.json'))[0]['adj_close']
    features_checked = 0
    for record in new.itertuples(index=False):
        marks = pd.to_datetime(record.anchor_dates.split('|'))
        assert len(marks) >= 2 and marks.min() <= record.first_warmup_bar and marks.max() <= record.signal_date
        prices = quotes.loc[record.first_warmup_bar:record.signal_date, record.johnbrick_ticker]
        assert len(prices) == limits['warmup_sessions'] and np.isfinite(prices).all()
        expected = {f'momentum_{lag}': prices.pct_change(lag).iloc[-1] for lag in (21, 63, 126, 252)}
        daily = prices.pct_change()
        expected.update({f'volatility_{lag}_annualized': daily.iloc[-lag:].std() * np.sqrt(252) for lag in (21, 63)})
        expected['drawdown_252'] = prices.iloc[-1] / prices.iloc[-252:].max() - 1
        for feature, reference in expected.items():
            np.testing.assert_allclose(getattr(record, feature), reference, rtol=1e-10, atol=1e-12)
            features_checked += 1
    result = {'status': 'passed', 'outputs_verified': checked_hashes, 'new_keys_checked': len(new),
              'previous_key_overlap': 0, 'features_recomputed': features_checked,
              'inputs': {name: stage.digest(out / name) for name in manifests}}
    (out / 'verification.json').write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(result)


if __name__ == '__main__':
    main()
