"""Store the exact screened development windows for new statistics and features."""

from pathlib import Path

import numpy as np
import pandas as pd

from tools.data_foundation import s02_panel as panel
from tools.stage_close.s03 import file_info, save_json


OUT = panel.OUT.parent / 's02_daily'


def main():
    source = panel.Inputs()
    config = panel.read_json(source.read(panel.OUT / 'protocol.json'))
    cutoff = pd.Timestamp(config['development_end'])
    calendar, _ = panel.read_calendar(source, config)
    calendar = calendar.loc[:cutoff]
    fields = [*panel.KEY, 'provider_ticker', 'oldest_anchor', 'signal_at_utc']
    admission_file = panel.OUT / 'admissions.parquet'
    admissions = pd.read_parquet(admission_file, columns=fields,
                                 filters=[('signal_date', '<=', cutoff)])
    origins, quotes = panel.read_price_matrices(source, admissions, calendar, cutoff)

    width = config['warmup_sessions']
    position = quotes.columns.get_indexer(admissions.provider_ticker)
    last = calendar.index.get_indexer(admissions.signal_date)
    assert (position >= 0).all() and (last >= width - 1).all()
    admissions['first_session'] = calendar.index[last - width + 1]
    assert admissions.oldest_anchor.le(admissions.first_session).all()
    assumed_clocks = calendar.daily_bar_available_at_utc.reindex(admissions.signal_date).array
    assert (assumed_clocks <= admissions.signal_at_utc.array).all()
    keep = np.zeros(quotes.shape, dtype=bool)
    for signal, group in admissions.groupby('signal_date'):
        end = calendar.index.get_loc(signal) + 1
        keep[end - width:end, quotes.columns.get_indexer(group.provider_ticker)] = True
    days, columns = np.nonzero(keep)
    quotes_array = quotes.to_numpy()
    origins_array = origins.to_numpy()
    values = quotes_array[days, columns]
    assert np.isfinite(values).all() and (values > 0).all()
    assert pd.notna(origins_array[days, columns]).all()
    daily = pd.DataFrame({'session_date': calendar.index[days], 'provider_ticker': quotes.columns[columns],
                          'adjusted_close_archive': values, 'source': origins_array[days, columns],
                          'assumed_available_at_utc': calendar.daily_bar_available_at_utc.iloc[days].array})
    assert daily.session_date.max() == cutoff

    published_file = panel.OUT / 'price_features.parquet'
    reconstructed, _ = panel.calculate_features(admissions, calendar, origins.where(keep), quotes.where(keep), width)
    indices = [*panel.KEY]
    expected = pd.read_parquet(published_file).sort_values(indices, ignore_index=True)
    pd.testing.assert_frame_equal(reconstructed.sort_values(indices, ignore_index=True), expected)
    OUT.mkdir(exist_ok=True)
    series_file = OUT / 'development_warmup_closes.parquet'
    intervals_file = OUT / 'development_signal_windows.parquet'
    daily.to_parquet(series_file, index=False, compression='zstd')
    admissions[[*indices, 'provider_ticker', 'first_session']].to_parquet(intervals_file, index=False)
    signal_width = admissions.groupby('signal_date').size()
    stats = {'daily_rows': len(daily), 'sessions_with_quotes': int(daily.session_date.nunique()),
             'session_start': str(daily.session_date.min().date()), 'session_end': str(daily.session_date.max().date()),
             'window_sessions': width, 'signal_windows': len(admissions), 'months': len(signal_width),
             'price_rows_recomputed': len(reconstructed), 'actual_first_historical_version_verified': False,
             'inputs': [file_info(admission_file), file_info(published_file)], 'original_input_hashes': source.receipts,
             'outputs': [file_info(path) for path in (series_file, intervals_file)], 'code': file_info(Path(__file__))}
    save_json(OUT / 'manifest.json', stats)
    print({key: value for key, value in stats.items() if key not in ('inputs', 'outputs', 'original_input_hashes', 'code')})


if __name__ == '__main__':
    main()
