"""Check the release with independently chained daily returns."""

import json
from math import sqrt
from pathlib import Path

import numpy as np
import pandas as pd


ROOT = Path(__file__).resolve().parents[4]
BASE = ROOT / 'research/data_foundation'
OVERLAY = Path(__file__).resolve().parent
KEY = ['signal_date', 'security_id']
EVENT = pd.Timestamp('2018-07-31')
PRIOR = pd.Timestamp('2018-07-30')
ISSUE = 'CUSIP.G0408V102'
TOL = 1e-12


def main():
    source = ROOT / 'research/stages/s04/evidence_r4/aon/analytical_check.json'
    evidence = json.loads(source.read_text(encoding='utf-8'))
    nominal = pd.DataFrame(evidence['diagnostic_rows']).set_index('date').close
    corrected_return = nominal.at[str(EVENT.date())] / nominal.at[str(PRIOR.date())] - 1
    filters = [('provider_ticker', '==', 'AON')]
    closes = pd.read_parquet(BASE / 's02_daily/development_warmup_closes.parquet', filters=filters)
    closes = closes.set_index('session_date').adjusted_close_archive.sort_index()
    windows = pd.read_parquet(BASE / 's02_daily/development_signal_windows.parquet', filters=filters)
    windows = windows.set_index(KEY).first_session
    original = pd.read_parquet(BASE / 's02/price_features.parquet').set_index(KEY)
    actual = pd.read_parquet(OVERLAY / 'price_features_overlay.parquet').set_index(KEY)
    expected_keys = windows.loc[windows.lt(EVENT) & (windows.index.get_level_values('signal_date') >= EVENT)].index
    pd.testing.assert_index_equal(actual.index, expected_keys)
    assert len(actual) == 13 and actual.index.unique('security_id').to_list() == [ISSUE]

    for key, row in actual.iterrows():
        prices = closes.loc[windows.at[key]:key[0]]
        returns = prices.pct_change().iloc[1:].copy()
        returns.at[EVENT] = corrected_return
        chained = pd.concat([pd.Series([1.0], index=[prices.index[0]]), (1 + returns).cumprod()])
        predicted = {f'momentum_{n}': (1 + returns.iloc[-n:]).prod() - 1 for n in (21, 63, 126, 252)}
        predicted.update({f'volatility_{n}_annualized': returns.iloc[-n:].std(ddof=1) * sqrt(252) for n in (21, 63)})
        predicted['drawdown_252'] = chained.iloc[-1] / chained.iloc[-252:].max() - 1
        np.testing.assert_allclose(row, pd.Series(predicted).reindex(row.index), rtol=0, atol=TOL)
    assert (actual - original.loc[actual.index]).abs().gt(TOL).to_numpy().sum() == 29

    labels = pd.read_parquet(OVERLAY / 'development_outcomes_overlay.parquet')
    assert len(labels) == 1
    label = labels.iloc[0]
    assert label.security_id == ISSUE and label.signal_date == pd.Timestamp('2018-06-29')
    assert label.label_end_date == EVENT
    returns = closes.loc[label.signal_date:label.label_end_date].pct_change().iloc[1:].copy()
    returns.at[EVENT] = corrected_return
    np.testing.assert_allclose(label.provider_adjusted_return_proxy, (1 + returns).prod() - 1, rtol=0, atol=TOL)
    print(f'Independent return chaining passed: {len(actual)} windows, {actual.size} feature values and {len(labels)} label.')


if __name__ == '__main__':
    main()
