"""Replay early S02 admissions using known-at-signal SEC 13F observations."""

import json
import re
import sys
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path

import numpy as np
import pandas as pd
from pandas.testing import assert_frame_equal

from collect_13f import OUT, ROOT, fetch, json_file


sys.path.extend(str(ROOT / path) for path in ('tools/stage_close/s02', 'tools/stage_close/s02_early'))
import build as frozen
from audit import extract_early_schedule
from parse_filings import cusip_valid, normalize_name, metadata


LOCAL = OUT / 'local'
TOKEN = r'[0-9A-Z*@#]{9}'
SYMBOL = r'[A-Z][A-Z0-9.\-/]{0,9}'
NUMBER = r'[0-9,]+'
AMOUNTS = rf'\s+({NUMBER})\s+((?:{NUMBER})?\.[0-9]+|{NUMBER})\s+({NUMBER}(?:\.[0-9]+)?)\s*$'
EARLY_LINE = re.compile(rf'^\s*({TOKEN})\s+({SYMBOL})\s+(.+?)' + AMOUNTS)
TICKER_LINE = re.compile(rf'^\s*(.+?)\s+({SYMBOL})\s+({TOKEN})' + AMOUNTS)
CLASS_LINE = re.compile(rf'^\s*(.+?)\s+(Common|Equities)\s+({TOKEN})' + AMOUNTS, re.I)
KEYS = ['signal_date', 'security_id']


def read_json(path):
    return json.loads(path.read_bytes())


def digest(path):
    checksum = sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b''):
            checksum.update(block)
    return checksum.hexdigest()


def original(record):
    path = ROOT / record['file']
    if not path.exists():
        fetch(record['url'], path)
    raw = path.read_bytes()
    assert sha256(raw).hexdigest() == record['sha256'], path
    return raw.decode('ascii', errors='replace')


def parse_13f(record):
    raw = original(record)
    early = bool(re.search(r'CUSIP\s+Ticker\s+Issuer\s+Holdings', raw))
    explicit_class = bool(re.search(r'Description\s+Issuer\s+Ticker\s+CUSIP', raw))
    has_ticker = bool(re.search(r'Issuer\s+Ticker\s+CUSIP', raw)) or early
    pattern = EARLY_LINE if early else TICKER_LINE if has_ticker else CLASS_LINE
    rows = []
    failures = []
    section = None
    for line_no, line in enumerate(raw.splitlines(), start=1):
        section_token = line.strip().casefold()
        if section_token in {'common', 'equities'}:
            section = section_token
        if section_token.startswith(('totals for common', 'totals for equities')) or section_token == 'preferred':
            section = None
        match = pattern.fullmatch(line)
        if not match:
            continue
        a, b, c, shares_text, price_text, value_text = match.groups()
        if early:
            if section != 'equities':
                continue
            cusip, ticker, issuer = a, b, c
        elif explicit_class:
            if not a.startswith('Common '):
                continue
            issuer, ticker, cusip = a.removeprefix('Common ').strip(), b, c
        elif has_ticker:
            if section != 'common':
                continue
            issuer, ticker, cusip = a, b, c
        else:
            issuer, ticker, cusip = a, None, c
        if not cusip_valid(cusip):
            failures.append({'accession': record['accession'], 'line_no': line_no, 'reason': 'invalid_cusip'})
            continue
        shares = int(shares_text.replace(',', ''))
        price = float(price_text.replace(',', ''))
        value = float(value_text.replace(',', '')) * (1 if early else 1000)
        granularity = 10 ** (-len(price_text.split('.')[-1])) if '.' in price_text else 1
        precision = (0.01 if early else 500) + shares * granularity / 2
        if shares <= 0 or price <= 0 or abs(shares * price - value) > precision + 1e-6:
            failures.append({'accession': record['accession'], 'line_no': line_no, 'reason': 'invalid_quantity_price_value'})
            continue
        rows.append({**metadata(record), 'issuer_name': issuer.strip(), 'issuer_key': normalize_name(issuer),
                     'ticker': ticker, 'cusip': cusip, 'line_no': line_no, 'shares': shares,
                     'price_usd': price, 'value_usd': value, 'rounding_tolerance_usd': precision})
    assert len(rows) >= 100, record['accession']
    return rows, failures


def read_reports(sources, end):
    rows, failures = [], []
    for record in sources['filings']:
        added, rejected = parse_13f(record)
        rows.extend(added)
        failures.extend(rejected)
    reports = pd.DataFrame(rows)
    assert (reports.report_date < reports.available_at_utc.dt.tz_localize(None)).all()
    assert reports.duplicated(['accession', 'line_no']).sum() == 0

    historical = frozen.load_json('historical_source_manifest.json')
    fund_rows, fund_hashes = [], {}
    for record in historical['old_spy']:
        if record['filing_date'] > end:
            continue
        if record['report_date'] in ('1999-09-30', '2000-09-30'):
            holdings, _ = extract_early_schedule(record)
            holdings = [{**holding, **metadata(record)} for holding in holdings]
        else:
            holdings, quality = frozen.parse_old_spy(record)
            if not quality['exact_total_match'] or len(holdings) < 480:
                continue
        fund_hashes[record['file']] = record['sha256']
        fund_rows.extend(holdings)
    fund = pd.DataFrame(fund_rows)
    fund['issuer_key'] = fund.issuer_name.map(normalize_name)
    fund['price_usd'] = fund.value_usd / fund.shares
    return reports, fund, failures, fund_hashes


def combine_anchors(fund, observed, holding, calendar, first_bar, tolerance):
    fund_match = fund.loc[fund.issuer_key.eq(holding.issuer_key)]
    observed_match = observed.loc[observed.cusip.eq(holding.cusip)]
    if observed_match.groupby('accession').price_usd.nunique().gt(1).any():
        return None, 'ambiguous_primary_price_within_filing'
    inputs = pd.concat([fund_match, observed_match], ignore_index=True)
    inputs['close_date'] = calendar.index.asof_locs(inputs.report_date, np.ones(len(calendar), dtype=bool))
    if inputs.close_date.min() < 0:
        inputs = inputs.loc[inputs.close_date.ge(0)]
    inputs['close_date'] = calendar.index[inputs.close_date]
    dates = inputs.close_date.drop_duplicates().sort_values(ascending=False)
    used = []
    for date in dates:
        source = inputs.loc[inputs.close_date.eq(date)]
        price = source.price_usd.to_numpy()
        if price.max() / price.min() - 1 > tolerance:
            return None, 'primary_price_disagreement'
        used.append((date, float(price[0]), tuple(sorted(source.accession.unique())), float(price.max() / price.min() - 1)))
        if len(used) >= 2 and date <= first_bar:
            return used, None
    return None, 'insufficient_price_anchors_for_warmup'


def build_signal(signal_date, fund, reports, calendar, quotes, provider_keys, settings):
    signal_at = calendar.at[signal_date, 'signal_at_utc']
    recent = fund.loc[fund.available_at_utc.le(signal_at)]
    latest = recent.loc[recent.report_date.eq(recent.report_date.max())]
    if latest.empty or (signal_date - latest.report_date.iat[0]).days > settings['legacy_schedule_max_age_days']:
        return pd.DataFrame()
    assert latest.accession.nunique() == 1
    left = calendar.index.get_loc(signal_date) - settings['warmup_sessions_including_signal'] + 1
    first_bar = calendar.index[max(left, 0)]
    known = reports.loc[reports.available_at_utc.le(signal_at)]
    aliases = known.loc[known.ticker.notna()]
    aliases = aliases.assign(ticker_key=aliases.ticker.map(frozen.symbol_key))
    by_name = {key: group for key, group in aliases.groupby('issuer_key')}
    by_ticker = {key: group for key, group in aliases.groupby('ticker_key')}
    known_names = {key: group for key, group in known.groupby('issuer_key')}
    anchors_by_cusip = {key: group for key, group in known.groupby('cusip')}
    anchors_by_name = {key: group for key, group in recent.groupby('issuer_key')}
    tolerance = settings['matching_relative_tolerance']
    rows = []
    for holding in latest.itertuples(index=False):
        row = {'signal_date': signal_date, 'signal_at_utc': signal_at, 'issuer_name': holding.issuer_name,
               'issuer_key': holding.issuer_key, 'membership_accession': holding.accession,
               'membership_available_at_utc': holding.available_at_utc, 'currency': 'USD',
               'analytical_eligible': False, 'status': 'no_published_exact_13f_ticker'}
        rows.append(row)
        source = by_name.get(holding.issuer_key)
        if source is None:
            continue
        latest_aliases = source.loc[source.report_date.eq(source.report_date.max())]
        unique = latest_aliases.drop_duplicates(['cusip', 'ticker_key'])
        if len(unique) != 1 or len(latest.loc[latest.issuer_key.eq(holding.issuer_key)]) != 1:
            row['status'] = 'ambiguous_name_or_issue'
            continue
        alias = unique.iloc[0]
        row.update(security_id=f'CUSIP.{alias.cusip}', ticker=alias.ticker, ticker_key=alias.ticker_key,
                   ticker_accession=alias.accession, ticker_line=int(alias.line_no),
                   ticker_observed_date=alias.report_date, ticker_available_at_utc=alias.available_at_utc)
        if (signal_date - alias.available_at_utc.tz_localize(None).normalize()).days > settings['fresh_proxy_max_age_days_from_publication']:
            row['status'] = 'ticker_observation_expired'
            continue
        name_rows = known_names[alias.issuer_key]
        active_ticker_rows = by_ticker[alias.ticker_key]
        if (name_rows.loc[name_rows.report_date.ge(alias.report_date), 'cusip'].ne(alias.cusip).any() or
                active_ticker_rows.loc[active_ticker_rows.report_date.ge(alias.report_date), 'cusip'].ne(alias.cusip).any()):
            row['status'] = 'known_conflicting_13f_identity'
            continue
        candidates = provider_keys.get(alias.ticker_key, ())
        candidates = [ticker for ticker in candidates if pd.notna(quotes['close'].at[signal_date, ticker])]
        if not candidates:
            row['status'] = 'no_usable_signal_close'
            continue
        anchors, reason = combine_anchors(anchors_by_name[holding.issuer_key], anchors_by_cusip[alias.cusip],
                                          alias, calendar, first_bar, tolerance)
        if reason:
            row['status'] = reason
            continue
        days, values, accessions, primary_errors = zip(*anchors)
        anchor_prices = quotes['close'].loc[list(days), candidates].to_numpy()
        scaling = anchor_prices / np.asarray(values)[:, None]
        errors = np.max(np.abs(scaling / scaling[0] - 1), axis=0)
        eligible = np.flatnonzero(errors <= tolerance)
        if len(eligible) != 1:
            row['status'] = 'no_unique_consistent_archive_price_series'
            continue
        number = eligible[0]
        provider = candidates[number]
        row.update(provider_ticker=provider, max_relative_anchor_error=float(errors[number]),
                   max_relative_primary_error=max(primary_errors), oldest_anchor=days[-1], anchor_count=len(days),
                   anchor_dates='|'.join(str(day.date()) for day in days),
                   anchor_accessions='|'.join('+'.join(items) for items in accessions),
                   anchor_nominal_prices='|'.join(str(item) for item in values))
        adj = quotes['adj_close'].loc[first_bar:signal_date, provider].to_numpy()
        if left < 0 or not np.isfinite(adj).all():
            row['status'] = 'insufficient_consecutive_closes'
            continue
        row.update(analytical_eligible=True, status='admitted', first_warmup_bar=first_bar,
                   warmup_sessions=len(adj))
        for lag in (21, 63, 126, 252):
            row[f'momentum_{lag}'] = float(adj[-1] / adj[-lag - 1] - 1)
        for lag in (21, 63):
            row[f'volatility_{lag}_annualized'] = float(np.std(adj[-lag:] / adj[-lag - 1:-1], ddof=1) * np.sqrt(252))
        row['drawdown_252'] = float(adj[-1] / np.max(adj[-252:]) - 1)
    panel = pd.DataFrame(rows)
    accepted = panel.loc[panel.analytical_eligible]
    if not accepted.empty:
        ambiguous = accepted.duplicated('security_id', keep=False) | accepted.duplicated('provider_ticker', keep=False)
        idx = accepted.index[ambiguous]
        panel.loc[idx, 'analytical_eligible'] = False
        panel.loc[idx, 'status'] = 'conflict_between_same_date_admissions'
        panel.loc[idx, frozen.FEATURES] = np.nan
    return panel


def label_paths(admitted, reports, calendar, quotes):
    month_ends = calendar.index[calendar.is_month_end]
    price_rows = pd.read_parquet(frozen.ARCHIVE, columns=['date', 'ticker', 'source'], filters=[
        ('date', '>=', admitted.signal_date.min()), ('date', '<=', month_ends[-1]),
        ('ticker', 'in', admitted.provider_ticker.unique().tolist())])
    source = price_rows.pivot(index='date', columns='ticker', values='source').reindex(calendar.index)
    labels = []
    for row in admitted.itertuples(index=False):
        endpoint_idx = month_ends.get_loc(row.signal_date) + 1
        label = {'signal_date': row.signal_date, 'security_id': row.security_id, 'provider_ticker': row.provider_ticker,
                 'label_end_date': pd.NaT, 'label_assumed_at_utc': pd.NaT,
                 'provider_adjusted_return_proxy': np.nan, 'status': 'right_censored_in_audit'}
        labels.append(label)
        if endpoint_idx >= len(month_ends):
            continue
        endpoint = month_ends[endpoint_idx]
        assumed_at = calendar.at[endpoint, 'daily_bar_available_at_utc']
        label['label_end_date'] = endpoint
        known = reports.loc[reports.report_date.ge(row.ticker_observed_date) & reports.report_date.le(endpoint) &
                            reports.available_at_utc.le(assumed_at)]
        known_tickers = known.loc[known.ticker.notna()]
        names = known.loc[known.issuer_key.eq(row.issuer_key)]
        symbols = known_tickers.loc[known_tickers.ticker.map(frozen.symbol_key).eq(row.ticker_key)]
        cusip = row.security_id.removeprefix('CUSIP.')
        if names.cusip.ne(cusip).any() or symbols.cusip.ne(cusip).any():
            label['status'] = 'known_conflicting_13f_identity_at_horizon'
            continue
        path = quotes['adj_close'].loc[row.signal_date:endpoint, row.provider_ticker]
        source_path = source.loc[row.signal_date:endpoint, row.provider_ticker]
        if path.isna().any():
            label['status'] = 'missing_or_invalid_path_close'
        elif source_path.nunique(dropna=False) != 1:
            label['status'] = 'source_changes_in_path'
        else:
            label.update(status='observed_archive_proxy', label_assumed_at_utc=assumed_at,
                         provider_adjusted_return_proxy=float(path.iloc[-1] / path.iloc[0] - 1))
    return pd.DataFrame(labels)


def main():
    started = datetime.now(timezone.utc).isoformat()
    LOCAL.mkdir(exist_ok=True, parents=True)
    config = read_json(OUT / 'protocol.json')
    sources = read_json(OUT / 'source_manifest.json')
    original(sources['submissions'])
    settings = frozen.load_json('protocol.json')
    reports, fund, rejects, fund_hashes = read_reports(sources, config['signal_end'])
    files = [frozen.ARCHIVE, frozen.NONTRADE, frozen.SESSIONS, frozen.OUT / 'protocol.json', OUT / 'protocol.json',
             frozen.OUT / 'historical_source_manifest.json', OUT / 'source_manifest.json',
             ROOT / 'research/stages/s02/final/coverage_2000_2025.csv', ROOT / 'tools/stage_close/s02/build.py',
             ROOT / 'tools/stage_close/s02/parse_filings.py', ROOT / 'tools/stage_close/s02_early/audit.py',
             Path(__file__).resolve(), Path(__file__).with_name('collect_13f.py').resolve()]
    hashes = {path.relative_to(ROOT).as_posix(): digest(path) for path in files} | fund_hashes
    frozen_manifest = frozen.load_json('build_manifest.json')
    for key, value in hashes.items():
        if key in frozen_manifest['input_hashes']:
            assert value == frozen_manifest['input_hashes'][key], key
    calendar = frozen.load_calendar().loc[:config['signal_end']]
    quotes, provider_keys = frozen.load_quotes(calendar, reports.loc[reports.ticker.notna()], settings)
    signal_dates = calendar.loc[config['signal_start']:].loc[lambda frame: frame.is_month_end].index
    assert len(signal_dates) == 60
    panels = []
    prefix_dates = []
    for signal_date in signal_dates:
        panel = build_signal(signal_date, fund, reports, calendar, quotes, provider_keys, settings)
        if not panel.empty:
            panels.append(panel)
        if signal_date.month in {1, 6, 9, 11, 12}:
            at = calendar.at[signal_date, 'signal_at_utc']
            first_seen = quotes['close'].loc[:signal_date].notna().any()
            live = set(first_seen.index[first_seen])
            past_providers = {key: tuple(ticker for ticker in items if ticker in live) for key, items in provider_keys.items()}
            replay = build_signal(signal_date, fund.loc[fund.available_at_utc.le(at)],
                                  reports.loc[reports.available_at_utc.le(at)], calendar.loc[:signal_date],
                                  {key: frame.loc[:signal_date, first_seen] for key, frame in quotes.items()},
                                  past_providers, settings)
            assert_frame_equal(panel, replay)
            future_fund = fund.loc[fund.available_at_utc.gt(at)].assign(issuer_key='CORRUPTED', price_usd=10000.)
            future_13f = reports.loc[reports.available_at_utc.gt(at)].assign(ticker='CORRUPTED', price_usd=10000.)
            corrupted_quotes = {key: frame.mask(frame.index.to_series().gt(signal_date), -1, axis=0)
                                for key, frame in quotes.items()}
            rewrite = build_signal(signal_date, pd.concat([fund.loc[fund.available_at_utc.le(at)], future_fund]),
                                   pd.concat([reports.loc[reports.available_at_utc.le(at)], future_13f]),
                                   calendar, corrupted_quotes, provider_keys, settings)
            assert_frame_equal(panel, rewrite)
            prefix_dates.append(str(signal_date.date()))

    panel = pd.concat(panels, ignore_index=True)
    admitted = panel.loc[panel.analytical_eligible].copy()
    assert not admitted.empty and not admitted.duplicated(KEYS).any()
    assert (admitted.ticker_available_at_utc < admitted.signal_at_utc).all()
    assert (admitted.membership_available_at_utc < admitted.signal_at_utc).all()
    assert admitted.oldest_anchor.le(admitted.first_warmup_bar).all()
    assert admitted.warmup_sessions.eq(253).all()
    labels = label_paths(admitted, reports, calendar, quotes)
    assert not labels.duplicated(KEYS).any()
    coverage = pd.DataFrame(index=signal_dates.rename('signal_date'))
    baseline = pd.read_csv(ROOT / 'research/stages/s02/final/coverage_2000_2025.csv', usecols=['signal_date', 'admitted'],
                           parse_dates=['signal_date']).set_index('signal_date')
    coverage['baseline_admitted'] = baseline.admitted
    coverage['disclosed'] = panel.groupby('signal_date').size().reindex(coverage.index, fill_value=0)
    coverage['eligible_in_13f_audit'] = admitted.groupby('signal_date').size().reindex(coverage.index, fill_value=0)
    coverage['added_on_zero_baseline_dates'] = coverage.eligible_in_13f_audit.where(coverage.baseline_admitted.eq(0), 0)
    coverage['observed_proxies'] = labels.provider_adjusted_return_proxy.notna().groupby(labels.signal_date).sum().reindex(coverage.index, fill_value=0)
    coverage['unknown_completed_proxies'] = labels.status.ne('right_censored_in_audit').groupby(labels.signal_date).sum().reindex(coverage.index, fill_value=0) - coverage.observed_proxies
    coverage['passes_200_standalone'] = coverage.eligible_in_13f_audit.ge(config['minimum_release_cross_section'])
    output_files = {
        'coverage_by_signal.csv': coverage.reset_index(),
        'signal_dispositions.csv': panel.groupby(['signal_date', 'status'], as_index=False).size(),
        '13f_disclosures.csv': reports.groupby(['accession', 'report_date', 'available_at_utc'], as_index=False).agg(
            accepted_rows=('line_no', 'size'), unique_cusip=('cusip', 'nunique'), explicit_ticker_rows=('ticker', 'count')),
        '13f_rejected_rows.csv': pd.DataFrame(rejects),
    }
    for name, frame in output_files.items():
        frame.to_csv(OUT / name, index=False)
    for name, frame in {'13f_stock_rows': reports, 'early_admissions': panel, 'early_outcomes': labels}.items():
        path = LOCAL / f'{name}.parquet'
        frame.to_parquet(path, index=False)
        output_files[path.relative_to(OUT).as_posix()] = frame
    newly_nonempty = coverage.loc[coverage.added_on_zero_baseline_dates.gt(0)]
    metrics = {
        'early_signals_checked': len(coverage), '13f_filings_read': len(sources['filings']),
        '13f_rows_used': len(reports), '13f_rows_with_explicit_ticker': int(reports.ticker.notna().sum()),
        '13f_rejected_rows': len(rejects), 'early_signals_with_disclosed_cohort': int(coverage.disclosed.gt(0).sum()),
        'early_signals_with_any_admission': int(coverage.eligible_in_13f_audit.gt(0).sum()),
        'early_signals_passing_200_standalone': int(coverage.passes_200_standalone.sum()),
        'max_admitted_per_early_signal': int(coverage.eligible_in_13f_audit.max()),
        'total_early_audit_admissions': len(admitted), 'distinct_early_issues': int(admitted.security_id.nunique()),
        'new_admissions_on_previously_empty_dates': int(newly_nonempty.added_on_zero_baseline_dates.sum()),
        'newly_nonempty_dates': len(newly_nonempty),
        'newly_nonempty_dates_passing_200': int(newly_nonempty.passes_200_standalone.sum()),
        'newly_nonempty_dates_observed_proxies': int(newly_nonempty.observed_proxies.sum()),
        'newly_nonempty_dates_unknown_completed_proxies': int(newly_nonempty.unknown_completed_proxies.sum()),
        'outcome_statuses': labels.status.value_counts().to_dict(), 'prefix_and_future_mutation_dates': prefix_dates,
    }
    run = read_json(ROOT / 'research/contracts/experiment_template.json')
    run.update(run_id='s02-13f-early-disclosure-audit-run01', status='completed_analytical_audit',
               question_id='S02', reason_for_run='Recover historical point-in-time ticker/CUSIP and test early price coverage.',
               stage='development', protocol_id=config['id'], code_version_or_hash=digest(Path(__file__).resolve()),
               input_hashes=hashes, data_period={'start': config['signal_start'], 'end': config['signal_end']},
               configuration=config, started_at=started, ended_at=datetime.now(timezone.utc).isoformat(),
               outputs={name: digest(OUT / name) for name in output_files}, metrics=metrics,
               review={'reviewer': None, 'checks': ['source hashes', 'dated identity and price anchors',
                       'prefix replay and future mutation', 'unique keys', 'unknown outcomes unfilled'], 'evidence': [],
                       'unresolved': ['original published market quote vintages', 'historical listing intervals', 'terminal cash']})
    json_file(OUT / 'run.json', run)
    print(json.dumps(metrics, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
