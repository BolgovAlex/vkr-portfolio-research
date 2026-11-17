"""Reproduce early/FNSPID/late acquisition and common-session return diagnostics."""

import hashlib
import io
import json
import zipfile
from collections import Counter
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlparse

import numpy as np
import pandas as pd

from prices_member_audit import MARKET, OUT, RAW, ROOT, file_evidence
from prices_yahoo_probe import COHORT


V1 = ROOT / 'data/release_v1/prices'
ADMISSION = V1 / 'admission.csv'
REGISTER = V1 / 'source_register.csv'
MASTER = ROOT / 'data/release_v1/identity/security_master.csv'
MID = V1 / 'analytical_admitted_daily.parquet'
ARCHIVE = ROOT / '.research_work/first_research/prices/cache/full_history.zip'
ARCHIVE_NOTE = ROOT / '.research_work/community_data_audit/fnspid_archive_check.json'
EARLY_LOG = OUT / 'yahoo_early_requests.jsonl'
DELISTED = 'LEH LEHMQ WM WAMU WAMUQ ENE ENRNQ WCOM WCOEQ TWTR ATVI SIVB SBNY FRC STI'.split()
FIELDS = ['open', 'high', 'low', 'close', 'adjusted_close', 'volume']


def yahoo_frame(path, ticker):
    result = json.loads(path.read_bytes())['chart']['result'][0]
    meta = result['meta']
    assert meta['symbol'] == ticker and meta['currency'] == 'USD' and meta['instrumentType'] == 'EQUITY'
    assert meta['dataGranularity'] == '1d' and meta['exchangeTimezoneName'] == 'America/New_York'
    dates = (pd.to_datetime(result['timestamp'], unit='s', utc=True).tz_convert('America/New_York')
             .tz_localize(None).normalize())
    bars = pd.DataFrame(result['indicators']['quote'][0], index=dates)
    bars['adjusted_close'] = result['indicators']['adjclose'][0]['adjclose']
    return bars[FIELDS].sort_index()


def archive_frame(body):
    data = pd.read_csv(io.BytesIO(body), low_memory=False, encoding='utf-8-sig')
    data.columns = data.columns.str.strip().str.lower().str.replace(' ', '_')
    data = data.rename(columns={'adj_close': 'adjusted_close'})
    assert set(FIELDS + ['date']) <= set(data.columns)
    index = pd.to_datetime(data.date.astype(str).str[:10], format='%Y-%m-%d', errors='coerce')
    frame = data[FIELDS].apply(pd.to_numeric, errors='coerce').set_index(index)
    return frame.sort_index()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def view(frame, sessions, ticker, source, window):
    valid = frame.adjusted_close.gt(0) & np.isfinite(frame.adjusted_close) & frame.close.gt(0) & np.isfinite(frame.close)
    on_calendar = frame.index.isin(sessions)
    duplicates = frame.index.duplicated(keep=False)
    correct = frame.loc[on_calendar & valid & ~duplicates].copy()
    if len(correct):
        span = sessions[(sessions >= correct.index.min()) & (sessions <= correct.index.max())]
        missing = span.difference(correct.index)
    else:
        span = missing = pd.DatetimeIndex([])
    latest = sessions[-1]
    summary = {'ticker': ticker, 'source': source, 'window': window, 'rows_raw_in_window': len(frame),
               'observed_close_rows': len(correct), 'span_sessions': len(span),
               'missing_sessions_inside_observed_span': len(missing),
               'first_observed': correct.index.min(), 'last_observed': correct.index.max(),
               'off_calendar_rows': int((~on_calendar).sum()), 'duplicate_rows': int(duplicates.sum()),
               'window_last_session_present': latest in correct.index,
               'window_first_session_present': sessions[0] in correct.index}
    gaps = [{'ticker': ticker, 'source': source, 'window': window, 'date': day} for day in missing]
    return correct, summary, gaps


def compare(ticker, comparison, left, right, session_number):
    data = pd.concat([left.rename('a'), right.rename('b')], axis=1, join='inner').sort_index()
    data = data.loc[(data > 0).all(axis=1) & np.isfinite(data).all(axis=1)]
    consecutive = session_number.reindex(data.index).diff().eq(1)
    returns = data.pct_change(fill_method=None).loc[consecutive]
    difference_bp = (returns.a - returns.b).mul(10000).abs()
    summary = {'ticker': ticker, 'comparison': comparison, 'common_price_sessions': len(data),
               'common_adjacent_return_edges': len(difference_bp),
               'abs_delta_gt_1bp': int(difference_bp.gt(1).sum()),
               'abs_delta_gt_50bp': int(difference_bp.gt(50).sum()),
               'median_abs_delta_bp': difference_bp.median(), 'max_abs_delta_bp': difference_bp.max()}
    largest = difference_bp.loc[difference_bp.gt(50)].sort_values(ascending=False)
    exceptions = [{'ticker': ticker, 'comparison': comparison, 'date': date, 'abs_delta_bp': delta}
                  for date, delta in largest.items()]
    return summary, exceptions


def main():
    started = datetime.now(timezone.utc).isoformat()
    keys = [ticker for symbols in COHORT.values() for ticker in symbols.split()]
    admitted = pd.read_csv(ADMISSION).set_index('source_symbol').loc[keys]
    assert admitted.analytical_admitted.all() and admitted.provider_symbol.tolist() == keys
    register = pd.read_csv(REGISTER).set_index('source_symbol').loc[keys]
    master = pd.read_csv(MASTER).set_index('source_symbol').loc[keys]
    calendar = pd.DatetimeIndex(pd.read_csv(MARKET, usecols=['date'], parse_dates=['date']).date)
    early_sessions = calendar[(calendar.year >= 1999) & (calendar.year <= 2006)]
    late_sessions = calendar[(calendar.year >= 2022) & (calendar.year <= 2025)]
    session_number = pd.Series(np.arange(len(calendar)), index=calendar)
    early_log = {row['ticker']: row for row in map(json.loads, EARLY_LOG.read_text().splitlines())}
    assert set(early_log) == set(keys)
    retries = {row['ticker']: row for row in map(json.loads, (V1 / 'retry_future.jsonl').read_text().splitlines())
               if row['status'] == 'downloaded'}
    middle = pd.read_parquet(MID, columns=['date', 'source_symbol', 'adjusted_close'],
                             filters=[('source_symbol', 'in', keys)])
    middle.date = pd.to_datetime(middle.date)
    candidate = pd.read_parquet(RAW / 'member_daily.parquet', columns=['ticker', 'date', 'adj_close', 'valid_adj_close_row'],
                                filters=[('ticker', 'in', keys), ('valid_adj_close_row', '==', True)])
    archive_verified = file_evidence(ARCHIVE)
    expected = json.loads(ARCHIVE_NOTE.read_text(encoding='utf-8'))
    assert archive_verified['sha256'] == expected['source_archive_sha256']

    coverage, gap_log, derived, comparison, exceptions, provenance, delist = [], [], [], [], [], [], []
    with zipfile.ZipFile(ARCHIVE) as archive:
        names = archive.namelist()
        for ticker in keys + list(dict.fromkeys(DELISTED)):
            name = f'full_history/{ticker}.csv'
            matches = [member for member in names if member.casefold() == name.casefold()]
            archived = pd.DataFrame(columns=FIELDS, index=pd.DatetimeIndex([]), dtype=float)
            if name in matches:
                body = archive.read(name)
                archived = archive_frame(body)
                provenance.append({'ticker': ticker, 'source': 'fnspid_archive', 'status': 'exact_zip_member',
                                   'file': name, 'sha256': digest(body), 'bytes': len(body)})
            if ticker in DELISTED:
                delist.append({'ticker': ticker, 'exact_zip_member': name if name in matches else None,
                               'casefold_members': '|'.join(matches), 'rows': len(archived),
                               'first_date': archived.index.min(), 'last_date': archived.index.max(),
                               'status': 'literal_series_identity_and_endpoint_unverified' if len(archived) else 'exact_archive_series_absent'})
                continue

            early_log_row = early_log[ticker]
            if early_log_row.get('file'):
                early_path = ROOT / early_log_row['file']
                assert file_evidence(early_path)['sha256'] == early_log_row['sha256']
            early = (yahoo_frame(early_path, ticker) if early_log_row['status'] == 'downloaded'
                     else pd.DataFrame(columns=FIELDS, index=pd.DatetimeIndex([]), dtype=float))
            late_path = ROOT / register.at[ticker, 'future_metadata_file']
            request_path = V1 / f'raw/future_{ticker}.request.json'
            request = retries[ticker] if ticker in retries else json.loads(request_path.read_bytes())
            info = file_evidence(late_path)
            assert info['sha256'] == request['sha256'] == register.at[ticker, 'future_metadata_sha256']
            query = parse_qs(urlparse(request['url']).query)
            assert request['http_status'] == 200 and query['interval'] == ['1d'] and query['period1'] == ['1640995200']
            late = yahoo_frame(late_path, ticker)
            provenance.append({'ticker': ticker, 'source': 'yahoo_late_reused', **info, 'url': request['url'],
                               'retrieved_at': request['downloaded_at_utc'], 'status': request['status']})

            for frame, source, sessions, window in [(early, 'yahoo_early_direct', early_sessions, '1999_2006'),
                    (late, 'yahoo_late_reused', late_sessions, '2022_2025'),
                    (archived, 'fnspid_archive', early_sessions, '1999_2006'),
                    (archived, 'fnspid_archive', late_sessions, '2022_2025')]:
                frame = frame.loc[frame.index.to_series().between(sessions[0], sessions[-1])]
                accepted, stats, gaps = view(frame, sessions, ticker, source, window)
                coverage.append({**stats, 'sector_probe': early_log_row['sector'],
                                 'v1_valid_from': master.at[ticker, 'valid_from'],
                                 'v1_bound_reason': master.at[ticker, 'first_trade_bound_reason'],
                                 'v1_id_only_context': master.at[ticker, 'security_id']})
                gap_log.extend(gaps)
                if source.startswith('yahoo') and len(accepted):
                    derived.append(accepted.rename_axis('date').reset_index().assign(
                        ticker=ticker, window=window, source=source, security_identity_admitted=False,
                        execution_admitted=False))
            john = candidate.loc[candidate.ticker.eq(ticker)].set_index('date').adj_close.sort_index()
            old = middle.loc[middle.source_symbol.eq(ticker)].set_index('date').adjusted_close.sort_index()
            left_archive = archived.loc[~archived.index.duplicated(keep=False)].adjusted_close
            for label, left, right in [('yahoo_early_vs_johnbrick', early.adjusted_close, john),
                   ('yahoo_early_vs_fnspid', early.adjusted_close, left_archive),
                   ('release_v1_vs_johnbrick', old, john),
                   ('yahoo_late_vs_johnbrick', late.loc[late.index.year <= 2025].adjusted_close, john)]:
                stats, flags = compare(ticker, label, left, right, session_number)
                comparison.append(stats)
                exceptions.extend(flags)

    datasets = {'quote_check_spans.csv': coverage, 'quote_check_internal_gaps.csv': gap_log,
                'quote_check_adjusted_comparison.csv': comparison, 'quote_check_large_deltas.csv': exceptions,
                'fnspid_delisted_exact.csv': delist, 'quote_check_raw_provenance.csv': provenance}
    schema_empty = {'quote_check_internal_gaps.csv': ['ticker', 'source', 'window', 'date'],
                    'quote_check_large_deltas.csv': ['ticker', 'comparison', 'date', 'abs_delta_bp']}
    for name, values in datasets.items():
        pd.DataFrame(values, columns=schema_empty.get(name)).to_csv(OUT / name, index=False, date_format='%Y-%m-%d')
    local = RAW / 'quote_check_yahoo_daily.parquet'
    pd.concat(derived, ignore_index=True).to_parquet(local, index=False, compression='zstd')
    audit = pd.DataFrame(coverage)
    audit['full_window'] = (audit.window_first_session_present & audit.window_last_session_present
                            & audit.missing_sessions_inside_observed_span.eq(0))
    span_summary = (audit.groupby(['source', 'window']).agg(
        rows=('observed_close_rows', 'sum'), tickers_with_rows=('observed_close_rows', lambda x: int(x.gt(0).sum())),
        exact_full_window_tickers=('full_window', 'sum'), within_span_missing=('missing_sessions_inside_observed_span', 'sum'),
        tickers_with_within_span_gaps=('missing_sessions_inside_observed_span', lambda x: int(x.gt(0).sum())),
        exact_first_session_tickers=('window_first_session_present', 'sum'),
        exact_last_session_tickers=('window_last_session_present', 'sum')).reset_index().to_dict('records'))
    compare_summary = (pd.DataFrame(comparison).groupby('comparison').agg(
        edges=('common_adjacent_return_edges', 'sum'), tickers=('common_adjacent_return_edges', lambda x: int(x.gt(0).sum())),
        deltas_gt_1bp=('abs_delta_gt_1bp', 'sum'), deltas_gt_50bp=('abs_delta_gt_50bp', 'sum'),
        max_delta_bp=('max_abs_delta_bp', 'max')).reset_index().to_dict('records'))
    summary = {'run_id': 'early_late_76_quote_checks_v1', 'started_at': started,
        'ended_at': datetime.now(timezone.utc).isoformat(), 'status': 'completed_candidate_data_audit',
        'configuration': {'fixed_cohort': COHORT, 'cohort_n': len(keys), 'seed': None, 'models_fitted': 0,
            'returns': 'Differences of simple adjusted close returns only on common adjacent XNYS dates; no filling.',
            'caveat': 'Exact provider labels only; cross-source descendants may share Yahoo and disagree in historical basis.'},
        'raw_inputs': [file_evidence(path) for path in (ADMISSION, REGISTER, MASTER, MID, MARKET, EARLY_LOG,
                       RAW / 'member_daily.parquet', ROOT / 'tools/long_history/prices_source_checks.py',
                       ROOT / 'tools/long_history/prices_yahoo_probe.py', V1 / 'retry_future.jsonl')] + [archive_verified],
        'fnspid_revision': expected['revision'], 'fnspid_url': expected['url'],
        'early_yahoo_http_statuses': Counter(str(row['http_status']) for row in early_log.values()),
        'span_summary': span_summary, 'comparison_summary': compare_summary,
        'output_hashes': [file_evidence(OUT / name) for name in datasets], 'local_quote_view': file_evidence(local)}
    (OUT / 'quote_check_manifest.json').write_text(json.dumps(summary, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    print(json.dumps({'span_summary': span_summary, 'comparison_summary': compare_summary}, indent=2))


if __name__ == '__main__':
    main()
