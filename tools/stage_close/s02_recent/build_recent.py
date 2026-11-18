"""Measure recent S02 membership and anchored price coverage without computing returns."""

from collections import Counter
from pathlib import Path
import json
import re
import sys

from lxml import etree
import numpy as np
import pandas as pd

from collect_recent import OUT, ROOT, SOURCE_MANIFEST, index_metadata, json_file, sha256

BASE_TOOLS = Path(__file__).resolve().parent.parent / 's02'
sys.path.insert(0, str(BASE_TOOLS))
import build as base
from parse_filings import cusip_valid, parse_nport


LOCAL = OUT / 'local'
ET = 'America/New_York'


def confirmed_file(reference):
    path = ROOT / reference['file']
    if sha256(path) != reference['sha256'] or path.stat().st_size != reference['bytes']:
        raise ValueError(f'Unexpected source version: {path}')
    return path


def read_shelton(source, protocol):
    confirmed_file(source['index'])
    expected_index = index_metadata(source['index'], source['accession'], protocol['shelton_series'])
    assert expected_index.pop('document_url') == source['xml']['url']
    assert all(source[key] == value for key, value in expected_index.items())
    root = etree.parse(str(confirmed_file(source['xml'])))
    assert root.findtext('.//{*}regCik') == protocol['shelton_cik']
    assert root.findtext('.//{*}genInfo/{*}seriesId') == protocol['shelton_series']
    assert root.findtext('.//{*}repPdDate') == source['report_date']
    assert root.findtext('.//{*}submissionType') == 'NPORT-P'
    assert root.findtext('.//{*}isConfidential') == 'false'
    filing_date = pd.Timestamp(source['filing_date'])
    accepted = pd.Timestamp(source['accepted_at_et']).tz_localize(ET).tz_convert('UTC')
    next_midnight = (filing_date + pd.DateOffset(days=1)).tz_localize(ET).tz_convert('UTC')
    report_date = pd.Timestamp(source['report_date'])
    assert report_date <= filing_date
    availability = max(accepted, next_midnight)
    rows = []
    for position in root.findall('.//{*}invstOrSec'):
        def field(name):
            return (position.findtext(f'./{{*}}{name}') or '').strip()

        if (field('assetCat'), field('curCd'), field('units'), field('payoffProfile')) != ('EC', 'USD', 'NS', 'Long'):
            continue
        if float(field('balance')) <= 0 or float(field('valUSD')) <= 0:
            continue
        cusip = field('cusip').upper()
        if not cusip_valid(cusip):
            continue
        ticker_nodes = position.findall('./{*}identifiers/{*}ticker')
        if len(ticker_nodes) != 1:
            continue
        raw_ticker = ticker_nodes[0].get('value').strip()
        ticker = base.symbol_key(raw_ticker)
        if not re.fullmatch(r'[A-Z][A-Z0-9]{0,5}(?:-[A-Z0-9]{1,2})?', ticker):
            continue
        isin_node = position.find('./{*}identifiers/{*}isin')
        rows.append({'accession': source['accession'], 'report_date': report_date,
                     'filing_date': filing_date, 'accepted_at_utc': accepted, 'available_at_utc': availability,
                     'cusip': cusip, 'isin': isin_node.get('value') if isin_node is not None else None,
                     'issuer_name': field('name'), 'issue_title': field('title'),
                     'reported_ticker': raw_ticker, 'ticker': ticker})
    return rows


def snapshots(positions, clock, signal):
    known = base.snapshot_meta(positions)
    known = known.loc[(known.report_date <= signal) & (known.available_at_utc <= clock)]
    return known.drop_duplicates('report_date', keep='last')


def latest_aliases(aliases, clock, signal, max_age):
    known = aliases.loc[(aliases.report_date <= signal) & (aliases.available_at_utc <= clock)]
    if known.empty or (signal - known.report_date.max()).days > max_age:
        return {}, None
    chosen = known.loc[known.report_date.eq(known.report_date.max())]
    chosen = chosen.loc[chosen.available_at_utc.eq(chosen.available_at_utc.max())]
    assert chosen.accession.nunique() == 1
    return {key: frame for key, frame in chosen.groupby('cusip')}, chosen


def historical_anchors(positions, history, dates, first_bar):
    prior = []
    for accession in reversed(history.accession.tolist()):
        frame = positions.loc[positions.accession.eq(accession)]
        session = dates.index.asof(frame.report_date.iat[0])
        if pd.isna(session):
            break
        prior.append((session, frame.set_index('cusip').price_reported.to_dict()))
        if session < first_bar:
            break
    return prior


def check_prices(row, candidates, prior, quotes, first_bar, required_sessions, base_protocol):
    if not candidates:
        return 'no_archive_series_for_observed_ticker'
    signal = row['signal_date']
    candidates = list(candidates)
    row['has_signal_quote'] = quotes['adj_close'].loc[signal, candidates].notna().any()
    if not row['has_signal_quote']:
        return 'missing_or_unverified_signal_close'
    anchors = []
    for day, disclosed_prices in prior:
        price = disclosed_prices.get(row['cusip'])
        if price is None:
            break
        anchors.append((day, price))
    row['anchor_count'] = len(anchors)
    row['oldest_anchor'] = anchors[-1][0] if anchors else pd.NaT
    if len(anchors) < base_protocol['min_price_anchors'] or anchors[-1][0] > first_bar:
        return 'insufficient_prior_issue_anchors_for_warmup'

    days, fund_values = zip(*anchors)
    raw_close = quotes['close'].loc[list(days), candidates]
    scale = raw_close.to_numpy() / np.asarray(fund_values)[:, None]
    errors = np.abs(scale / scale[0] - 1).max(axis=0)
    accepted = np.flatnonzero(errors <= base_protocol['matching_relative_tolerance'])
    if len(accepted) != 1:
        return 'missing_or_conflicting_fund_price_anchors'
    ticker = candidates[accepted[0]]
    row['provider_ticker'] = ticker
    row['max_relative_anchor_error'] = float(errors[accepted[0]])
    missing = np.flatnonzero(quotes['adj_close'].loc[first_bar:signal, ticker].isna())
    row['warmup_sessions'] = required_sessions - 1 - int(missing[-1]) if missing.size else required_sessions
    if row['warmup_sessions'] < required_sessions:
        return 'insufficient_consecutive_available_closes'
    row['analytical_eligible'] = True
    return 'admitted_dated_disclosed_cohort'


def evaluate_signal(positions, aliases, dates, signal, quotes, providers, protocol, base_protocol):
    clock = dates.at[signal, 'signal_at_utc']
    history = snapshots(positions, clock, signal)
    assert not history.empty and (signal - history.report_date.iat[-1]).days <= base_protocol['nport_schedule_max_age_days']
    current = positions.loc[positions.accession.eq(history.accession.iat[-1])]
    known, source_rows = latest_aliases(aliases, clock, signal, protocol['report_age_cap_days'])
    duplicate_tickers = set() if source_rows is None else set(source_rows.loc[
        source_rows.groupby('ticker').cusip.transform('nunique').gt(1), 'ticker'])

    required_sessions = base_protocol['warmup_sessions_including_signal']
    signal_index = dates.index.get_loc(signal)
    assert signal_index >= required_sessions - 1
    first_bar = dates.index[signal_index - required_sessions + 1]
    assert dates.loc[first_bar:signal, 'daily_bar_available_at_utc'].le(clock).all()
    prior = historical_anchors(positions, history, dates, first_bar)
    observed_providers = set(quotes['close'].loc[:signal].columns[quotes['close'].loc[:signal].notna().any()])
    results = []
    for holding in current.itertuples(index=False):
        row = {'signal_date': signal, 'signal_at_utc': clock, 'holding_key': holding.cusip or holding.isin,
               'membership_accession': holding.accession, 'membership_report_date': holding.report_date,
               'membership_available_at_utc': holding.available_at_utc, 'cusip': holding.cusip,
               'isin': holding.isin, 'ticker': None, 'provider_ticker': None, 'ticker_evidence_accession': None,
               'ticker_report_date': pd.NaT, 'ticker_available_at_utc': pd.NaT, 'analytical_eligible': False,
               'has_signal_quote': False, 'anchor_count': 0, 'oldest_anchor': pd.NaT,
               'warmup_sessions': 0, 'max_relative_anchor_error': np.nan}
        evidence = known.get(holding.cusip)
        if evidence is None:
            outcome = 'no_exact_primary_ticker_observation'
        elif len(evidence) != 1 or evidence.ticker.iat[0] in duplicate_tickers:
            outcome = 'ambiguous_primary_ticker_observation'
        elif holding.isin and evidence['isin'].iat[0] and holding.isin != evidence['isin'].iat[0]:
            outcome = 'inconsistent_primary_isin'
        else:
            alias = evidence.iloc[0]
            row.update(ticker=alias.ticker, ticker_evidence_accession=alias.accession,
                       ticker_report_date=alias.report_date, ticker_available_at_utc=alias.available_at_utc)
            candidates = [ticker for ticker in providers.get(alias.ticker, ()) if ticker in observed_providers]
            outcome = check_prices(row, candidates, prior, quotes, first_bar, required_sessions, base_protocol)
        row['status'] = outcome
        results.append(row)
    panel = pd.DataFrame(results)
    matched = panel.loc[panel.analytical_eligible]
    conflicts = matched.duplicated('cusip', keep=False) | matched.duplicated('provider_ticker', keep=False)
    panel.loc[matched.index[conflicts], ['analytical_eligible', 'status']] = [False, 'conflicting_same_date_security_or_price_key']
    return panel


def confirm_prefix(positions, aliases, dates, signal, quotes, providers, protocol, base_protocol, expected):
    parameters = (dates, signal, quotes, providers, protocol, base_protocol)
    clock = dates.at[signal, 'signal_at_utc']
    known = aliases.loc[aliases.available_at_utc.le(clock) & aliases.report_date.le(signal)]
    positions_known = positions.loc[positions.available_at_utc.le(clock) & positions.report_date.le(signal)]
    prefix_quotes = {name: panel.loc[:signal] for name, panel in quotes.items()}
    prefix_dates = dates.loc[:signal]
    prefix = evaluate_signal(positions_known, known, prefix_dates, signal, prefix_quotes, providers,
                             protocol, base_protocol)
    pd.testing.assert_frame_equal(expected, prefix)
    if len(aliases) > len(known) or len(positions) > len(positions_known):
        changed_aliases = aliases.copy()
        changed_aliases.loc[~changed_aliases.index.isin(known.index), ['cusip', 'ticker']] = ['037833100', 'FUTURE']
        changed_positions = positions.copy()
        changed_positions.loc[~changed_positions.index.isin(positions_known.index), 'price_reported'] = 1.0
        changed = evaluate_signal(changed_positions, changed_aliases, *parameters)
        pd.testing.assert_frame_equal(expected, changed)
    return {'signal_date': signal.date().isoformat(), 'rows': len(prefix),
            'future_shelton_rows_removed': len(aliases) - len(known),
            'future_spy_rows_removed': len(positions) - len(positions_known),
            'future_price_sessions_removed': len(dates) - len(prefix_dates)}


def main():
    protocol = json.loads((OUT / 'protocol.json').read_bytes())
    source_manifest = json.loads(SOURCE_MANIFEST.read_bytes())
    base_protocol = base.load_json('protocol.json')
    base_manifest = base.load_json('build_manifest.json')
    base_inputs = [base.SESSIONS, base.ARCHIVE, base.NONTRADE, base.OUT / 'protocol.json',
                   base.OUT / 'source_manifest.json', BASE_TOOLS / 'build.py', BASE_TOOLS / 'parse_filings.py']
    input_hashes = {path.relative_to(ROOT).as_posix(): sha256(path) for path in base_inputs}
    assert all(base_manifest['input_hashes'][path] == checksum for path, checksum in input_hashes.items())
    input_hashes.update({path.relative_to(ROOT).as_posix(): sha256(path) for path in
                         (OUT / 'protocol.json', SOURCE_MANIFEST, Path(__file__), Path(__file__).with_name('collect_recent.py'))})
    assert [source['accession'] for source in source_manifest['reports']] == protocol['filing_accessions']
    aliases = pd.DataFrame([row for source in source_manifest['reports'] for row in read_shelton(source, protocol)])
    assert aliases.groupby('accession').cusip.nunique().ge(480).all()
    assert not aliases.duplicated(['accession', 'cusip']).any()

    positions = pd.DataFrame([row for source in base.load_json('source_manifest.json')['nport']
                              if source['report_date'] >= '2022-12-31' for row in parse_nport(source)])
    positions['price_reported'] = positions.value_usd / positions.shares
    dates = base.load_calendar().loc[protocol['quote_read_start']:protocol['last_signal']]
    quotes, providers = base.load_quotes(dates, aliases, base_protocol)
    signals = dates.loc[protocol['first_signal']:].query('is_month_end').index
    assert signals.to_period('M').equals(pd.period_range(protocol['first_signal'], protocol['last_signal'], freq='M', name='date'))

    panels, checks, summaries, rejections = [], [], [], []
    baseline_path = base.OUT / 'coverage_by_signal.csv'
    baseline_checksum = sha256(baseline_path)
    assert baseline_checksum == base_manifest['outputs'][baseline_path.relative_to(ROOT).as_posix()]
    baseline = pd.read_csv(baseline_path, index_col='signal_date')
    for signal in signals:
        panel = evaluate_signal(positions, aliases, dates, signal, quotes, providers, protocol, base_protocol)
        checks.append(confirm_prefix(positions, aliases, dates, signal, quotes, providers, protocol, base_protocol, panel))
        panels.append(panel)
        status_counts = Counter(panel.status)
        day = signal.date().isoformat()
        admitted = panel.loc[panel.analytical_eligible]
        assert len(panel) == baseline.at[day, 'expected_disclosed_positions']
        assert panel.holding_key.is_unique
        assert panel.membership_available_at_utc.le(panel.signal_at_utc).all()
        assert panel.ticker_available_at_utc.dropna().le(panel.signal_at_utc.iloc[0]).all()
        assert admitted.cusip.is_unique and admitted.provider_ticker.is_unique
        assert admitted.warmup_sessions.eq(base_protocol['warmup_sessions_including_signal']).all()
        assert admitted.max_relative_anchor_error.le(base_protocol['matching_relative_tolerance']).all()
        summaries.append({'signal_date': day, 'spy_positions': len(panel), 'linked_tickers': int(panel.ticker.notna().sum()),
                          'evidence_accession': panel.ticker_evidence_accession.dropna().iloc[0],
                          'admitted': len(admitted), 'baseline_admitted': int(baseline.at[day, 'admitted']),
                          'at_least_200': len(admitted) >= base_protocol['minimum_release_cross_section']})
        rejections.extend({'signal_date': day, 'status': status, 'rows': count} for status, count in sorted(status_counts.items()))

    coverage = pd.DataFrame(summaries)
    panel = pd.concat(panels, ignore_index=True)
    LOCAL.mkdir(exist_ok=True)
    aliases.to_parquet(LOCAL / 'ticker_observations.parquet', index=False)
    panel.to_parquet(LOCAL / 'eligibility.parquet', index=False)
    coverage.to_csv(OUT / 'coverage_by_signal.csv', index=False, lineterminator='\n')
    pd.DataFrame(rejections).to_csv(OUT / 'disposition_by_signal.csv', index=False, lineterminator='\n')
    verification = {'status': 'passed', 'signals_checked': len(coverage), 'positions_checked': len(panel),
                    'primary_observations': len(aliases), 'unique_cusips_observed': int(aliases.cusip.nunique()),
                    'accepted_unique_cusips': int(panel.loc[panel.analytical_eligible, 'cusip'].nunique()),
                    'signals_above_coverage_threshold': int(coverage.at_least_200.sum()),
                    'price_eligible_rows': int(coverage.admitted.sum()),
                    'price_eligible_min_max_each_month': [int(coverage.admitted.min()), int(coverage.admitted.max())],
                    'ticker_links': int(coverage.linked_tickers.sum()), 'prefix_checks': checks,
                    'returns_or_forward_outcomes_calculated': 0, 'model_fits': 0}
    json_file(OUT / 'verification.json', verification)
    outputs = [OUT / 'coverage_by_signal.csv', OUT / 'disposition_by_signal.csv', OUT / 'verification.json',
               LOCAL / 'eligibility.parquet', LOCAL / 'ticker_observations.parquet']
    input_hashes[baseline_path.relative_to(ROOT).as_posix()] = baseline_checksum
    json_file(OUT / 'build_manifest.json', {'run_id': protocol['id'], 'input_hashes': input_hashes,
                                           'outputs': {path.relative_to(ROOT).as_posix(): sha256(path) for path in outputs}})
    print(json.dumps({key: value for key, value in verification.items() if key != 'prefix_checks'}))


if __name__ == '__main__':
    main()
