"""Build an additive S03 feature panel from the verified early S02 windows."""

from argparse import ArgumentParser
import json
from pathlib import Path

import numpy as np
import pandas as pd

from tools.data_foundation.market_features import (
    CANDLE_FIELDS, FIELDS, OUT, ROOT, SOURCE_CODES, VOLUME_FIELDS,
    barrier_days, candle_features, close_features, positive, xcals,
)
from tools.repro.s02_finnhub_window_screen import (
    BAR, CLOSE_REL_TOL, PINNED, WINDOW, read_compressed_csv, sha,
)
from tools.repro.s02_yahoo_nominal_probe import local_days, nominal_quote


S02 = ROOT / 'research/stages/s02/extension_1990'
KIBOT = S02 / 'kibot_daily_expansion'
YAHOO = S02 / 'yahoo_1996_expansion'
DEST = OUT / 'verified_early'
KEY = ['signal_date', 'archive_ticker']
PRICES = ['open', 'high', 'low', 'close']
CRSP = 'crsp-kaggle-meliodaz.zip'
PATH_TOL = 0.005
KIBOT_CODE = max(SOURCE_CODES.values()) + 1
PREFIXES = ['1992-11-30', '1994-06-30', '1996-01-31']


def read_json(path):
    return json.loads(path.read_bytes())


def verified_path(path, expected):
    if sha(path) != expected:
        raise ValueError(f'SHA-256 mismatch: {path}')
    return path


def read_kibot(folder, symbol, receipts):
    receipt = receipts[symbol]
    path = verified_path(folder / f'{symbol}.csv', receipt['sha256'])
    if receipt['status'] != 'daily_csv':
        return pd.DataFrame(columns=BAR, index=pd.DatetimeIndex([]), dtype=float)
    rows = pd.read_csv(path, header=None, names=['date', *BAR])
    rows['date'] = pd.to_datetime(rows.date, format='%m/%d/%Y')
    if not (rows.date.is_unique and rows.date.is_monotonic_increasing and len(rows) == receipt['rows']):
        raise ValueError(f'Invalid receipt or session order: {path}')
    return rows.set_index('date')


def accepted_windows():
    kibot = pd.read_csv(KIBOT / 'added_issues.csv', parse_dates=['date', 'first_session'])
    kibot = kibot.assign(source='kibot')
    yahoo = read_json(YAHOO / 'result.json')['quotes']
    rows = [
        (pd.Timestamp(signal), quote['released_label'], quote['permno'], symbol,
         pd.Timestamp(proof['first_session']), 'yahoo')
        for symbol, quote in yahoo.items()
        for signal, proof in quote['windows'].items()
        if proof['qualifies']
    ]
    columns = ['date', 'ticker', 'permno', 'source_symbol', 'first_session', 'source']
    keys = pd.concat([kibot[columns], pd.DataFrame(rows, columns=columns)], ignore_index=True)
    if keys.duplicated(['date', 'ticker']).any() or keys.duplicated(['date', 'permno']).any():
        raise ValueError('Ambiguous issue at signal')
    return keys


def aligned_sources(source, symbol, dates, raw_dir, adj_dir, yahoo_dir, nominal, adjusted, quotes):
    if source == 'kibot':
        raw = read_kibot(raw_dir, symbol, nominal).reindex(dates)
        other = read_kibot(adj_dir, symbol, adjusted).reindex(dates)
        with np.errstate(divide='ignore', invalid='ignore'):
            scales = other[PRICES].div(raw[PRICES])
            same_scale = np.isclose(scales, scales[['close']], rtol=PATH_TOL, atol=0).all(axis=1)
        return raw, other.close.where(same_scale), pd.Series(np.nan, index=dates)
    return aligned_yahoo(verified_path(yahoo_dir / f'{symbol}.json', quotes[symbol]['sha256']), dates)


def aligned_yahoo(quote, dates):
    payload = read_json(quote)['chart']['result'][0]
    dates_from_source = local_days(payload['timestamp'])
    if payload['meta']['currency'] != 'USD' or payload['meta']['exchangeTimezoneName'] != 'America/New_York':
        raise ValueError(f'Unexpected currency or time zone: {quote}')
    _, raw, corrections = nominal_quote(quote, dates)
    series = pd.Series(payload['indicators']['adjclose'][0]['adjclose'], index=dates_from_source, dtype=float)
    split = pd.Series(0., index=dates_from_source).reindex(dates)
    split.loc[split.index.isin(pd.to_datetime(list(corrections)))] = 1.
    return raw, series.reindex(dates), split


def agrees_with_crsp(adjusted, returns, count):
    series = adjusted[-count:]
    factors = 1 + returns[-count + 1:]
    if not (positive(series).all() and positive(factors).all()):
        return False
    wealth = np.r_[1., np.cumprod(factors)]
    return bool(np.isclose(series / series[-1], wealth / wealth[-1], rtol=PATH_TOL, atol=0).all())


def window_features(raw, adjusted, split, returns, source):
    recent = raw[-64:]
    code = KIBOT_CODE if source == 'kibot' else SOURCE_CODES[source]
    codes = np.full((len(recent), 1), code)
    split_column = split[-64:, None]
    with np.errstate(divide='ignore', invalid='ignore'):
        # Raw close here supplies a valid same-session scale for ratios and volume.
        # The overnight ATR is computed separately from independently checked closes.
        base = candle_features([*recent.T[:, :, None], split_column, recent[:, 3, None], codes])
        result = {field: float(base[field][0]) for field in [*CANDLE_FIELDS[:2], *VOLUME_FIELDS]}
        atr_gate = agrees_with_crsp(adjusted, returns, 64)
        result[CANDLE_FIELDS[2]] = np.nan
        if atr_gate:
            candle = candle_features([*recent.T[:, :, None], split_column, adjusted[-64:, None], codes])
            result[CANDLE_FIELDS[2]] = float(candle[CANDLE_FIELDS[2]][0])
        close_gate = agrees_with_crsp(adjusted, returns, WINDOW)
        if close_gate:
            result.update({field: float(value[0]) for field, value in close_features(adjusted[:, None]).items()})
    return {
        'adjusted_close_64_agrees': atr_gate, 'adjusted_close_253_agrees': close_gate,
        **{field: result.get(field, np.nan) for field in FIELDS},
    }


def feature_rows(group, raw, adjusted, split, reference, dates, blocked):
    records = []
    for row in group.itertuples(index=False):
        end = dates.get_loc(row.date) + 1
        window = dates[end - WINDOW:end]
        if len(window) != WINDOW or window[0] != row.first_session:
            raise ValueError(f'Unexpected accepted window: {row}')
        candles = raw.reindex(window).copy()
        ordered = candles.eval('0 < low <= open <= high & low <= close <= high & volume > 0')
        prices = reference.PRC.reindex(window)
        matches = prices.gt(0) & candles.close.sub(prices).abs().div(prices).le(CLOSE_REL_TOL)
        if not (ordered & matches).all():
            raise ValueError(f'Nominal close proof failed: {row}')
        unusable = window.isin(blocked.get(row.ticker, set()))
        candles.loc[unusable] = np.nan
        level = adjusted.reindex(window).where(~unusable)
        detail = window_features(candles[BAR].to_numpy(), level.to_numpy(), split.reindex(window).to_numpy(),
                                 reference.RET.reindex(window).to_numpy(), row.source)
        records.append({
            'signal_date': row.date, 'archive_ticker': row.ticker, 'permno': row.permno,
            'source': row.source, 'source_symbol': row.source_symbol,
            'blocked_sessions_253': int(unusable.sum()), **detail,
        })
    return pd.DataFrame(records)


def assemble_features(keys, crsp, load_history, prefixes=PREFIXES):
    dates = xcals.get_calendar('XNYS', start='1989-01-01', end=keys.date.max()).sessions_in_range(
        keys.first_session.min(), keys.date.max()).tz_localize(None)
    blocked = barrier_days(dates, dates[-1])
    ref = read_compressed_csv(verified_path(crsp, PINNED[CRSP]), dates, 'PERMNO', set(keys.permno),
                              ['date', 'PERMNO', 'PRC', 'RET'])
    ref['RET'] = pd.to_numeric(ref.RET, errors='coerce')
    reference = ref.drop_duplicates(['date', 'PERMNO'], keep=False).set_index(['PERMNO', 'date']).sort_index()
    frames = []
    compared = dict.fromkeys(prefixes, 0)
    for (source, symbol, permno), group in keys.groupby(['source', 'source_symbol', 'permno']):
        inputs = load_history(source, symbol, dates)
        history = (*inputs, reference.loc[permno])
        full = feature_rows(group, *history, dates, blocked)
        for prefix in prefixes:
            cutoff = pd.Timestamp(prefix)
            past = group.loc[group.date.le(cutoff)]
            if len(past):
                trimmed = [item.loc[:cutoff] for item in history]
                actual = feature_rows(past, *trimmed, dates[dates <= cutoff], blocked)
                expected = full.loc[full.signal_date.le(cutoff)].reset_index(drop=True)
                pd.testing.assert_frame_equal(actual, expected, check_exact=True)
                compared[prefix] += len(past)
        frames.append(full)
    features = pd.concat(frames, ignore_index=True).sort_values(KEY).reset_index(drop=True)
    return features, compared


def build(raw_dir, adj_dir, yahoo_dir, crsp):
    nominal = read_json(KIBOT / 'receipts.json') | read_json(KIBOT / 'alias_receipts.json')
    adjusted = read_json(adj_dir / 'receipts.json')
    quotes = read_json(YAHOO / 'sources.json')['quotes']

    def load_history(source, symbol, dates):
        return aligned_sources(source, symbol, dates, raw_dir, adj_dir, yahoo_dir, nominal, adjusted, quotes)

    return assemble_features(accepted_windows(), crsp, load_history)


def compare_coverage(features, earlier_supplements=()):
    previous_paths = [OUT / 'broad_development_features.parquet', OUT / 'early_dated_candle_features.parquet']
    start, end = pd.Timestamp('1990-01-01'), pd.Timestamp('1999-12-31')
    broad = pd.read_parquet(previous_paths[0],
                            filters=[('signal_date', '>=', start), ('signal_date', '<=', end)]).set_index(KEY)
    early = pd.read_parquet(previous_paths[1], columns=[*KEY, 'permno', *CANDLE_FIELDS, *VOLUME_FIELDS]).set_index(KEY)
    addition = features.set_index(KEY)
    if not broad.index.is_unique or not addition.index.is_unique:
        raise ValueError('Duplicate monthly issue key')
    if not addition.index.isin(broad.index).all():
        raise ValueError('Feature key outside frozen broad roster')
    supplements = [early, *(pd.read_parquet(path, columns=[*KEY, 'permno', *FIELDS]).set_index(KEY)
                            for path in earlier_supplements)]
    known_ids = addition['permno']
    prior = broad[FIELDS]
    for source in supplements:
        if not source.index.is_unique or not source.index.isin(broad.index).all():
            raise ValueError('Invalid monthly key in earlier supplement')
        overlap = known_ids.index.intersection(source.index)
        if not known_ids.loc[overlap].eq(source.loc[overlap, 'permno']).all():
            raise ValueError('PERMNO conflict with published early features')
        known_ids = known_ids.combine_first(source['permno'])
        prior = prior.combine_first(source.drop(columns='permno'))[FIELDS]
    proposed = prior.combine_first(addition[FIELDS])[FIELDS]
    month_index = 'signal_date'
    prior_coverage = prior.notna().groupby(level=month_index).sum().add_prefix('prior_')
    new_coverage = proposed.notna().groupby(level=month_index).sum().add_prefix('combined_')
    members = broad.groupby(level=month_index).size().rename('member_rows')
    if len(members) != 120 or not members.eq(500).all():
        raise ValueError('Unexpected monthly denominator')
    coverage = pd.concat([members, prior_coverage, new_coverage], axis=1)
    gains = (new_coverage.sum().to_numpy() - prior_coverage.sum().to_numpy()).astype(int)
    merged = broad.copy()
    merged[FIELDS] = proposed
    return merged.reset_index(), coverage, dict(zip(FIELDS, map(int, gains))), previous_paths + list(earlier_supplements)


def run(raw_dir, adj_dir, yahoo_dir, crsp, output, check, merged_output=None):
    features, prefixes = build(raw_dir, adj_dir, yahoo_dir, crsp)
    proposed, coverage, gains, previous = compare_coverage(features)
    report = {
        'scope': 'retrospective early S03 analytical supplement',
        'nominal_sessions_per_window': WINDOW,
        'nominal_relative_tolerance': CLOSE_REL_TOL,
        'adjusted_bar_scale_and_crsp_return_relative_tolerance': PATH_TOL,
        'rows': len(features), 'signal_dates': features.signal_date.nunique(),
        'rows_by_source': features.source.value_counts().to_dict(),
        'windows_with_blocked_sessions': int(features.blocked_sessions_253.gt(0).sum()),
        'rows_with_64_adjusted_path': int(features.adjusted_close_64_agrees.sum()),
        'rows_with_253_adjusted_path': int(features.adjusted_close_253_agrees.sum()),
        'feature_rows_by_source': {
            source: group[FIELDS].notna().sum().to_dict() for source, group in features.groupby('source')
        },
        'net_nonnull_gains': gains,
        'exact_prefix_rows': prefixes,
        'coverage_denominator': {'months': len(coverage), 'member_rows': int(coverage.member_rows.sum())},
        'input_sha256': {
            path.name: sha(path) for path in [
                KIBOT / 'added_issues.csv', KIBOT / 'receipts.json', KIBOT / 'alias_receipts.json',
                YAHOO / 'result.json', YAHOO / 'sources.json', *previous, crsp,
            ]
        },
        'kibot_adjusted_receipts_sha256': sha(adj_dir / 'receipts.json'),
    }
    report_text = json.dumps(report, indent=2, ensure_ascii=False) + '\n'
    feature_path, coverage_path = output / 'features.parquet', output / 'monthly_coverage.csv'
    report_path, receipt_path = output / 'report.json', output / 'adjusted_receipts.json'
    csv = coverage.to_csv(date_format='%Y-%m-%d')
    receipts = (adj_dir / 'receipts.json').read_bytes()
    if check:
        pd.testing.assert_frame_equal(pd.read_parquet(feature_path), features, check_exact=True)
        assert coverage_path.read_text() == csv
        assert report_path.read_text() == report_text and receipt_path.read_bytes() == receipts
    else:
        output.mkdir(parents=True, exist_ok=True)
        features.to_parquet(feature_path, index=False)
        coverage_path.write_text(csv)
        report_path.write_text(report_text)
        receipt_path.write_bytes(receipts)
    if merged_output:
        proposed.to_parquet(merged_output, index=False)


def main():
    parser = ArgumentParser(description=__doc__)
    for arg in ('kibot-nominal', 'kibot-adjusted', 'yahoo', 'crsp'):
        parser.add_argument(f'--{arg}', required=True, type=Path)
    parser.add_argument('--output', type=Path, default=DEST)
    parser.add_argument('--merged-output', type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    run(args.kibot_nominal, args.kibot_adjusted, args.yahoo, args.crsp, args.output, args.check, args.merged_output)


if __name__ == '__main__':
    main()
