"""Build dated disclosed-membership coverage, analytical eligibility and separate outcome diagnostics."""

import argparse
import json
import re
from pathlib import Path

import numpy as np
import pandas as pd

from collect import OUT, ROOT, digest, json_file
from parse_filings import normalize_name, parse_nport, parse_old_spy, parse_proxy


LOCAL = OUT / 'local'
SESSIONS = ROOT / 'data/long_history/market/sessions.csv'
ARCHIVE = ROOT / '.research_work/long_history/prices/johnbrick_prices.parquet'
NONTRADE = ROOT / '.research_work/long_history/universe/source/johnbrick_no_trade_days.csv'
V1 = ROOT / 'data/release_v1/identity'
KEY = ['signal_date', 'holding_key']
FEATURES = [*(f'momentum_{d}' for d in (21, 63, 126, 252)),
            *(f'volatility_{d}_annualized' for d in (21, 63)), 'drawdown_252']


def load_json(name):
    return json.loads((OUT / name).read_bytes())


def load_reports():
    recent = load_json('source_manifest.json')['nport']
    old_sources = load_json('historical_source_manifest.json')
    older = [parse_old_spy(record) for record in old_sources['old_spy']]
    expected = pd.DataFrame([quality for _, quality in older])
    records = [row for rows, quality in older if quality['exact_total_match'] and len(rows) >= 480 for row in rows]
    records.extend(row for record in recent for row in parse_nport(record))
    positions = pd.DataFrame(records)
    positions['issuer_key'] = positions.issuer_name.map(normalize_name)
    positions['holding_key'] = positions.apply(
        lambda row: row['cusip'] or row['isin'] or f'LEGACY.{row["issuer_key"]}.{row.name}', axis=1)
    positions['price_reported'] = positions.value_usd / positions.shares
    proxies = pd.DataFrame([row for record in old_sources['vanguard_500_proxy'] for row in parse_proxy(record)])
    proxies['issuer_key'] = proxies.issuer_name.map(normalize_name)
    assert proxies.groupby('accession').cusip.nunique().min() >= 450
    assert not positions.duplicated(['accession', 'holding_key']).any()
    return positions, proxies, expected


def load_calendar():
    columns = ['date', 'is_month_end', 'signal_at_utc', 'daily_bar_available_at_utc']
    dates = pd.read_csv(SESSIONS, usecols=columns, parse_dates=['date'])
    dates['signal_at_utc'] = pd.to_datetime(dates.signal_at_utc, utc=True, format='mixed')
    dates['daily_bar_available_at_utc'] = pd.to_datetime(dates.daily_bar_available_at_utc, utc=True, format='mixed')
    assert dates.date.is_unique and dates.date.is_monotonic_increasing
    return dates.set_index('date')


def symbol_key(symbol):
    return symbol.upper().strip().replace('.', '-').replace('/', '-')


def load_quotes(dates, proxies, protocol):
    prices = pd.read_parquet(ARCHIVE, columns=['date', 'ticker', 'close', 'adj_close', 'source'],
                             filters=[('date', '>=', dates.index[0]), ('date', '<=', dates.index[-1])])
    provider_keys = prices.ticker.drop_duplicates().to_frame()
    provider_keys['issuer_ticker'] = provider_keys.ticker.map(symbol_key).str.replace(r'-\d{6}$', '', regex=True)
    provider_keys = provider_keys[provider_keys.issuer_ticker.isin(set(proxies.ticker.map(symbol_key)))]
    providers = provider_keys.groupby('issuer_ticker').ticker.apply(tuple).to_dict()
    prices = prices.loc[prices.ticker.isin(provider_keys.ticker) & prices.date.isin(dates.index)]
    assert not prices.duplicated(['date', 'ticker']).any()
    nontrade = pd.read_csv(NONTRADE, usecols=['date', 'ticker'], parse_dates=['date']).drop_duplicates()
    prices = prices.merge(nontrade.assign(nontrade=True), on=['date', 'ticker'], how='left', validate='one_to_one')
    valid = (prices.source.isin(protocol['candidate_price_sources']) & prices.nontrade.isna() &
             np.isfinite(prices.close) & prices.close.gt(0) &
             np.isfinite(prices.adj_close) & prices.adj_close.gt(0))
    prices.loc[~valid, ['close', 'adj_close']] = np.nan
    quotes = {field: prices.pivot(index='date', columns='ticker', values=field).reindex(dates.index)
              for field in ('close', 'adj_close')}
    return quotes, providers


def snapshot_meta(positions):
    return positions[['accession', 'form', 'report_date', 'available_at_utc']].drop_duplicates().sort_values(
        ['report_date', 'available_at_utc', 'accession'])


def quote_assets(positions, proxies, dates, quotes, providers, protocol, signal_date):
    signal = dates.at[signal_date, 'signal_at_utc']
    previous = snapshot_meta(positions)
    previous = previous.loc[(previous.available_at_utc <= signal) & (previous.report_date <= signal_date)]
    previous = previous.drop_duplicates('report_date', keep='last')
    if previous.empty:
        return [], 'no_reconciled_public_fund_schedule'
    last = previous.iloc[-1]
    is_nport = last.form.startswith('NPORT-P')
    cap = protocol['nport_schedule_max_age_days'] if is_nport else protocol['legacy_schedule_max_age_days']
    if (signal_date - last.report_date).days > cap:
        return [], 'public_fund_schedule_expired'

    # Only the most recent published annual proxy can supply a fresh ticker. Absences are explicit.
    aliases = proxies.loc[proxies.available_at_utc <= signal]
    aliases = aliases.loc[aliases.available_at_utc.eq(aliases.available_at_utc.max())]
    alias_age = None if aliases.empty else (signal_date - aliases.available_at_utc.max().tz_localize(None).normalize()).days
    fresh = alias_age is not None and alias_age <= protocol['fresh_proxy_max_age_days_from_publication']
    by_cusip = {key: frame for key, frame in aliases.groupby('cusip')}
    by_name = {key: frame for key, frame in aliases.groupby('issuer_key')}
    hist = [positions.loc[positions.accession.eq(accession)] for accession in reversed(previous.accession.tolist())]
    left = dates.index.get_loc(signal_date) - protocol['warmup_sessions_including_signal'] + 1
    assert dates.loc[:signal_date, 'daily_bar_available_at_utc'].iloc[-1] <= signal
    first_bar = dates.index[max(left, 0)]
    hist_indices = []
    for frame in hist:
        report_date = frame.report_date.iat[0]
        day = dates.index.asof(report_date)
        hist_indices.append((day, frame, frame.groupby('issuer_key').indices, frame.groupby('cusip').indices))
        if day < first_bar:
            break

    rows = []
    for holding in hist[0].itertuples(index=False):
        alias = by_cusip.get(holding.cusip) if is_nport else by_name.get(holding.issuer_key)
        row = {'signal_date': signal_date, 'signal_at_utc': signal, 'holding_key': holding.holding_key,
               'membership_accession': holding.accession, 'membership_report_date': holding.report_date,
               'membership_available_at_utc': holding.available_at_utc, 'issuer_name': holding.issuer_name,
               'issue_title': holding.issue_title, 'currency': holding.currency, 'investment_country': holding.country,
               'share_category': 'common_equity', 'isin': holding.isin, 'lei': holding.lei,
               'security_id': f'CUSIP.{holding.cusip}' if holding.cusip else (f'ISIN.{holding.isin}' if holding.isin else None),
               'identity_source': 'structured_cusip_or_isin' if is_nport else 'legacy_name_without_cusip',
               'ticker': None, 'provider_ticker': None, 'ticker_evidence_accession': None,
               'ticker_meeting_date': pd.NaT, 'ticker_known_at_utc': pd.NaT, 'ticker_expiry_utc': pd.NaT,
               'ticker_fresh': False, 'has_signal_quote': False, 'warmup_sessions': 0,
               'anchor_count': 0, 'oldest_anchor': pd.NaT, 'max_relative_anchor_error': np.nan,
               'analytical_eligible': False}
        if alias is None:
            row['status'] = 'no_exact_primary_ticker_observation'
        elif len(alias[['cusip', 'ticker']].drop_duplicates()) != 1:
            row['status'] = 'ambiguous_primary_ticker_observation'
        else:
            known = alias.sort_values('meeting_date').iloc[-1]
            row.update(security_id=f'CUSIP.{known.cusip}', ticker=known.ticker, ticker_fresh=fresh,
                       ticker_evidence_accession=known.accession, ticker_meeting_date=known.meeting_date,
                       ticker_known_at_utc=known.available_at_utc,
                       ticker_expiry_utc=known.available_at_utc.normalize() + pd.Timedelta(
                           days=protocol['fresh_proxy_max_age_days_from_publication'] + 1))
            if not is_nport:
                row['identity_source'] = 'unique_exact_spy_issuer_name_and_proxy_cusip'
            if not fresh:
                row['status'] = 'primary_ticker_observation_expired'
            elif not is_nport and len(hist_indices[0][2].get(holding.issuer_key, [])) != 1:
                row['status'] = 'ambiguous_legacy_issue_name'
            else:
                candidates = providers.get(symbol_key(known.ticker), ())
                assess_prices(row, holding, known.cusip, candidates, hist_indices, quotes, left, first_bar, protocol)
        rows.append(row)

    # A CUSIP or provider series may represent only one security within a signal.
    row_table = pd.DataFrame(rows)
    matched = row_table.loc[row_table.analytical_eligible]
    conflict = matched.duplicated('security_id', keep=False) | matched.duplicated('provider_ticker', keep=False)
    for i in matched.index[conflict]:
        rows[i].update(analytical_eligible=False, status='conflicting_same_date_security_or_price_key')
        for field in FEATURES:
            rows[i].pop(field, None)
    return rows, 'cohort_available'


def assess_prices(row, holding, cusip, candidates, hist_indices, quotes, left, first_bar, protocol):
    signal_date = row['signal_date']
    anchors = []
    for day, frame, names, cusips in hist_indices:
        keyed = cusips.get(cusip, []) if frame.form.iat[0].startswith('NPORT-P') else names.get(holding.issuer_key, [])
        if len(keyed) != 1:
            break
        position = frame.iloc[keyed[0]]
        anchors.append((day, position.price_reported))

    if not candidates:
        row['status'] = 'no_archive_series_for_observed_ticker'
        return
    row['has_signal_quote'] = any(pd.notna(quotes['adj_close'].at[signal_date, ticker]) for ticker in candidates)
    if not row['has_signal_quote']:
        row['status'] = 'missing_or_unverified_signal_close'
        return
    row['anchor_count'] = len(anchors)
    row['oldest_anchor'] = anchors[-1][0] if anchors else pd.NaT
    if len(anchors) < protocol['min_price_anchors'] or anchors[-1][0] > first_bar:
        row['status'] = 'insufficient_prior_issue_anchors_for_warmup'
        return

    days, fund_values = zip(*anchors)
    close = quotes['close'].loc[list(days), list(candidates)]
    scaling = close.to_numpy() / np.asarray(fund_values)[:, None]
    changes = np.abs(scaling / scaling[0] - 1)
    errors = {ticker: error for ticker, error in zip(candidates, changes.max(axis=0))
              if error <= protocol['matching_relative_tolerance']}
    if len(errors) != 1:
        row['status'] = 'missing_or_conflicting_fund_price_anchors'
        return
    provider, error = next(iter(errors.items()))
    row.update(provider_ticker=provider, max_relative_anchor_error=float(error))
    adj = quotes['adj_close'].loc[first_bar:signal_date, provider].to_numpy()
    missing = np.flatnonzero(~np.isfinite(adj))
    continuous = (len(adj) - 1 - missing[-1]) if missing.size else len(adj)
    row['warmup_sessions'] = int(continuous)
    if left < 0 or continuous < protocol['warmup_sessions_including_signal']:
        row['status'] = 'insufficient_consecutive_available_closes'
        return
    row.update(analytical_eligible=True, status='admitted_dated_disclosed_cohort')
    for lag in (21, 63, 126, 252):
        row[f'momentum_{lag}'] = float(adj[-1] / adj[-1-lag] - 1)
    for lag in (21, 63):
        row[f'volatility_{lag}_annualized'] = float(np.std(adj[-lag:] / adj[-lag-1:-1] - 1, ddof=1) * np.sqrt(252))
    row['drawdown_252'] = float(adj[-1] / np.max(adj[-252:]) - 1)


def build_signals(positions, proxies, dates, quotes, providers, protocol, signals):
    calendar, output = [], []
    for date in signals:
        rows, status = quote_assets(positions, proxies, dates, quotes, providers, protocol, date)
        output.extend(rows)
        calendar.append({'signal_date': date, 'status': status, 'expected_disclosed_positions': len(rows),
                         'mapped_primary_ticker': sum(row['ticker'] is not None and row['ticker_fresh'] for row in rows),
                         'matched_price_history': sum(row['provider_ticker'] is not None for row in rows),
                         'admitted': sum(row['analytical_eligible'] for row in rows),
                         'no_signal_quote_or_unverified_ticker': sum(not row['has_signal_quote'] for row in rows)})
    return pd.DataFrame(output), pd.DataFrame(calendar)


def outcome_diagnostics(panel, dates, quotes, signals):
    eligible = panel.loc[panel.analytical_eligible]
    evidence = {(row.signal_date, row.security_id): row.provider_ticker
                for row in eligible.itertuples(index=False)}
    next_month = dict(zip(signals[:-1], signals[1:]))
    rows = []
    for row in eligible.itertuples(index=False):
        end = next_month.get(row.signal_date)
        actual, available_at = np.nan, pd.NaT
        if end is None:
            status = 'right_censored_at_end_2025'
        else:
            path = quotes['adj_close'].loc[row.signal_date:end, row.provider_ticker].to_numpy()
            if not np.isfinite(path).all():
                status = 'unobserved_or_unverified_close_path'
            elif evidence.get((end, row.security_id)) != row.provider_ticker:
                status = 'identity_after_signal_unresolved_or_cohort_exit'
            else:
                status = 'price_path_proxy_observed'
                actual = float(path[-1] / path[0] - 1)
                available_at = dates.at[end, 'signal_at_utc']
        rows.append({'signal_date': row.signal_date, 'security_id': row.security_id,
                     'label_end_date': end, 'label_available_at_utc': available_at,
                     'outcome_status': status, 'provider_adjusted_return_proxy': actual})
    return pd.DataFrame(rows)


def add_v1_candidate_cik(panel):
    # Project v1 CIK mappings are auxiliary and never enter the selection function.
    links = pd.read_csv(V1 / 'issuer_links.csv', dtype={'issuer_cik': str}, parse_dates=['valid_from', 'valid_to_exclusive'])
    master = pd.read_csv(V1 / 'security_master.csv', dtype={'issuer_cik': str})
    names = master[['source_symbol', 'provider_symbol', 'SEC_name', 'provider_name']]
    links = links.merge(names, on='source_symbol', validate='many_to_one')
    indexed = {}
    for row in links.itertuples(index=False):
        if not row.identity_admitted:
            continue
        for item in {row.source_symbol, row.provider_symbol}:
            if isinstance(item, str):
                indexed.setdefault(symbol_key(item), []).append(row)
    rows = []
    for item in panel.loc[panel.analytical_eligible].itertuples(index=False):
        match = [link for link in indexed.get(symbol_key(item.ticker), ())
                 if link.valid_from <= item.signal_date < link.valid_to_exclusive and
                 normalize_name(item.issuer_name) in {
                     normalize_name(str(link.SEC_name)), normalize_name(str(link.provider_name))}]
        if len(match) == 1:
            link = match[0]
            rows.append({'signal_date': item.signal_date, 'security_id': item.security_id,
                         'source_symbol': link.source_symbol, 'v1_security_id': link.security_id, 'issuer_cik': link.issuer_cik,
                         'issuer_link_valid_from': link.valid_from, 'issuer_link_valid_to_exclusive': link.valid_to_exclusive,
                         'issuer_link_status': 'conditional_v1_exact_name_and_ticker_crosswalk'})
    return pd.DataFrame(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--until', help='only build candidate signals up to a selected date (diagnostic, no writes)')
    args = parser.parse_args()
    protocol = load_json('protocol.json')
    dates = load_calendar()
    positions, proxies, older_quality = load_reports()
    quotes, providers = load_quotes(dates, proxies, protocol)
    last = args.until or protocol['last_calendar_date']
    signals = dates.loc[dates.is_month_end, :].loc[protocol['first_calendar_date']:last].index
    panel, coverage = build_signals(positions, proxies, dates, quotes, providers, protocol, signals)
    if args.until:
        print(coverage.tail().to_string(index=False))
        return
    assert len(signals) == 312
    assert not panel.duplicated(KEY).any()
    outcomes = outcome_diagnostics(panel, dates, quotes, signals)
    bridge = add_v1_candidate_cik(panel)
    coverage = coverage.merge(outcomes.loc[outcomes.outcome_status.ne('price_path_proxy_observed')].groupby('signal_date').size()
                              .rename('unknown_outcomes'), on='signal_date', how='left', validate='one_to_one')
    coverage['unknown_outcomes'] = coverage.unknown_outcomes.fillna(0).astype(int)
    coverage['passes_minimum_cross_section'] = coverage.admitted.ge(protocol['minimum_release_cross_section'])
    features = panel.loc[panel.analytical_eligible, ['signal_date', 'security_id', *FEATURES]]
    LOCAL.mkdir(parents=True, exist_ok=True)
    tables = {'coverage_by_signal.csv': coverage, 'legacy_schedule_audit.csv': older_quality,
              'proxy_sources.csv': proxies.groupby(['accession', 'available_at_utc']).agg(
                  observed_cusips=('cusip', 'nunique'), ticker_observations=('ticker', 'size')).reset_index(),
              'disposition_counts.csv': panel.groupby('status').size().rename('rows').reset_index()}
    for name, table in tables.items():
        table.to_csv(OUT / name, index=False)
    for name, table in [('primary_schedule_holdings', positions), ('primary_ticker_observations', proxies),
                        ('eligibility', panel.drop(columns=FEATURES)), ('price_features', features),
                        ('outcome_diagnostics', outcomes), ('conditional_v1_cik_bridge', bridge)]:
        table.to_parquet(LOCAL / f'{name}.parquet', index=False, compression='zstd')
    inputs = [SESSIONS, ARCHIVE, NONTRADE, V1 / 'issuer_links.csv', V1 / 'security_master.csv',
              *(OUT / name for name in ('protocol.json', 'source_manifest.json', 'historical_source_manifest.json')),
              *sorted(Path(__file__).parent.glob('*.py'))]
    outputs = [*(OUT / name for name in tables), *sorted(LOCAL.glob('*.parquet'))]
    verified = coverage.loc[coverage.passes_minimum_cross_section]
    period = [str(verified.signal_date.min().date()), str(verified.signal_date.max().date())]
    summary = {'run_id': protocol['id'], 'status': 'executed', 'fit_label_cutoff': None, 'seed': None,
               'reason_for_run': 'Static causal eligibility audit and data release, with no model fits',
               'configuration': protocol, 'data_period': ['2000-01-31', '2025-12-31'],
               'input_hashes': {str(path.relative_to(ROOT).as_posix()): digest(path) for path in inputs},
               'outputs': {str(path.relative_to(ROOT).as_posix()): digest(path) for path in outputs},
               'metrics': {'calendar_signals': len(signals), 'cohort_rows': len(panel),
                           'admitted_rows': len(features), 'admitted_securities': features.security_id.nunique(),
                           'admitted_dates_nonempty': features.signal_date.nunique(), 'minimum_cross_section_period': period,
                           'dates_pass_minimum_cross_section': len(verified), 'known_proxy_outcomes': int(outcomes.provider_adjusted_return_proxy.notna().sum()),
                           'unknown_proxy_outcomes': int(outcomes.provider_adjusted_return_proxy.isna().sum()),
                           'conditional_v1_cik_links': len(bridge), 'proxy_rows': len(proxies)},
               'review': {'checks': 'see verification.json after verify.py', 'external_approval': None}}
    json_file(OUT / 'build_manifest.json', summary)
    print(json.dumps(summary['metrics'], indent=2))


if __name__ == '__main__':
    main()
