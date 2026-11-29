"""Audit daily OHLCV from Kibot for every remaining early S02 window."""

from argparse import ArgumentParser
import csv
from collections import Counter
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path

import exchange_calendars as xcals
import pandas as pd

from tools.repro.s02_finnhub_window_screen import (
    BAR, CLOSE_REL_TOL, PINNED, WINDOW, daily_matrices, read_compressed_csv, read_mapping,
)
from tools.repro.s02_yahoo_1996_expansion import MIN_NAMES, S02, checked, original_admission
from audit_dated_candles import provider_windows


OUT = S02 / 'kibot_daily_expansion'
EARLIEST = '1989-01-01'
YAHOO = S02 / 'yahoo_1996_expansion/result.json'


def historical_symbol(label):
    if label[-7:-6] == '-' and label[-6:].isdigit():
        return label[:-7]
    return label


def source_plan(inputs, replay):
    for name, digest in PINNED.items():
        checked(inputs / name, digest)
    yahoo = json.loads(YAHOO.read_text())
    original = pd.read_csv(S02 / 'monthly_dated_candles.csv', parse_dates=['date']).set_index('date')
    baseline = original.union_253.copy()
    for signal, expansion in yahoo['windows'].items():
        assert baseline.at[signal] == expansion['original_count']
        baseline.at[signal] = expansion['augmented_count']
    assert int(baseline.ge(MIN_NAMES).sum()) == yahoo['admitted_months_augmented']
    targets = baseline.index[baseline.lt(MIN_NAMES)]
    calendar = xcals.get_calendar('XNYS', start='1988-12-01', end=targets[-1])
    days = calendar.sessions_in_range(EARLIEST, targets[-1]).tz_localize(None)
    links = read_mapping(inputs, pd.read_parquet(inputs / 'membership_intervals.parquet'), targets)
    assert links.groupby('date').size().eq(500).all()
    assert not links.loc[links.permno.notna()].duplicated(['date', 'permno']).any()
    _, admitted = original_admission(inputs, replay, links, days)
    for day in targets:
        admitted[day].update(yahoo['windows'].get(day.date().isoformat(), {}).get('added', ()))
        assert len(admitted[day]) == baseline.at[day]
    covered = links.apply(lambda row: row.ticker in admitted[row.date], axis=1)
    candidates = links.loc[~covered & links.permno.notna() & ~links.wrds_ticker_conflict].copy()
    candidates['provider_symbol'] = candidates.ticker.map(historical_symbol)
    direct = candidates.apply(lambda row: row.provider_symbol in row.aliases, axis=1)
    candidates = candidates.loc[direct].copy()
    assert not candidates.duplicated(['date', 'ticker']).any()
    return baseline, days, candidates


def load_bars(path, receipts_path, requested, days):
    receipts = json.loads(receipts_path.read_text())
    assert set(receipts) == set(requested)
    frames = []
    for symbol, receipt in receipts.items():
        if receipt['status'] != 'daily_csv':
            continue
        source = checked(path / f'{symbol}.csv', receipt['sha256'])
        bars = pd.read_csv(source, names=['date', *BAR], parse_dates=['date'], date_format='%m/%d/%Y')
        assert len(bars) == receipt['rows']
        assert bars.date.iloc[0].strftime('%m/%d/%Y') == receipt['first_date']
        assert bars.date.iloc[-1].strftime('%m/%d/%Y') == receipt['last_date']
        assert bars.date.is_monotonic_increasing
        frames.append(bars.loc[bars.date.isin(days)].assign(symbol=symbol))
    counts = dict(sorted(Counter(row['status'] for row in receipts.values()).items()))
    return pd.concat(frames, ignore_index=True), counts


def independent_closes(inputs, candidates, days):
    raw = read_compressed_csv(inputs / 'crsp-kaggle-meliodaz.zip', days, 'PERMNO',
                              set(candidates.permno.astype(int)), ['date', 'PERMNO', 'PRC'])
    raw = raw.drop_duplicates(['date', 'PERMNO'], keep=False)
    return raw.pivot(index='date', columns='PERMNO', values='PRC').reindex(days)


def verified_matches(candidates, bars, days, signed_prc, occupied_symbols):
    candidates = candidates.assign(aliases=candidates.provider_symbol.map(lambda symbol: (symbol,)))
    source = daily_matrices(bars, days)
    _, matches = provider_windows(source, signed_prc, candidates)
    exact = matches.loc[matches.valid_253].copy()
    occupied = pd.MultiIndex.from_arrays([exact.date.dt.strftime('%Y-%m-%d'), exact.aliases])
    exact = exact.loc[~occupied.isin(occupied_symbols)]
    exact = exact.loc[~exact.duplicated(['date', 'ticker'], keep=False) &
                      ~exact.duplicated(['date', 'aliases'], keep=False)]
    assert not exact.duplicated(['date', 'ticker']).any()
    close, _ = source
    result = []
    for row in exact.itertuples(index=False):
        end = days.get_loc(row.date)
        window = days[end - WINDOW + 1:end + 1]
        assert len(window) == WINDOW
        observed = close.loc[window, row.aliases]
        anchor = signed_prc.loc[window, row.permno]
        assert (anchor > 0).all() and ((observed - anchor).abs() <= CLOSE_REL_TOL * anchor).all()
        result.append({'date': row.date.date().isoformat(), 'ticker': row.ticker, 'permno': int(row.permno),
                       'source_symbol': row.aliases, 'first_session': window[0].date().isoformat(),
                       'maximum_relative_close_difference': round(float((observed - anchor).abs().div(anchor).max()), 12)})
    return result


def alias_candidates(candidates, baseline, direct_matches):
    already = {(row['date'], row['ticker']) for row in direct_matches}
    dates_with_gaps = {day.date().isoformat() for day, before in baseline.loc[baseline.lt(MIN_NAMES)].items()
                       if before + sum(date == day.date().isoformat() for date, _ in already) < MIN_NAMES}
    remaining = candidates.copy()
    remaining['signal'] = remaining.date.dt.strftime('%Y-%m-%d')
    prior_matches = pd.MultiIndex.from_frame(remaining[['signal', 'ticker']])
    remaining = remaining.loc[remaining.signal.isin(dates_with_gaps) & ~prior_matches.isin(already)]
    alternatives = remaining.explode('aliases')
    alternatives = alternatives.loc[alternatives.aliases.ne(alternatives.provider_symbol)].copy()
    alternatives['provider_symbol'] = alternatives.aliases
    return alternatives


def csv_report(rows):
    output = StringIO()
    writer = csv.DictWriter(output, fieldnames=list(rows[0]), lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue().encode()


def run(inputs, replay, quotes):
    baseline, days, candidates = source_plan(inputs, replay)
    direct_receipts = OUT / 'receipts.json'
    alias_receipts = OUT / 'alias_receipts.json'
    requested = set(candidates.provider_symbol)
    bars, counts = load_bars(quotes, direct_receipts, requested, days)
    signed_prc = independent_closes(inputs, candidates, days)
    direct = verified_matches(candidates, bars, days, signed_prc, ())
    alternate = alias_candidates(candidates, baseline, direct)
    alias_symbols = set(alternate.provider_symbol)
    extra_bars, extra_counts = load_bars(quotes, alias_receipts, alias_symbols - requested, days)
    alias_bars = pd.concat([bars.loc[bars.symbol.isin(alias_symbols)], extra_bars], ignore_index=True)
    occupied = {(row['date'], row['source_symbol']) for row in direct}
    matched_aliases = verified_matches(alternate, alias_bars, days, signed_prc, occupied)
    rows = [{**row, 'screen': kind} for kind, matches in (('historical_symbol', direct), ('dated_alias', matched_aliases))
            for row in matches]
    rows.sort(key=lambda row: (row['date'], row['ticker']))
    keyed = {(row['date'], row['ticker']) for row in rows}
    assert len(keyed) == len(rows)
    assert len({(row['date'], row['source_symbol']) for row in rows}) == len(rows)

    by_date = Counter(row['date'] for row in rows)
    direct_by_date = Counter(row['date'] for row in direct)
    roster_sizes = candidates.groupby('date').size()
    alternate_sizes = alternate.groupby('date').size()
    windows = {}
    new_counts = baseline.copy()
    for day, before in baseline.loc[baseline.lt(MIN_NAMES)].items():
        date = day.date().isoformat()
        count = int(before) + by_date[date]
        assert count <= 500
        new_counts.loc[day] = count
        windows[date] = {
            'constituents': 500, 'before': int(before),
            'historical_symbol_candidates': int(roster_sizes[day]),
            'dated_alias_candidates': int(alternate_sizes.get(day, 0)),
            'after_historical_symbols': int(before) + direct_by_date[date],
            'after': count, 'passes_200': count >= MIN_NAMES,
        }
    additions = csv_report(rows)
    report = {'dates_evaluated': len(windows), 'historical_symbols_requested': len(requested),
              'additional_aliases_requested': len(alias_symbols - requested),
              'historical_symbol_responses': counts, 'additional_alias_responses': extra_counts,
              'historical_symbol_candidate_pairs': len(candidates), 'dated_alias_candidate_pairs': len(alternate),
              'minimum_names': MIN_NAMES, 'sessions_per_name': WINDOW,
              'close_relative_tolerance': CLOSE_REL_TOL, 'months': len(baseline),
              'admitted_months_before': int(baseline.ge(MIN_NAMES).sum()),
              'admitted_months_after': int(new_counts.ge(MIN_NAMES).sum()),
              'newly_admitted_dates': new_counts.index[new_counts.ge(MIN_NAMES) &
                                                      baseline.lt(MIN_NAMES)].strftime('%Y-%m-%d').tolist(),
              'verified_additions_by_screen': {'historical_symbol': len(direct), 'dated_alias': len(matched_aliases)},
              'input_sha256': {p.name: sha256(p.read_bytes()).hexdigest() for p in (direct_receipts, alias_receipts)},
              'prior_yahoo_result_sha256': sha256(YAHOO.read_bytes()).hexdigest(),
              'details_csv_sha256': sha256(additions).hexdigest(),
              'windows': windows}
    return report, additions


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ('inputs', 'audit-output', 'quotes'):
        parser.add_argument(f'--{name}', type=Path, required=True)
    result = parser.add_mutually_exclusive_group(required=True)
    result.add_argument('--check', action='store_true')
    result.add_argument('--output-dir', type=Path)
    args = parser.parse_args()
    report, additions = run(args.inputs, args.audit_output, args.quotes)
    payload = (json.dumps(report, indent=2, ensure_ascii=False) + '\n').encode()
    files = {'result.json': payload, 'added_issues.csv': additions}
    if args.check:
        for name, content in files.items():
            assert (OUT / name).read_bytes() == content, name
    else:
        args.output_dir.mkdir(parents=True, exist_ok=True)
        for name, content in files.items():
            (args.output_dir / name).write_bytes(content)


if __name__ == '__main__':
    main()
