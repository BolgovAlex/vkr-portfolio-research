"""Recheck 2014 with the one analytically corroborated SIAL mark."""

import json
from pathlib import Path

import numpy as np
import pandas as pd

from tools.s07 import kelly_uncertainty as trial


base = trial.base
model = trial.model
OUT = trial.OUT
NOTE = trial.ROOT / 'research/stages/s04/evidence_r3/market/sial_20140922.md'


def main():
    source = base.s02.Inputs()
    cfg = base.s02.read_json(source.read(OUT / 'protocol.json'))
    fix = base.s02.read_json(source.read(OUT / 'sial_protocol.json'))
    prior = base.s02.read_json(source.read(OUT / 'result.json'))
    weight_file = source.read(OUT / 'weights.csv')
    assert base.s02.checksum(weight_file) == prior['output_sha256']['weights.csv']
    source.read(NOTE)
    cfg['defensive_funds'] = ['SHY', 'IEF']
    calendar, _, windows, close, quote_source = base.load_inputs(cfg, source)
    funded, sources, cash = model.attach_funds_and_rf(source, cfg, calendar, close, quote_source)
    day = pd.Timestamp(fix['date'])
    key, alias = fix['security_id'], fix['ticker']
    pos = calendar.index.get_loc(day)
    around = list(calendar.index[pos - 1:pos + 2])
    packet = source.read(base.s02.ARCHIVE)
    raw = pd.read_parquet(packet, columns=['date', 'close', 'adj_close', 'source', 'dividends', 'stock_splits'],
                          filters=[('ticker', '==', alias), ('date', 'in', around)]).set_index('date').loc[around]
    assert raw.source.tolist() == ['tiingo', 'archive-patch', 'tiingo']
    assert raw.dividends.eq(0).all() and raw.stock_splits.eq(1).all()
    assert abs(raw.at[day, 'close'] - fix['reported_close_usd']) < 1e-8
    scale = raw.adj_close / raw.close
    mark = fix['reported_close_usd'] * scale.iloc[0]
    np.testing.assert_allclose(scale, scale.iloc[0], atol=1e-10, rtol=0)
    assert abs(mark - raw.at[day, 'adj_close']) < 1e-8
    assert not np.isfinite(close.at[day, alias])
    marker = pd.Timestamp(fix['close_publication'])
    clocks = pd.read_csv(source.read(base.s02.SESSION_FILE), usecols=['date', 'close_at_utc']).set_index('date')
    assert marker > pd.Timestamp(clocks.at[fix['date'], 'close_at_utc'])
    signals = calendar.index[calendar.is_month_end]
    assert day not in calendar.index[calendar.index.get_indexer(signals[signals < day]) + 1]
    assert windows.loc[windows.provider_ticker.eq(alias) & windows.signal_date.le(day), 'security_id'].unique().tolist() == [key]

    events = base.unresolved_outcomes(source, cfg, calendar.index)
    anchor, endpoint = pd.Timestamp('2014-08-29'), pd.Timestamp('2014-09-30')
    sample = close.loc[anchor:endpoint, alias].copy()
    assert sample.index[sample.isna()].tolist() == [day]
    assert quote_source.loc[anchor:endpoint, alias].dropna().eq('tiingo').all()
    assert events[endpoint].pop((key, alias)) == 'invalid_quote_or_source'
    sample.at[day] = mark
    assert sample.notna().all()
    funded.at[day, alias] = mark / cash.loc[day]
    lane = 'sial_close_scale_with_exact_reviewed_patch'
    # A scale-continuity lane, rather than attributing the repaired row to Tiingo.
    sources.loc[sources[alias].eq('tiingo'), alias] = lane
    sources.at[day, alias] = lane
    if 'AON' in funded:
        prior_basis = base.s02.read_json(source.read(trial.AON))
        funded.loc[:'2014-12-31', 'AON'] *= prior_basis['before_ex_multiply_price_level_by']

    first, end, last_signal = map(pd.Timestamp, ('2013-12-31', '2014-12-31', '2014-11-28'))
    saved = pd.read_csv(weight_file, parse_dates=['signal'], float_precision='round_trip')
    targets = {}
    for signal, group in saved.loc[saved.signal.between(first, last_signal)].groupby('signal'):
        roster = windows.loc[windows.signal_date.eq(signal)]
        symbols = dict(zip(roster.security_id, roster.provider_ticker)) | {'FUND.IEF': 'IEF'}
        by_method = {method: dict(zip(rows.security_id, rows.weight))
                     for method, rows in group.groupby('method')}
        by_method = {method: by_method.get(method, {}) for method in cfg['methods']}
        targets[signal] = symbols, by_method
    replayed, traces = trial.summarize(cfg, funded, sources, targets, events, cash, first, end, last_signal)
    old = pd.read_csv(source.read(OUT / 'daily.csv'), parse_dates=['day'])
    for trace in traces:
        method = trace.method.iloc[0]
        was = old.loc[old.period.eq('2014') & old.method.eq(method) & old.day.lt(day)]
        current = trace.loc[trace.day.lt(day)]
        assert was.day.tolist() == current.day.tolist()
        np.testing.assert_allclose(was.nav, current.nav, rtol=5e-11, atol=1e-8)
    payload = {'protocol': fix['id'], 'mark': mark, 'prior_scale_used': float(scale.iloc[0]),
               'recovered_monthly_proxy': sample.iloc[-1] / sample.iloc[0] - 1,
               'previous_common_end': prior['periods']['2014']['common_end'], **replayed,
               'nominal_admitted': False, 'before_patch_nav_match': True,
               'input_sha256': source.receipts, 'code_sha256': base.s02.checksum(Path(__file__))}
    (OUT / 'sial_sensitivity_result.json').write_text(json.dumps(payload, indent=2, allow_nan=False) + '\n',
                                                     encoding='utf-8')
    print(replayed['common_end'], replayed['complete'])


if __name__ == '__main__':
    main()
