"""Проверенные функции идентичности и CrossStats из A20 R14b, без торгов."""

import csv
import gzip
import hashlib
import io
import json
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import pyarrow.parquet as pq

MARKS = 'research/stage_close/s04_causal/nominal_signal_marks.parquet'
PATHS = 'research/data_foundation/s04/development_daily_paths.parquet'
EVENTS = 'research/data_foundation/s04/development_path_events.parquet'
VOLUME_IDS = 'research/stages/s04/close_acceptance/status/daily_volume_matches.csv.gz'
ALIASES = 'data/release_v1/identity/symbol_alias_intervals.csv'
MOVES = 'research/algorithm_growth/round6/identity_bridge/moves.csv'
LEGAL = ('research/stages/s02/identity_round2/protocol.json', 'research/stages/s02/identity_round3/protocol.json')

def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def checked(path, expected):
    raw = path.read_bytes()
    if sha(raw) != expected:
        raise ValueError(f'не совпал SHA-256: {path}')
    return raw


def data_rows(raw):
    return list(csv.DictReader(io.StringIO(raw.decode('utf-8-sig'), newline='')))


def time(value):
    return datetime.fromisoformat(value.replace('Z', '+00:00')).astimezone(timezone.utc)


def iso(value):
    return value.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')


def cross_report(raw, day):
    reader = csv.reader(io.StringIO(raw.decode('ascii'), newline=''))
    header_row = [x.strip() for x in next(reader)]
    if header_row != ['Date', 'Symbol', 'ListingMarket', 'OpeningCross', 'ClosingCross', 'IntradayCross', '']:
        raise ValueError(f'неизвестный формат CrossStats: {day}')
    divider = next(reader)
    if any(x.strip().strip('-') for x in divider):
        raise ValueError(f'нет разделителя CrossStats: {day}')
    expected_date = datetime.fromisoformat(day).strftime('%m/%d/%Y')
    rows, totals, final = {}, [0, 0, 0], None
    for parts in reader:
        if len(parts) != 7:
            raise ValueError(f'неверное число полей CrossStats: {day}')
        stamp, symbol, listing, opening, closing, intraday, tail = [x.strip() for x in parts]
        if stamp != expected_date or not symbol or tail or final is not None:
            raise ValueError(f'неверная дата или порядок CrossStats: {day}')
        values = [int(opening), int(closing), int(intraday)]
        if min(values) < 0:
            raise ValueError(f'отрицательный объем CrossStats: {day}')
        if symbol == 'TOTAL':
            if listing != 'NULL' or totals != values:
                raise ValueError(f'не совпали итоги CrossStats: {day}')
            final = values
        else:
            if symbol in rows:
                raise ValueError(f'повтор символа CrossStats: {day}')
            rows[symbol] = (listing, values[1])
            totals = [a + b for a, b in zip(totals, values)]
    if final is None:
        raise ValueError(f'нет TOTAL в CrossStats: {day}')
    return rows, {'file_date': day, 'rows': len(rows), 'opening_total': final[0],
                  'closing_total': final[1], 'intraday_total': final[2],
                  'listing_blank_rows': sum(not v[0] for v in rows.values())}


def identity_checks(queues, base):
    lag_days = {r['lag'] for r in queues}
    target_windows = {(r['signal'], r['planned_session']) for r in queues}
    target_ids = {r['security_id'] for r in queues}
    marks, lag_paths, execution = {}, {}, defaultdict(set)
    signal_ticker_ids, lag_ticker_ids, exec_ticker_ids = defaultdict(set), defaultdict(set), defaultdict(set)
    cols = ['signal_date', 'security_id', 'source_symbol', 'nominal_mark_admitted',
            'signal_at_utc', 'ticker_accession', 'latest_anchor_published_at_utc']
    for batch in pq.ParquetFile(base / MARKS).iter_batches(columns=cols):
        for row in batch.to_pylist():
            if not row['nominal_mark_admitted'] or not row['source_symbol']:
                continue
            key = (row['signal_date'].date().isoformat(), row['security_id'])
            if key in marks:
                raise ValueError('неоднозначный сигнальный якорь')
            marks[key] = row
            signal_ticker_ids[(key[0], row['source_symbol'])].add(row['security_id'])
    cols = ['signal_date', 'date', 'security_id', 'basis_failure', 'share_factor_from_anchor']
    for batch in pq.ParquetFile(base / PATHS).iter_batches(columns=cols):
        for row in batch.to_pylist():
            day, signal = row['date'].date().isoformat(), row['signal_date'].date().isoformat()
            key = (day, row['security_id'])
            if day not in lag_days or signal >= day:
                continue
            if key not in lag_paths or signal > lag_paths[key]['anchor']:
                lag_paths[key] = {'anchor': signal, 'basis_failure': row['basis_failure'],
                                  'factor': row['share_factor_from_anchor']}
    for (day, sid), path in lag_paths.items():
        prior = marks.get((path['anchor'], sid)) if not path['basis_failure'] else None
        if prior:
            lag_ticker_ids[(day, prior['source_symbol'])].add(sid)
    with gzip.open(base / VOLUME_IDS, 'rt', encoding='utf-8', newline='') as stream:
        for row in csv.DictReader(stream):
            key = (row['signal_date'], row['day'], row['security_id'])
            if (key[0], key[1]) in target_windows and row['source_symbol']:
                execution[key].add(row['source_symbol'])
                exec_ticker_ids[(key[0], key[1], row['source_symbol'])].add(key[2])
    intervals = data_rows((base / ALIASES).read_bytes())
    moves = data_rows((base / MOVES).read_bytes())
    legal = [event for path in LEGAL for event in json.loads((base / path).read_bytes())['events']]
    spin_offs = [('2021-06-03', 'CUSIP.58933Y105', 'CUSIP.68622V106'),
                 ('2021-11-15', 'CUSIP.756109104', 'CUSIP.68629Y103')]
    events = defaultdict(set)
    cols = ['date', 'security_id', 'basis_failure', 'split_ratio', 'event_type']
    for batch in pq.ParquetFile(base / EVENTS).iter_batches(columns=cols):
        for row in batch.to_pylist():
            if row['security_id'] not in target_ids:
                continue
            if row['basis_failure'] or (row['split_ratio'] is not None and row['split_ratio'] != 1):
                events[row['security_id']].add((row['date'].date().isoformat(), str(row['event_type'])))
    result = {}
    for row in queues:
        lag, signal, planned, sid = row['lag'], row['signal'], row['planned_session'], row['security_id']
        key = (signal, sid)
        path = lag_paths.get((lag, sid))
        prior = marks.get((path['anchor'], sid)) if path and not path['basis_failure'] else None
        prior_symbol = prior['source_symbol'] if prior else ''
        if prior_symbol != row['earlier_symbol']:
            raise ValueError(f'ранний якорь не совпал: {key}')
        if prior and (not prior['signal_at_utc'] or time(iso(prior['signal_at_utc'])) >= time(lag + 'T00:00:00Z')):
            raise ValueError(f'ранний якорь недоступен до лаг-сессии: {key}')
        current = marks.get((signal, sid))
        if (not current or current['source_symbol'] != row['signal_symbol']
                or not current['signal_at_utc'] or time(iso(current['signal_at_utc'])) != time(row['signal_at_utc'])):
            raise ValueError(f'сигнальный тикер не совпал: {key}')
        exec_symbols = execution[(signal, planned, sid)]
        if len(exec_symbols) != 1:
            raise ValueError(f'нет однозначной исполнительной привязки: {key}')
        exec_symbol = next(iter(exec_symbols))
        if row.get('execution_symbol') and row['execution_symbol'] != exec_symbol:
            raise ValueError(f'тикер исполнения не совпал: {key}')
        ticker = row['signal_symbol']
        interval_sets = [
            {x['observed_symbol'] for x in intervals if x['source_symbol'] == ticker
             and x['valid_from'] <= day and (not x['valid_to_exclusive'] or day < x['valid_to_exclusive'])}
            for day in (lag, signal, planned)
        ]
        alias_issue = len({tuple(sorted(x)) for x in interval_sets}) > 1 or any(len(x) > 1 for x in interval_sets)
        move_issue = any(x['first_session'] >= lag and x['first_session'] <= planned
                         and sid in (x['old_id'], x['new_id']) for x in moves)
        legal_issue = any((sid == x['old'] and x['first_unsafe_old_session'] <= planned)
                          or (sid == x['new'] and lag < x['first_safe_new_session']) for x in legal)
        spin_issue = any(lag <= day <= planned and sid in (parent, child)
                         for day, parent, child in spin_offs)
        basis_issue = (not path or path['basis_failure'] or path['factor'] != 1
                       or any(lag <= d <= planned for d, _ in events[sid]) or spin_issue)
        if not prior_symbol:
            status = 'missing_prior_anchor'
        elif (prior_symbol != ticker or exec_symbol != ticker
              or lag_ticker_ids[(lag, ticker)] != {sid}
              or signal_ticker_ids[(signal, ticker)] != {sid}
              or exec_ticker_ids[(signal, planned, ticker)] != {sid}):
            status = 'ticker_changed_or_ambiguous'
        elif alias_issue or move_issue or legal_issue or basis_issue:
            status = 'known_identity_or_share_basis_change'
        else:
            status = 's04_three_point_model_consistent'
        result[key] = {
            'execution_symbol': exec_symbol,
            'prior_anchor_signal': path['anchor'] if prior else '',
            'prior_ticker_accession': prior['ticker_accession'] if prior else '',
            'prior_anchor_signal_at_utc': iso(prior['signal_at_utc']) if prior else '',
            'basis_factor_on_lag': str(path['factor']) if path and path['factor'] is not None else '',
            'identity_status': status,
            'class_status': 'class_not_independently_dated_on_lag',
            'share_basis_status': 's04_factor_one_no_recorded_change' if not basis_issue else 'unknown_or_changed',
            'identity_limitation': 'prior_anchor_and_derived_path_not_independent_dated_exchange_master',
        }
    return result


def availability(report, cutoff):
    if not report:
        return 'unknown_no_file', 'not_applicable'
    if time(report['ftp_mdtm_utc']) >= time(cutoff):
        return 'unknown_current_version_modified_after_signal', 'blocked_current_version_after_signal'
    return 'unknown_first_publication_and_version', 'assumed_next_session_not_proven'


def classify(earlier, scope, identity, report, cutoff, entries):
    result = {'reported_listing_market': '', 'nasdaq_q_closing_shares': '',
              'other_venue': '', 'other_venue_closing_shares': '', 'volume_status': '',
              'strict_availability': '', 'next_session_assumption': '', 'missing_reason': ''}
    if scope == 'already_zero':
        result.update(volume_status='not_searched_already_zero', strict_availability='not_evaluated',
                      next_session_assumption='not_applicable', missing_reason='already_zero_after_prior_filter_not_zero_auction_volume')
        return result
    if not earlier:
        result.update(volume_status='unknown_missing_prior_symbol', strict_availability='unknown_identity',
                      next_session_assumption='not_applicable', missing_reason='dated_prior_identity_missing_no_backfill')
        return result
    if identity != 's04_three_point_model_consistent':
        result.update(volume_status='unknown_identity_or_basis', strict_availability='unknown_identity',
                      next_session_assumption='not_applicable', missing_reason=identity)
        return result
    if report is None:
        result.update(volume_status='unknown_no_file', strict_availability='unknown_no_file',
                      next_session_assumption='not_applicable', missing_reason='source_file_missing')
        return result
    event = entries.get(earlier)
    if event is None:
        result.update(volume_status='no_nasdaq_row', strict_availability='unknown_no_row',
                      next_session_assumption='not_applicable', missing_reason='nasdaq_row_absent_not_zero')
        return result
    listing, value = event
    result['reported_listing_market'] = listing
    if not listing:
        result.update(volume_status='unknown_listing', strict_availability='unknown_listing',
                      next_session_assumption='not_applicable', missing_reason='listing_market_blank')
        return result
    if listing != 'Q':
        result.update(other_venue='Nasdaq', other_venue_closing_shares=str(value),
                      volume_status='outside_Q_zero' if value == 0 else 'outside_Q_positive',
                      strict_availability='not_Q_for_model_matched_symbol', next_session_assumption='not_applicable',
                      missing_reason='primary_auction_volume_and_publication_not_established')
        return result
    strict, assumed = availability(report, cutoff)
    result.update(nasdaq_q_closing_shares=str(value), volume_status='Q_zero' if value == 0 else 'Q_positive',
                  strict_availability=strict, next_session_assumption=assumed,
                  missing_reason='first_publication_version_and_primary_dated_identity_unconfirmed')
    return result
