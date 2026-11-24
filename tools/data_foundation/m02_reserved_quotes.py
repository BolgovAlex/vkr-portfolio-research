"""Audit coverage of the reserved S02 roster without computing outcomes or changing eligibility."""

import argparse
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import datetime
from hashlib import sha256
import json
from pathlib import PureWindowsPath
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from tools.data_foundation import m02_january_2022 as january
from tools.stage_close.s03 import ROOT, file_info, load_json
from tools.stage_close.s04_causal.build import MAX_ANCHOR_AGE_DAYS

OUT = ROOT / 'research/completion/m02_reserved_quotes'
S02_MANIFEST = ROOT / 'research/data_foundation/s02/run.json'
REPORTS = ROOT / 'research/stage_close/s02/source_manifest.json'
S04_PROTOCOL = ROOT / 'research/data_foundation/s04/protocol.json'
S04_PATHS = ROOT / 'research/data_foundation/s04/development_daily_paths.parquet'
START, END = '2022-01-01', '2025-12-31'
LEGACY_END = '2021-12-31'
JAN = '2022-01-31'
CLOSES = 253


@dataclass
class Archive:
    symbol: str
    positive_close: pd.Series
    valid_bar: pd.Series
    events: dict
    receipt: dict


def read_archive(record, end):
    path = january.PRICES / 'raw' / PureWindowsPath(record['file']).name
    payload = path.read_bytes()
    digest = sha256(payload).hexdigest()
    if digest != record['sha256']:
        raise ValueError(f'Bad archive SHA-256 for {path.name}')
    source, = json.loads(payload)['chart']['result']
    meta = source['meta']
    if (meta['currency'], meta['instrumentType'], meta['dataGranularity']) != ('USD', 'EQUITY', '1d'):
        raise ValueError(f'Unexpected archive instrument metadata for {path.name}')
    timezone = ZoneInfo(meta['exchangeTimezoneName'])

    def day(timestamp):
        return datetime.fromtimestamp(timestamp, tz=timezone).date().isoformat()

    date_index = pd.Index([day(stamp) for stamp in source['timestamp']])
    if not date_index.is_unique or not date_index.is_monotonic_increasing:
        raise ValueError(f'Duplicate or unsorted archive sessions in {path.name}')
    quote, = source['indicators']['quote']
    frame = pd.DataFrame({field: quote[field] for field in (*january.OHLC, 'volume')},
                         index=date_index, dtype=float).loc[:end]
    ohlc = frame[list(january.OHLC)]
    positive_close = np.isfinite(frame.close) & frame.close.gt(0)
    valid_bar = (np.isfinite(ohlc).all(axis=1) & ohlc.gt(0).all(axis=1)
                 & frame.high.ge(ohlc.max(axis=1) - 1e-6)
                 & frame.low.le(ohlc.min(axis=1) + 1e-6)
                 & np.isfinite(frame.volume) & frame.volume.gt(0))
    events = {}
    for kind, group in source.get('events', {}).items():
        dates = sorted(date for item in group.values() if (date := day(item['date'])) <= end)
        if len(set(dates)) != len(dates):
            # Preserve coverage while making duplicate corporate terms visible.
            events.setdefault('duplicate_event', set()).update(dates)
        events[kind] = set(dates)
    return Archive(meta['symbol'], positive_close, valid_bar, events,
                   {'ticker': record['ticker'], 'basename': path.name, 'sha256': digest,
                    'provider_ticker': meta['symbol']})


def inputs():
    calendar = pd.read_csv(january.CALENDAR, dtype={'date': str}).set_index('date', verify_integrity=True)
    assert calendar.index.is_monotonic_increasing
    admissions = pd.read_parquet(january.ADMISSIONS, filters=[('signal_date', '>=', pd.Timestamp(START)),
                                                             ('signal_date', '<=', pd.Timestamp(END))])
    assert not admissions.duplicated(['signal_date', 'security_id']).any()
    assert not admissions.duplicated(['signal_date', 'ticker']).any()
    assert admissions.security_id.str.fullmatch(r'CUSIP\.[A-Z0-9*@#]{9}').all()
    assert admissions.currency.eq('USD').all()
    for column in ('membership_available_at_utc', 'ticker_known_at_utc', 'cusip_known_at_utc'):
        assert admissions[column].le(admissions.signal_at_utc).all(), column
    admissions['day'] = admissions.signal_date.dt.strftime('%Y-%m-%d')
    assert admissions.day.nunique() == 48
    assert admissions.groupby('day').signal_at_utc.nunique().eq(1).all()
    register = pd.read_csv(january.REGISTER, dtype=str, keep_default_na=False).set_index(
        'source_symbol', verify_integrity=True)
    records = [*load_json(january.FUTURE),
               *(json.loads(line) for line in january.RETRY.read_text().splitlines() if line)]
    witnesses = {row['ticker']: row for row in records if row['status'] == 'downloaded'}
    archives = {ticker: read_archive(witnesses[ticker], calendar.index[-1])
                for ticker in sorted(set(admissions.ticker) & witnesses.keys())}
    panel = pd.read_parquet(january.BARS, columns=['date', 'security_id', 'source_symbol', 'provider_symbol',
                                                  'source_kind', 'close_provider'],
                            filters=[('date', '>=', '2021-02-01'), ('date', '<=', LEGACY_END),
                                     ('source_kind', '==', 'yahoo_1d')])
    groups = {key: frame.set_index('date', verify_integrity=True).sort_index()
              for key, frame in panel.groupby(['source_symbol', 'provider_symbol'], sort=False)}
    anchors = pd.read_parquet(january.ANCHORS, filters=[('signal_date', '==', pd.Timestamp(LEGACY_END))])
    anchors = anchors.loc[anchors.nominal_mark_admitted].set_index('security_id', verify_integrity=True)
    report_dates = {row['accession']: row['report_date'] for row in load_json(REPORTS)['nport']}
    for row in anchors.itertuples():
        assert all(accession in report_dates for accession in row.anchor_accessions.split('|'))
    strict_paths = pd.read_parquet(S04_PATHS, columns=['signal_date', 'security_id', 'date'])
    assert pd.Timestamp(strict_paths.signal_date.max()) < pd.Timestamp(START)
    assert pd.Timestamp(strict_paths.date.max()) < pd.Timestamp(START)
    actions = pd.read_csv(january.ACTIONS, dtype=str).fillna('')
    return calendar, admissions, register, archives, groups, anchors, report_dates, actions


def count_dated_true(series, dates):
    return int(series.reindex(dates, fill_value=False).sum())


def audit(calendar, admissions, register, archives, legacy_groups, anchors, report_dates, actions, only=None):
    signals = []
    executions = []
    calendar_days = calendar.index
    monthly_days = calendar_days[calendar.is_month_end & calendar.index.to_series().between(START, END)]
    assert list(monthly_days) == sorted(admissions.day.unique())
    ready = pd.to_datetime(calendar.daily_bar_available_at_utc, utc=True, format='mixed')
    roster_changes = defaultdict(list)
    for date, ticker, sid in admissions[['day', 'ticker', 'security_id']].itertuples(index=False, name=None):
        roster_changes[ticker].append((date, sid))
    for position, day in enumerate(monthly_days):
        if only is not None and day != only:
            continue
        location = calendar_days.get_loc(day)
        warm = calendar_days[location - CLOSES + 1:location + 1]
        old_days, new_days = warm[warm <= LEGACY_END], warm[warm > LEGACY_END]
        assert len(warm) == CLOSES
        entry = calendar_days[location + 1] if location + 1 < len(calendar_days) else None
        exit_day = None
        if position + 1 < len(monthly_days):
            next_position = calendar_days.get_loc(monthly_days[position + 1]) + 1
            if next_position < len(calendar_days):
                exit_day = calendar_days[next_position]
        hold_days = calendar_days[(calendar_days >= entry) & (calendar_days <= exit_day)] if exit_day else []
        roster = admissions.loc[admissions.day.eq(day)].sort_values('security_id')
        assert ready.loc[warm].le(roster.signal_at_utc.iat[0]).all()
        if entry:
            assert ready.at[entry] > roster.signal_at_utc.iat[0]
        known = actions.loc[actions.announced_date.le(day)]
        for row in roster.itertuples(index=False):
            key = row.ticker, row.provider_ticker
            sid = row.security_id
            archive = archives.get(row.ticker)
            linked = archive is not None and archive.symbol == row.provider_ticker
            legacy = legacy_groups.get(key)
            legacy_id = None
            prior_closes = 0
            if legacy is not None:
                if legacy.security_id.nunique() == 1:
                    legacy_id = legacy.security_id.iat[-1]
                prior_closes = count_dated_true(np.isfinite(legacy.close_provider) & legacy.close_provider.gt(0),
                                                old_days)
            new_closes = count_dated_true(archive.positive_close, new_days) if linked else 0
            full_warmup = prior_closes + new_closes == CLOSES and (not len(old_days) or legacy_id is not None)
            anchor = anchors.loc[sid] if sid in anchors.index else None
            same_anchor = (anchor is not None and legacy_id == anchor.v1_security_id
                           and row.ticker == anchor.source_symbol
                           and anchor.latest_anchor_published_at_utc <= row.signal_at_utc)
            basis = (linked and row.ticker in register.index
                     and register.at[row.ticker, 'future_metadata_sha256'] == archive.receipt['sha256'])
            issuer_actions = known.loc[known.security_id.eq(sid)]
            provider_basis_days = (archive.events.get('splits', set()) | archive.events.get('duplicate_event', set())
                                   if linked else set())
            events_to_signal = sorted(date for date in provider_basis_days if LEGACY_END < date <= day)
            known_basis = issuer_actions.loc[issuer_actions.kind.ne('cash'), 'ex_date']
            events_to_signal = sorted(set(events_to_signal) | {d for d in known_basis if LEGACY_END < d <= day})
            last_legal_anchor = None
            anchor_status = 'no_same_cusip_december_anchor'
            if same_anchor:
                oldest = min(report_dates[a] for a in anchor.anchor_accessions.split('|'))
                last_legal_anchor = (pd.Timestamp(oldest) + pd.Timedelta(days=MAX_ANCHOR_AGE_DAYS)).date().isoformat()
                if not basis:
                    anchor_status = 'missing_or_mismatched_provider_basis'
                elif events_to_signal:
                    anchor_status = 'basis_event_requires_new_anchors'
                elif day > last_legal_anchor:
                    anchor_status = 'published_december_anchors_expired'
                elif not archive.valid_bar.get(day, False):
                    anchor_status = 'invalid_signal_ohlcv'
                else:
                    anchor_status = 'conditional_same_cusip_anchor'
            conditional = anchor_status == 'conditional_same_cusip_anchor'
            signals.append({
                'signal_date': day, 'security_id': sid, 'ticker': row.ticker, 'provider_ticker': row.provider_ticker,
                'signal_at_utc': row.signal_at_utc.isoformat(), 'membership_accession': row.membership_accession,
                'ticker_evidence_accession': row.ticker_evidence_accession, 'window_first_close': warm[0],
                'pit_admitted': True, 'local_archive_exists': archive is not None, 'provider_symbol_matches': linked,
                'legacy_positive_closes': prior_closes, 'reserved_positive_closes': new_closes,
                'raw_signal_close': linked and bool(archive.positive_close.get(day, False)),
                'exact_positive_close_window': full_warmup, 'same_cusip_december_anchor': same_anchor,
                'anchor_status': anchor_status, 'signal_nominal_candidate': conditional,
                'last_allowed_signal_for_december_anchors': last_legal_anchor,
                'last_seen_provider_basis_event': events_to_signal[-1] if events_to_signal else None,
                'archive_sha256': archive.receipt['sha256'] if archive else None,
            })
            next_raw = linked and bool(archive.positive_close.get(entry, False))
            next_valid = linked and bool(archive.valid_bar.get(entry, False))
            date_cash = set(issuer_actions.loc[issuer_actions.kind.eq('cash'), 'ex_date'])
            next_cash = (entry in archive.events.get('dividends', set()) if linked else False) or entry in date_cash
            next_basis = entry in provider_basis_days or entry in set(known_basis)
            pending_spin = entry in set(issuer_actions.loc[issuer_actions.kind.eq('spin_off'), 'pay_date'])
            next_close = conditional and next_valid and not next_basis
            if entry is None:
                next_status = 'scheduled_session_outside_calendar'
            elif not next_raw:
                next_status = 'archive_close_missing'
            elif not conditional:
                next_status = 'no_signal_nominal_candidate'
            elif not next_valid:
                next_status = 'invalid_next_ohlcv'
            elif next_basis:
                next_status = 'basis_event_at_execution'
            elif next_cash:
                next_status = ('cash_terms_known_opening_holdings_only' if entry in date_cash else
                               'cash_terms_unconfirmed_opening_holdings_only')
            elif pending_spin:
                next_status = 'conditional_close_cum_rights_pending_spin_off'
            else:
                next_status = 'conditional_close_trade_status_unconfirmed'
            path_complete = bool(linked and len(hold_days)
                                 and count_dated_true(archive.valid_bar, hold_days) == len(hold_days))
            path_event_days = set()
            issue_change = False
            if exit_day:
                observed = set().union(*archive.events.values()) if linked else set()
                known_ex_dates = set(issuer_actions.ex_date)
                path_event_days = {date for date in observed | known_ex_dates if entry < date <= exit_day}
                issue_change = any(day < dated_signal <= exit_day and other != sid
                                   for dated_signal, other in roster_changes[row.ticker])
            executions.append({
                'signal_date': day, 'security_id': sid, 'next_scheduled_session': entry,
                'next_raw_close': next_raw, 'next_valid_ohlcv': next_valid,
                'next_cash_event': next_cash, 'next_basis_event': next_basis,
                'next_pending_spin_off': pending_spin, 'next_close_state': next_status,
                'next_nominal_candidate': next_close, 'holder_exit_session': exit_day,
                'raw_holder_path_complete': path_complete, 'holder_provider_or_known_event_days': len(path_event_days),
                'holder_ticker_cusip_change_observed_in_s02': issue_change,
                'candidate_path_without_flagged_events': (next_close and path_complete
                                                         and not path_event_days and not issue_change),
                'strict_ledger_available': False,
                'strict_ledger_state': 'no_reserved_strict_s04_release',
            })
    return pd.DataFrame(signals), pd.DataFrame(executions)


def summarize(signals, executions):
    frame = signals.merge(executions, on=['signal_date', 'security_id'], validate='one_to_one')
    frame['window_and_next_raw'] = frame.exact_positive_close_window & frame.next_raw_close
    frame['window_and_signal_nominal_candidate'] = frame.exact_positive_close_window & frame.signal_nominal_candidate
    frame['window_and_next_nominal_candidate'] = frame.exact_positive_close_window & frame.next_nominal_candidate
    frame['next_nominal_no_unconfirmed_cash'] = (frame.next_nominal_candidate
        & frame.next_close_state.ne('cash_terms_unconfirmed_opening_holdings_only'))
    months = frame.groupby('signal_date', sort=True).agg(
        s02_keys=('security_id', 'size'), **{name: (name, 'sum') for name in (
            'pit_admitted', 'local_archive_exists', 'provider_symbol_matches', 'raw_signal_close',
            'exact_positive_close_window', 'same_cusip_december_anchor', 'signal_nominal_candidate',
            'window_and_signal_nominal_candidate', 'next_raw_close', 'next_valid_ohlcv',
            'window_and_next_raw', 'next_nominal_candidate', 'window_and_next_nominal_candidate',
            'next_nominal_no_unconfirmed_cash', 'raw_holder_path_complete',
            'candidate_path_without_flagged_events', 'strict_ledger_available')},
        next_scheduled_session=('next_scheduled_session', 'first'), holder_exit_session=('holder_exit_session', 'first'),
    ).reset_index()
    return months


def verify_initial_month(signals, executions):
    signal_file = january.OUT / 'signal.csv'
    next_file = january.OUT / 'next_close.csv'
    jan_signals = signals.loc[signals.signal_date.eq(JAN)].set_index('security_id').sort_index()
    jan_next = executions.loc[executions.signal_date.eq(JAN)].set_index('security_id').sort_index()
    signal_reference = pd.read_csv(signal_file).set_index('security_id', verify_integrity=True).sort_index()
    next_reference = pd.read_csv(next_file).set_index('security_id', verify_integrity=True).sort_index()
    identities = ['ticker', 'provider_ticker', 'membership_accession']
    pd.testing.assert_frame_equal(jan_signals[identities], signal_reference[identities])
    for actual, expected in ((jan_signals.exact_positive_close_window, signal_reference.warmup_close_coverage),
                             (jan_signals.signal_nominal_candidate, signal_reference.signal_nominal_close.notna()),
                             (jan_next.next_raw_close, next_reference.next_raw_close_observed),
                             (jan_next.next_valid_ohlcv, next_reference.next_raw_ohlcv_valid),
                             (jan_next.next_nominal_candidate, next_reference.next_nominal_close_candidate.notna())):
        pd.testing.assert_series_equal(actual, expected, check_names=False)
    return signal_file, next_file


def verify_prefix(sources, signals, executions):
    for day in (JAN, '2024-01-31'):
        archives = {}
        for key, item in sources[3].items():
            close = item.positive_close.where(item.positive_close.index <= day, False)
            bar = item.valid_bar.where(item.valid_bar.index <= day, False)
            events = {kind: {stamp for stamp in dates if stamp <= day} for kind, dates in item.events.items()}
            archives[key] = replace(item, positive_close=close, valid_bar=bar, events=events)
        altered_signals, altered_execution = audit(*sources[:3], archives, *sources[4:], only=day)
        saved = signals.loc[signals.signal_date.eq(day)].reset_index(drop=True)
        pd.testing.assert_frame_equal(saved, altered_signals, check_dtype=False)
        assert executions.loc[executions.signal_date.eq(day), 'next_raw_close'].any()
        assert not altered_execution.next_raw_close.any()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', help='Verify saved artifacts against a clean rerun')
    args = parser.parse_args()
    sources = inputs()
    signals, executions = audit(*sources)
    monthly = summarize(signals, executions)
    jan = monthly.loc[monthly.signal_date.eq(JAN)].iloc[0]
    jan_reference_file = january.OUT / 'summary.json'
    reference = load_json(jan_reference_file)
    assert len(signals) == len(executions) == 20_669 and len(monthly) == 48
    assert (jan.s02_keys, jan.exact_positive_close_window, jan.signal_nominal_candidate,
            jan.next_valid_ohlcv, jan.next_nominal_candidate) == (
        reference['s02_keys'], reference['full_positive_close_window'], reference['december_anchor_verified_keys'],
        reference['next_raw_valid_ohlcv'], reference['signal_analytical_and_next_nominal_candidates'])
    signal_reference, next_reference = verify_initial_month(signals, executions)
    verify_prefix(sources, signals, executions)
    inputs_hashed = [file_info(path) for path in (
        january.ADMISSIONS, S02_MANIFEST, january.CALENDAR, january.BARS, january.REGISTER,
        january.FUTURE, january.RETRY, january.ANCHORS, REPORTS, january.ACTIONS,
        jan_reference_file, signal_reference, next_reference, S04_PROTOCOL, S04_PATHS)]
    assert inputs_hashed[0]['sha256'] == load_json(S02_MANIFEST)['outputs'][inputs_hashed[0]['path']]
    artifacts = {'by_month.csv': monthly, 'signal_coverage.parquet': signals, 'execution_coverage.parquet': executions}
    OUT.mkdir(parents=True, exist_ok=True)
    for name, frame in artifacts.items():
        path = OUT / name
        if name.endswith('.csv'):
            payload = frame.to_csv(index=False, lineterminator='\n').encode()
            if args.check:
                assert path.read_bytes() == payload, path
            else:
                path.write_bytes(payload)
        elif args.check:
            pd.testing.assert_frame_equal(pd.read_parquet(path), frame)
        else:
            frame.to_parquet(path, index=False, compression='zstd')
    result = {
        'scope': 'Coverage on fixed PIT S02 keys, no returns, no training, no strategy results',
        'window_closes': CLOSES, 'months': len(monthly), 's02_keys': len(signals),
        'full_positive_close_windows': int(signals.exact_positive_close_window.sum()),
        'full_windows_with_next_raw_close': int(monthly.window_and_next_raw.sum()),
        'strict_ledger_available_keys': int(executions.strict_ledger_available.sum()),
        'checks': {'january_s02_and_quote_rows_match_reference': True,
                   'erase_later_quotes_and_events_preserves_signals': [JAN, '2024-01-31']},
        'counts': {key: {str(state): int(count) for state, count in sorted(frame[key].value_counts().items())}
                   for frame, key in ((signals, 'anchor_status'), (executions, 'next_close_state'))},
        'assumptions': [
            'The provider archive is retrospective and cannot establish first-publication quote vintage.',
            'The December scale is conditional, keeps all its original anchors, and expires when the oldest is over 440 days.',
            'A split, duplicated corporate event, or known noncash event ends the carried basis until a new release verifies it.',
            'The ledger gate is closed because the published S04 daily paths end in 2021. Raw paths flag gaps and events only.',
            'December 2025 next session and November 2025 holder end are right-censored by the published calendar.',
        ],
        'input_receipts': inputs_hashed,
        'archive_receipts': [item.receipt for item in sources[3].values()],
        'artifacts': [file_info(OUT / name) for name in artifacts],
        'code': file_info(ROOT / 'tools/data_foundation/m02_reserved_quotes.py'),
    }
    payload = (json.dumps(result, indent=2, ensure_ascii=False) + '\n').encode()
    if args.check:
        assert (OUT / 'verification.json').read_bytes() == payload
    else:
        (OUT / 'verification.json').write_bytes(payload)
    print(monthly.to_string(index=False))


if __name__ == '__main__':
    main()
