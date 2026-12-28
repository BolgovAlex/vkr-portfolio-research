"""Audit archived bars and reproduce causal candle summaries for 1990-1999."""

import io
import json
import tarfile
from argparse import ArgumentParser
from datetime import datetime, timezone
from math import ceil
from pathlib import Path

import exchange_calendars as xcals
import numpy as np
import pandas as pd

from tools.long_history.prices_member_audit import (
    EXIT_GAPS, MARKET, MEMBERS, NO_TRADE, PRICES, RAW, ROOT, file_evidence, price_flags,
)


FIRST, LAST = pd.Timestamp('1990-01-01'), pd.Timestamp('1999-12-31')
TICKERS = ('AAPL', 'IBM', 'KO')
ABSENT_CANDLE_CONTROL = 'ENRNQ-200411'
WINDOWS = (21, 63)
QUANTILES = {'q05': .05, 'median': .5, 'q95': .95}
PERIODS = {'1990_1994': ('1990', '1994'), '1995_1999': ('1995', '1999')}
BAR = ['open', 'high', 'low', 'close', 'volume']
CMU_ROOT = ROOT / '.research_work/long_history/s02_early_coverage_round3/raw'
CMU = CMU_ROOT / 'cmu_history.tar.gz'
CMU_CATALOG = CMU_ROOT / 'cmu_history.txt'
OUTPUT = RAW / 'candle_pilot_1990'
PLOT = ROOT / 'research/long_history/candle_pilot_1990_boxplot.png'
REPORT_DATES = pd.to_datetime(['1992-12-31', '1994-12-30', '1999-12-31'])
KO_REPORT = ('https://investors.coca-colacompany.com/_assets/_e651d8ca9b7c4138098b4871af1d3bad/'
             'cocacolacompany/db/892/10383/annual_report/1992.pdf')
KO_REPORT_CLOSES = (27.13, 27.25, 32.25, 40.13, 40.88, 40.00, 40.50, 41.88)


def load_sources(calendar):
    tickers = [*TICKERS, ABSENT_CANDLE_CONTROL]
    prices = pd.read_parquet(
        PRICES, columns=['date', 'ticker', 'source', 'adj_close', *BAR],
        filters=[('ticker', 'in', tickers), ('date', '>=', FIRST), ('date', '<=', LAST)],
    )
    members = pd.read_parquet(MEMBERS).set_index('ticker')
    catalog = dict(line.split(', ', 1) for line in CMU_CATALOG.read_text(encoding='utf-8').splitlines()
                   if line and not line.startswith('#'))
    no_trade = pd.read_csv(NO_TRADE, parse_dates=['date']).set_index('ticker')
    declared_exits = pd.read_csv(EXIT_GAPS, parse_dates=['last_trade', 'last_member_day'])
    assert not declared_exits.loc[declared_exits.ticker.isin(tickers), 'last_member_day'].between(FIRST, LAST).any()

    cmu = {}
    with tarfile.open(CMU, mode='r|gz') as archive:
        for member in archive:
            ticker = Path(member.name).stem
            if member.isfile() and member.name.endswith('.csv') and ticker in TICKERS:
                raw = archive.extractfile(member).read()
                assert ticker not in cmu and catalog[ticker].encode() in raw.splitlines()[0]
                series = pd.read_csv(io.BytesIO(raw), sep=r'[,\t]', engine='python', comment='#',
                                     names=['date', 'close', 'volume', 'open', 'low', 'high'], parse_dates=['date'])
                cmu[ticker] = series.assign(source='cmu', adj_close=np.nan)
    assert set(cmu) == set(TICKERS)

    for ticker in tickers:
        interval = members.loc[ticker]
        assert interval.start <= calendar[0] and (pd.isna(interval.end) or interval.end > calendar[-1])
        frames = {'johnbrick': prices.loc[prices.ticker.eq(ticker)]}
        if ticker in cmu:
            frames['cmu'] = cmu[ticker]
        for name, source in frames.items():
            source = source.loc[source.date.between(FIRST, LAST)].set_index('date')
            assert source.index.is_unique, (ticker, name, 'duplicate sessions')
            off_calendar = source.index.difference(calendar)
            frame = source.reindex(calendar)
            frame['listed_no_trade'] = frame.index.isin(no_trade.loc[no_trade.index == ticker, 'date'])
            frame['provider_exit_gap'] = False
            yield ticker, name, price_flags(frame), list(off_calendar.strftime('%Y-%m-%d')), catalog.get(ticker)


def candles(frame):
    o, h, l, c = (frame[column].where(frame.valid_ohlcv_row) for column in BAR[:4])
    hi, lo = np.maximum(o, c), np.minimum(o, c)
    return pd.DataFrame({'body': (c - o) / o, 'range': (h - l) / o,
                         'upper_wick': (h - hi) / o, 'lower_wick': (lo - l) / o})


def adjusted_returns(frame):
    close = frame.adj_close.where(frame.valid_adj_close_row)
    return (close / close.shift(1) - 1).where(frame.source.eq(frame.source.shift(1))).rename('adjusted_return')


def rolling_features(data):
    out = {}
    for window in WINDOWS:
        roll = data.rolling(window, min_periods=window)
        for label, probability in QUANTILES.items():
            for col, values in roll.quantile(probability, interpolation='linear').items():
                out[f'{col}_{label}_{window}'] = values
        if 'adjusted_return' in data:
            daily = data.adjusted_return
            losses = -daily.clip(upper=0)
            negative = daily.lt(0).where(daily.notna())
            out[f'negative_fraction_{window}'] = negative.rolling(window, min_periods=window).mean()
            tail_count = ceil(.05 * window)
            out[f'loss_tail_mean_{window}'] = losses.rolling(window, min_periods=window).apply(
                lambda loss: np.sort(loss)[-tail_count:].mean(), raw=True)
    return pd.DataFrame(out, index=data.index)


def verify_features(data, results):
    cutoff = data.index.searchsorted(pd.Timestamp('1998-01-01'))
    pd.testing.assert_frame_equal(rolling_features(data.iloc[:cutoff]), results.iloc[:cutoff])
    for col, series in data.items():
        for window in WINDOWS:
            bars = np.lib.stride_tricks.sliding_window_view(series.to_numpy(), window)
            complete = np.isfinite(bars).all(axis=1)
            for name, probability in QUANTILES.items():
                calculated = results[f'{col}_{name}_{window}'].iloc[window - 1:].to_numpy()
                assert np.array_equal(np.isfinite(calculated), complete)
                reference = np.quantile(bars[complete], probability, axis=1, method='linear')
                np.testing.assert_allclose(calculated[complete], reference, rtol=1e-12, atol=1e-14)
            if col == 'adjusted_return':
                full_returns = bars[complete]
                side_share = (full_returns < 0).mean(axis=1)
                sorted_losses = np.sort(np.maximum(-full_returns, 0), axis=1)
                tail_mean = sorted_losses[:, -ceil(.05 * window):].mean(axis=1)
                for measure, expected in [('negative_fraction', side_share), ('loss_tail_mean', tail_mean)]:
                    calculated = results[f'{measure}_{window}'].iloc[window - 1:].to_numpy()
                    assert np.array_equal(np.isfinite(calculated), complete)
                    np.testing.assert_allclose(calculated[complete], expected, rtol=1e-12, atol=1e-14)


def summary(ticker, name, frame, features, off_calendar, identity):
    metrics = {'ticker': ticker, 'archive': name, 'cmu_catalog_label': identity,
               'off_calendar': off_calendar, 'listed_no_trade': int(frame.nontrade_union.sum()),
               'periods': {}}
    for label, (first, last) in PERIODS.items():
        bars = frame.loc[first:last]
        result = features.reindex(bars.index)
        metrics['periods'][label] = {
            'sessions': len(bars), 'rows': int(bars.exact_price_row.sum()),
            'valid_close': int(bars.valid_close_row.sum()), 'valid_ohlcv': int(bars.valid_ohlcv_row.sum()),
            'first_valid_ohlcv': next(iter(bars.index[bars.valid_ohlcv_row].strftime('%Y-%m-%d')), None),
            'sources': bars.source.value_counts().to_dict(),
            'complete_windows': {col: int(result[col].notna().sum()) for window in WINDOWS
                                 for col in [f'body_median_{window}', f'adjusted_return_median_{window}']
                                 if col in result},
        }
    return metrics


def verify_ko_close_basis(frame):
    close = frame.loc['1991':'1992', 'close']
    quarter_ends = close.groupby(close.index.to_period('Q')).tail(1)
    adjusted = quarter_ends.where(quarter_ends.index >= '1992-05-12', quarter_ends / 2)
    np.testing.assert_allclose(adjusted, KO_REPORT_CLOSES, rtol=0, atol=.005 + 1e-12)
    return {'source': KO_REPORT, 'section': 'Stock Prices (p. 67)',
            'records': [{'date': str(day.date()), 'cmu_close': raw, 'cmu_1992_split_basis': value,
                         'issuer_close': issuer} for day, raw, value, issuer in
                        zip(quarter_ends.index, quarter_ends, adjusted, KO_REPORT_CLOSES, strict=True)]}


def plot_common_candles(common):
    import matplotlib
    matplotlib.use('Agg')
    from matplotlib import pyplot as plt

    fig, axes = plt.subplots(1, 3, sharey=True, figsize=(9.4, 3.5))
    fig.subplots_adjust(left=.095, right=.99, bottom=.22, top=.79, wspace=.23)
    fig.suptitle('Диапазон и тени дневных свечей', x=.095, y=.975, ha='left', fontsize=15, weight='bold')
    sessions = f'{len(common):,}'.replace(',', ' ')
    fig.text(.095, .88, f'Johnbrick, исходные строки Yahoo. {sessions} общих сессий, 1995-1999',
             fontsize=9, color='#475569')
    for axis, ticker in zip(axes, TICKERS, strict=True):
        values = [common[ticker, metric] * 100 for metric in ('range', 'upper_wick', 'lower_wick')]
        axis.boxplot(values, whis=(5, 95), showfliers=False, patch_artist=True,
                     tick_labels=['Диапазон', 'Верхняя\nтень', 'Нижняя\nтень'],
                     boxprops={'facecolor': '#bfdbfe', 'edgecolor': '#2563eb'},
                     medianprops={'color': '#172554', 'linewidth': 1.6},
                     whiskerprops={'color': '#2563eb'}, capprops={'color': '#2563eb'})
        axis.set_title(ticker, fontsize=10, weight='bold')
        axis.grid(axis='y', color='#e2e8f0', linewidth=.8)
        axis.set_axisbelow(True)
        axis.set_ylim(bottom=0)
        axis.tick_params(axis='both', labelsize=8)
        axis.spines[['top', 'right']].set_visible(False)
    axes[0].set_ylabel('Доля от цены открытия, %', fontsize=9)
    fig.text(.095, .035, 'Границы ящика - 25-й и 75-й процентили, линия - медиана, концы усов - 5-й и 95-й.',
             fontsize=8, color='#475569')
    fig.savefig(PLOT, dpi=155, facecolor='white')
    plt.close(fig)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--plot', action='store_true', help='Reproduce the chart using matplotlib')
    args = parser.parse_args()
    started = datetime.now(timezone.utc).isoformat()
    calendar = xcals.get_calendar('XNYS', start=str(FIRST.date()), end=str(LAST.date())).sessions.rename('date')
    baseline = pd.read_csv(MARKET, usecols=['date'], parse_dates=['date']).date
    assert calendar[calendar.year == 1999].equals(pd.DatetimeIndex(baseline[baseline.dt.year == 1999]))

    series, coverage, comparisons, vectors, chart = {}, [], {}, [], {}
    price_basis = None
    for ticker, archive, frame, off_calendar, identity in load_sources(calendar):
        shape = candles(frame)
        np.testing.assert_allclose(shape['range'], shape['body'].abs() + shape.upper_wick + shape.lower_wick,
                                   rtol=1e-12, atol=1e-14, equal_nan=True)
        scaled = frame.copy()
        scaled[BAR[:4]] *= np.where(calendar.year < 1995, 32.7, .29)[:, None]
        np.testing.assert_allclose(shape, candles(scaled), rtol=1e-12, atol=1e-14, equal_nan=True)
        data = shape if archive == 'cmu' else shape.join(adjusted_returns(frame))
        features = rolling_features(data)
        verify_features(data, features)
        coverage.append(summary(ticker, archive, frame, features, off_calendar, identity))
        series[ticker, archive] = shape
        vectors.append(data.join(features).assign(ticker=ticker, archive=archive).reset_index())
        if archive == 'johnbrick' and ticker in TICKERS:
            chart[ticker] = shape.loc['1995':'1999'].where(frame.source.eq('yahoo'), axis=0)
        if (ticker, archive) == ('KO', 'cmu'):
            price_basis = verify_ko_close_basis(frame)

    for ticker in TICKERS:
        delta = (series[ticker, 'cmu'] - series[ticker, 'johnbrick']).dropna().abs()
        comparisons[ticker] = {
            'common_ohlcv_days': len(delta), 'days_with_any_error_over_0_005': int(delta.gt(.005).any(axis=1).sum()),
            'absolute_error_q95_by_feature': delta.quantile(.95).to_dict(),
        }
    OUTPUT.mkdir(parents=True, exist_ok=True)
    vectors = pd.concat(vectors, ignore_index=True)
    vectors.to_parquet(OUTPUT / 'features.parquet', index=False)
    columns = ['date', 'ticker', 'archive', *(c for c in vectors if c.endswith(('_21', '_63')))]
    vectors.loc[vectors.date.isin(REPORT_DATES), columns].to_csv(OUTPUT / 'example_windows.csv', index=False)
    common_chart = pd.concat(chart, axis=1).dropna()
    outputs = [OUTPUT / 'features.parquet', OUTPUT / 'example_windows.csv']
    if args.plot:
        plot_common_candles(common_chart)
        outputs.append(PLOT)
    inputs = [PRICES, MEMBERS, NO_TRADE, EXIT_GAPS, MARKET, CMU, CMU_CATALOG]
    template = json.loads((ROOT / 'research/contracts/experiment_template.json').read_text(encoding='utf-8'))
    template.update(run_id='candle_qa_1990_1999_v1', status='completed_local_qa', stage='development',
                    reason_for_run='Measure eligible OHLCV and causal descriptive windows; fit no models.',
                    protocol_id='candle_pilot_1990', configuration={'windows': WINDOWS, 'quantiles': QUANTILES,
                        'sessions': 'XNYS', 'tickers': TICKERS, 'end_inclusive': True,
                        'prices': 'Johnbrick adjusted close for returns; same-source adjacent sessions only',
                        'candle_basis': 'Open-normalized within each daily source bar', 'models_fitted': 0},
                    code_version_or_hash=file_evidence(Path(__file__))['sha256'],
                    input_hashes={p.name: file_evidence(p) for p in inputs},
                    data_period=[str(FIRST.date()), str(LAST.date())], started_at=started,
                    ended_at=datetime.now(timezone.utc).isoformat(),
                    outputs=[file_evidence(path) for path in outputs],
                    metrics={'calendar_sessions': len(calendar), 'coverage': coverage, 'common_candle_comparison': comparisons,
                             'ko_close_basis_check': price_basis, 'chart_common_yahoo_sessions': len(common_chart)},
                    review={'checks': ['exact date and source', '1999 agreement with existing calendar',
                                      'candle decomposition and price-scale invariance',
                                      'past-prefix equality and independent full-window checks',
                                      'eight quarter end CMU closes vs split-adjusted issuer closes'],
                            'unresolved': ['historical first publication', 'broad universe and executable prices']})
    (OUTPUT / 'result.json').write_text(json.dumps(template, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    print(OUTPUT / 'result.json')


if __name__ == '__main__':
    main()
