"""Recover two SPY schedules and replay early analytical signals lost to one anchor."""

import json
import re
import sys
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd
from pandas.testing import assert_frame_equal

FROZEN_TOOLS = Path(__file__).resolve().parents[1] / 's02'
sys.path.insert(0, str(FROZEN_TOOLS))

import build as frozen
from collect import ROOT, digest, json_file
from parse_filings import available_at, normalize_name, parse_old_spy, verified_bytes

OUT = ROOT / 'research/stage_close/s02_early'
LOCAL = OUT / 'local'
HOLDING_LINE = re.compile(r'^\s*(\S.*?)\s+(\d[\d,]*)\s+\$?\s*(\d[\d,]*)\s*$')
HEADING = re.compile(r'^COMMON STOCKS[ \t]+SHARES[ \t]+VALUE\s*$')
TOTAL = re.compile(r'^Total Investments\s*-\s*\(Cost\s+\$[\d,]+\)\s+\$([\d,]+)\s*$', re.I)
ANCHOR_FAILURE = 'insufficient_prior_issue_anchors_for_warmup'
NO_SIGNAL_PRICE = {'missing_or_unverified_signal_close': 'no_usable_signal_close',
                   'no_archive_series_for_observed_ticker': 'no_usable_signal_close'}


def extract_early_schedule(record):
    raw = verified_bytes(record).decode('utf-8', errors='replace')
    report = pd.Timestamp(record['report_date'])
    assert f'SEPTEMBER 30, {report.year}' in raw.upper()
    assert re.search(r'SPDR TRUST,? SERIES [1I]\b', raw, re.I)
    rows = []
    total = None
    active = False
    previous = ''
    for line_number, line in enumerate(raw.splitlines(), start=1):
        if HEADING.fullmatch(line):
            active = True
        if not active:
            continue
        total_match = TOTAL.fullmatch(line)
        if total_match:
            total = int(total_match[1].replace(',', ''))
            break
        match = HOLDING_LINE.fullmatch(line)
        if match and not line.upper().startswith('SEPTEMBER 30,'):
            name, shares, value = match.groups()
            name = re.sub(r'\s*\.{2,}$', '', name)
            wrapped = line.startswith(' ')
            if wrapped:
                assert previous and not previous[0].isspace() and not HOLDING_LINE.fullmatch(previous)
                name = f'{previous.strip()} {name}'
            rows.append({'accession': record['accession'], 'report_date': record['report_date'],
                         'available_at_utc': str(available_at(record)), 'text_line': line_number,
                         'issuer_name': name, 'wrapped_name': wrapped, 'currency': 'USD',
                         'shares': int(shares.replace(',', '')), 'value_usd': int(value.replace(',', ''))})
        previous = line

    assert total is not None and sum(row['value_usd'] for row in rows) == total
    assert len({normalize_name(row['issuer_name']) for row in rows}) == len(rows)
    assert all(row['shares'] > 0 and row['value_usd'] > 0 for row in rows)
    original, quality = parse_old_spy(record)
    original_values = Counter((row['shares'], row['value_usd']) for row in original)
    new_values = Counter((row['shares'], row['value_usd']) for row in rows)
    assert original_values <= new_values
    assert quality['printed_total_usd'] == total
    return rows, {key: record[key] for key in ('accession', 'report_date', 'filing_date', 'file', 'url', 'sha256')} | {
        'available_at_utc': rows[0]['available_at_utc'], 'frozen_rows': len(original), 'reconciled_rows': len(rows),
        'recovered_rows': len(rows) - len(original), 'wrapped_names': sum(row['wrapped_name'] for row in rows),
        'frozen_value_usd': quality['extracted_total_usd'], 'reconciled_value_usd': total,
    }


def replay_signal(positions, proxies, dates, quotes, providers, protocol, date):
    rows, status = frozen.quote_assets(positions, proxies, dates, quotes, providers, protocol, date)
    assert status == 'cohort_available'
    at = dates.at[date, 'signal_at_utc']
    left = dates.index.get_loc(date) - protocol['warmup_sessions_including_signal'] + 1
    first_bar = dates.index[left]
    snapshots = frozen.snapshot_meta(positions)
    snapshots = snapshots.loc[snapshots.available_at_utc.le(at) & snapshots.report_date.le(date)]
    snapshots = snapshots.drop_duplicates('report_date', keep='last')
    frames = []
    for accession in reversed(snapshots.accession.tolist()):
        frame = positions.loc[positions.accession.eq(accession)]
        day = dates.index.asof(frame.report_date.iat[0])
        frames.append((day, frame, frame.groupby('issuer_key').indices, frame.groupby('cusip').indices))
        if day <= first_bar and len(frames) >= protocol['min_price_anchors']:
            break

    holdings = frames[0][1].set_index('holding_key', drop=False)
    assert len(frames) == 2 and frames[0][0] < first_bar
    assert not any(row['analytical_eligible'] for row in rows)
    for row in rows:
        row['original_status'] = row['status']
        row['original_anchor_count'] = row['anchor_count']
        if row['status'] == ANCHOR_FAILURE and row['anchor_count'] == 1:
            holding = holdings.loc[row['holding_key']]
            frozen.assess_prices(row, holding, row['security_id'].split('.', 1)[1],
                                 providers[frozen.symbol_key(row['ticker'])], frames, quotes, left, first_bar, protocol)

    result = pd.DataFrame(rows)
    accepted = result.loc[result.analytical_eligible]
    for key in ('security_id', 'provider_ticker'):
        assert accepted[key].is_unique, f'Duplicate {key} in candidate result'
    trace = {'signal_date': str(date.date()), 'first_warmup_bar': str(first_bar.date()),
             'available_anchors': [{'report_date': str(frame.report_date.iat[0].date()),
                                    'close_date': str(day.date()), 'accession': frame.accession.iat[0],
                                    'available_at_utc': str(frame.available_at_utc.iat[0])}
                                   for day, frame, _, _ in frames]}
    return result, trace


def verify_accepted(accepted, trace, positions, quotes, protocol):
    assert accepted.ticker_fresh.all() and accepted.has_signal_quote.all()
    assert (accepted.ticker_known_at_utc < accepted.signal_at_utc).all()
    assert (accepted.membership_available_at_utc < accepted.signal_at_utc).all()
    assert accepted.warmup_sessions.eq(protocol['warmup_sessions_including_signal']).all()
    assert accepted.anchor_count.ge(protocol['min_price_anchors']).all()
    assert accepted.oldest_anchor.le(pd.Timestamp(trace['first_warmup_bar'])).all()
    anchor_tables = []
    for anchor in trace['available_anchors']:
        report = positions.loc[positions.accession.eq(anchor['accession'])]
        unique = report.loc[~report.issuer_key.duplicated(keep=False)].set_index('issuer_key')
        anchor_tables.append((anchor, unique))
    for row in accepted.itertuples(index=False):
        ratios = []
        for anchor, report in anchor_tables:
            holding = report.loc[normalize_name(row.issuer_name)]
            assert pd.Timestamp(anchor['available_at_utc']) < row.signal_at_utc
            raw_close = quotes['close'].at[pd.Timestamp(anchor['close_date']), row.provider_ticker]
            ratios.append(raw_close * holding.shares / holding.value_usd)
        error = abs(ratios[1] / ratios[0] - 1)
        assert error <= protocol['matching_relative_tolerance']
        assert np.isclose(error, row.max_relative_anchor_error, rtol=1e-8, atol=2e-15)

        prices = quotes['adj_close'].loc[trace['first_warmup_bar']:row.signal_date, row.provider_ticker]
        assert len(prices) == 253 and prices.notna().all()
        for lag in (21, 63, 126, 252):
            assert np.isclose(prices.pct_change(lag).iat[-1], getattr(row, f'momentum_{lag}'), rtol=2e-13, atol=2e-13)
        for lag in (21, 63):
            assert np.isclose(prices.pct_change().tail(lag).std() * np.sqrt(252),
                              getattr(row, f'volatility_{lag}_annualized'), rtol=2e-13, atol=2e-13)
        assert np.isclose(prices.iat[-1] / prices.tail(252).max() - 1, row.drawdown_252, rtol=2e-13, atol=2e-13)


def main():
    LOCAL.mkdir(parents=True, exist_ok=True)
    manifest = frozen.load_json('build_manifest.json')
    fixed_inputs = {**manifest['input_hashes'], **manifest['outputs']}
    for file, wanted in fixed_inputs.items():
        assert digest(ROOT / file) == wanted, f'Unexpected version of {file}'
    source_manifest = frozen.load_json('historical_source_manifest.json')
    schedules = [extract_early_schedule(record) for record in source_manifest['old_spy']
                 if record['report_date'] in ('1999-09-30', '2000-09-30')]
    assert [len(rows) for rows, _ in schedules] == [500, 499]
    pd.DataFrame([row for rows, _ in schedules for row in rows]).to_csv(LOCAL / 'early_spy_holdings.csv', index=False)

    protocol = frozen.load_json('protocol.json')
    dates = frozen.load_calendar()
    positions, proxies, _ = frozen.load_reports()
    quotes, providers = frozen.load_quotes(dates, proxies, protocol)
    baseline = pd.read_parquet(frozen.LOCAL / 'eligibility.parquet')
    source_admitted = baseline.groupby('signal_date').analytical_eligible.sum()
    target_days = baseline.loc[baseline.signal_date.isin(source_admitted.index[source_admitted.eq(0)]) &
                               baseline.status.eq(ANCHOR_FAILURE) & baseline.anchor_count.eq(1), 'signal_date']
    target_dates = pd.DatetimeIndex(target_days.unique()).sort_values()
    assert len(target_dates) == 12
    outputs = []
    checks = []
    for date in target_dates:
        result, trace = replay_signal(positions, proxies, dates, quotes, providers, protocol, date)
        source = baseline.loc[baseline.signal_date.eq(date)].set_index('holding_key').sort_index()
        restored = result.set_index('holding_key').sort_index()
        assert len(source) == len(restored) and len(restored) >= 480
        assert source.membership_accession.eq(restored.membership_accession).all()
        assert source.status.eq(restored.original_status).all()
        assert source.anchor_count.eq(restored.original_anchor_count).all()
        assert source.ticker.fillna('').eq(restored.ticker.fillna('')).all()
        assert source.security_id.fillna('').eq(restored.security_id.fillna('')).all()
        assert not source.analytical_eligible.any()
        other = result.loc[result.original_status.ne(ANCHOR_FAILURE)]
        assert other.status.eq(other.original_status).all()

        at = dates.at[date, 'signal_at_utc']
        public_positions = positions.loc[positions.available_at_utc.le(at)]
        public_proxies = proxies.loc[proxies.available_at_utc.le(at)]
        historical = quotes['close'].loc[:date].notna().any(axis=0)
        known = set(historical.index[historical])
        past_providers = {key: tuple(value for value in values if value in known) for key, values in providers.items()}
        past_quotes = {field: table.loc[:date, historical] for field, table in quotes.items()}
        replay, _ = replay_signal(public_positions, public_proxies, dates.loc[:date], past_quotes, past_providers, protocol, date)
        status_columns = {'status': NO_SIGNAL_PRICE, 'original_status': NO_SIGNAL_PRICE}
        assert_frame_equal(result.replace(status_columns), replay.replace(status_columns), check_dtype=False)
        reason_subtypes_changed = int(result.status.ne(replay.status).sum())
        assert not replay.loc[result.status.ne(replay.status), 'analytical_eligible'].any()

        future_positions = positions.loc[positions.available_at_utc.gt(at)].assign(
            issuer_key='future-rewrite', price_reported=1000., value_usd=1000.)
        future_proxies = proxies.loc[proxies.available_at_utc.gt(at)].assign(ticker='FUTURE-REWRITE')
        corrupted_quotes = {field: table.copy() for field, table in quotes.items()}
        for table in corrupted_quotes.values():
            table.loc[table.index > date] = -100.
        rewrite, _ = replay_signal(pd.concat([public_positions, future_positions]),
                                   pd.concat([public_proxies, future_proxies]), dates, corrupted_quotes,
                                   providers, protocol, date)
        assert_frame_equal(result, rewrite, check_dtype=False)

        accepted = result.loc[result.analytical_eligible]
        verify_accepted(accepted, trace, positions, quotes, protocol)
        print(f'{date.date()}: {len(accepted)} admitted, independent checks passed', flush=True)
        trace.update(disclosed=len(result), frozen_admitted=int(source.analytical_eligible.sum()),
                     frozen_anchor_failures=int(source.status.eq(ANCHOR_FAILURE).sum()), admitted=len(accepted),
                     accepted_anchor_counts={str(key): int(value) for key, value in accepted.anchor_count.value_counts().items()},
                     passes_200=bool(len(accepted) >= protocol['minimum_release_cross_section']),
                     prefix_removal='pass', no_signal_close_subtypes_changed=reason_subtypes_changed,
                     future_rewrite='pass', independent_feature_rows=len(accepted))
        checks.append(trace)
        outputs.append(result)

    panel = pd.concat(outputs, ignore_index=True)
    panel.to_parquet(LOCAL / 'gap_eligibility.parquet', index=False)
    dispositions = panel.groupby(['signal_date', 'original_status', 'status'], as_index=False).size()
    dispositions.to_csv(OUT / 'gap_dispositions.csv', index=False)
    coverage = pd.read_csv(frozen.OUT / 'coverage_by_signal.csv', parse_dates=['signal_date']).set_index('signal_date')
    first_original = coverage.index[coverage.expected_disclosed_positions.gt(0)][0]
    revised_admitted = coverage.admitted.copy()
    for row in checks:
        revised_admitted.at[pd.Timestamp(row['signal_date'])] = row['admitted']
    wide = revised_admitted.ge(protocol['minimum_release_cross_section'])
    blocks = []
    for _, block in revised_admitted[wide].groupby(wide.ne(wide.shift()).cumsum()):
        blocks.append({'start': str(block.index[0].date()), 'end': str(block.index[-1].date()),
                       'months': len(block), 'min_admitted': int(block.min()), 'max_admitted': int(block.max()),
                       'asset_months': int(block.sum())})
    overlay = {'frozen_admitted_rows': int(coverage.admitted.sum()),
               'added_admitted_rows': int(revised_admitted.sum() - coverage.admitted.sum()),
               'overlay_admitted_rows': int(revised_admitted.sum()),
               'months_with_any_admitted': int(revised_admitted.gt(0).sum()),
               'months_reaching_minimum_cross_section': int(wide.sum()),
               'wide_blocks': blocks}
    restored_rows = []
    for date in coverage.index[coverage.index < first_original]:
        signal = dates.at[date, 'signal_at_utc']
        latest = max((quality for _, quality in schedules if pd.Timestamp(quality['available_at_utc']) <= signal),
                     key=lambda quality: quality['report_date'])
        assert (date - pd.Timestamp(latest['report_date'])).days <= protocol['legacy_schedule_max_age_days']
        assert not proxies.available_at_utc.le(signal).any()
        restored_rows.append({'signal_date': date, 'membership_accession': latest['accession'],
                              'frozen_disclosed': 0, 'restored_disclosed': latest['reconciled_rows'], 'analytical_admitted': 0})
    pd.DataFrame(restored_rows).to_csv(OUT / 'early_disclosed_coverage.csv', index=False)
    paths = [LOCAL / 'early_spy_holdings.csv', LOCAL / 'gap_eligibility.parquet', OUT / 'gap_dispositions.csv',
             OUT / 'early_disclosed_coverage.csv']
    report = {'status': 'passed', 'reason': 'Reconcile two early SPY reports and repair twelve analytical coverage gaps',
              'frozen_run_id': manifest['run_id'], 'frozen_manifest_sha256': digest(frozen.OUT / 'build_manifest.json'),
              'frozen_inputs_and_outputs_checked': len(fixed_inputs), 'forecast_training_runs': 0,
              'early_schedules': [quality for _, quality in schedules], 'early_disclosure_months': len(restored_rows),
              'early_disclosure_rows': sum(row['restored_disclosed'] for row in restored_rows),
              'gap_signals': checks, 'early_only_overlay': overlay,
              'audit_code_sha256': digest(Path(__file__)),
              'output_hashes': {path.relative_to(ROOT).as_posix(): digest(path) for path in paths}}
    json_file(OUT / 'verification.json', report)
    print(json.dumps({'early_disclosure_months': len(restored_rows), 'early_disclosure_rows': report['early_disclosure_rows'],
                     'gaps': [{key: row[key] for key in ('signal_date', 'admitted', 'passes_200')} for row in checks]}, indent=2))


if __name__ == '__main__':
    main()
