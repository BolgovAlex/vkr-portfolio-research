"""Сопоставление публичных уведомлений NYSE с правами в резерве S01."""

from argparse import ArgumentParser
from bisect import bisect_right
from collections import defaultdict
import csv
from fractions import Fraction
import gzip
from hashlib import sha256
import json
from pathlib import Path

from research.completion.s01_48_source_admission import audit as reference
from research.completion.s01_monthly_paths.audit import csv_text, frozen_rosters, load_cta
from tools.data_foundation.m02_reserved_quotes import read_archive
from tools.data_foundation.m02_reserved_roster import archive_records


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
SOURCE = reference.HERE
SETTLEMENT = HERE.parent / 'm06_settlement_extension/trade_dates.csv'
NOTICE_FIELDS = ('issue_symbol', 'issuer_name', 'ex_date', 'record_date', 'pay_date', 'is_cancelled')


def csv_rows(path):
    with path.open(newline='') as stream:
        return list(csv.DictReader(stream))


def exchange_notices(raw):
    receipts = json.loads((HERE / 'receipts.json').read_text())
    observed = defaultdict(set)
    totals = defaultdict(set)
    pages = defaultdict(list)
    for receipt in receipts:
        axis, page = receipt['axis'], receipt['page']
        body = (raw / f'{axis}-{page}.json').read_bytes()
        if len(body) != receipt['size'] or sha256(body).hexdigest() != receipt['sha256']:
            raise ValueError(f'Изменилась квитанция NYSE {axis}-{page}')
        report = json.loads(body)
        results = report['results']
        assert report['count'] == receipt['count'] and len(results) == receipt['rows']
        for row in results:
            day = row[f'{axis}_date']
            assert day is None or '2022-01-21' <= day <= '2026-02-10'
            assert isinstance(row['is_cancelled'], bool)
            observed[axis].add(tuple(row[key] for key in NOTICE_FIELDS))
        totals[axis].add(report['count'])
        pages[axis].append(page)
    assert observed.keys() == {'record', 'ex'}
    for axis, rows in observed.items():
        assert totals[axis] == {len(rows)}
        assert pages[axis] == list(range(1, (len(rows) + 49) // 50 + 1))
    combined = observed['record'] | observed['ex']
    notices = [dict(zip(NOTICE_FIELDS, values, strict=True)) for values in
               sorted(combined, key=lambda row: tuple(str(val) for val in row))]
    dated = {axis: sum(row[NOTICE_FIELDS.index(f'{axis}_date')] is not None for row in rows)
             for axis, rows in observed.items()}
    return notices, {axis: len(rows) for axis, rows in observed.items()}, dated


def cash_dates(notices):
    settlement = csv_rows(SETTLEMENT)
    due = [row['candidate_settlement_date'] for row in settlement]
    assert due == sorted(due)
    exception_dates = defaultdict(set)
    for notice in notices:
        if not notice['is_cancelled']:
            exception_dates[notice['issue_symbol'], notice['record_date']].add(notice['ex_date'])
    rows = []
    for terms in csv_rows(SOURCE / 'issuer_dividend_gap_terms.csv'):
        record = terms['issuer_record_date']
        assert due[0] <= record < due[-1]
        commercial = settlement[bisect_right(due, record)]
        exception = exception_dates[terms['symbol'], record]
        rows.append({
            **terms,
            'standard_first_order_settling_after_record': commercial['trade_date'],
            'standard_order_settlement_date': commercial['candidate_settlement_date'],
            'provider_matches_standard': terms['provider_ex_date'] == commercial['trade_date'],
            'published_nyse_exception_matches_record': bool(exception),
            'published_nyse_exception_ex_dates': '|'.join(sorted(day for day in exception if day)),
        })
    return rows


def signal_notices(notices, schedules, lookups, groups):
    with gzip.open(SOURCE / 'dividend_events.csv.gz', 'rt', newline='') as stream:
        flags = {(row['signal'], row['security_id'], row['ex_session']): row['provider_event_types']
                 for row in csv.DictReader(stream) if row['provider_event_types']}
    by_day = defaultdict(list)
    for notice in notices:
        if notice['ex_date'] and not notice['is_cancelled']:
            by_day[notice['ex_date']].append(notice)
    hits = []
    for signal, sessions in schedules.items():
        for day in sessions:
            if day not in by_day:
                continue
            symbols = {ticker: key for key, (ticker, venue) in lookups[signal, day].items()
                       if venue in (None, 'NYSE')}
            for notice in by_day[day]:
                key = symbols.get(notice['issue_symbol'])
                if key is not None:
                    hits.append({
                        'signal': signal,
                        'security_id': key,
                        **notice,
                        'pre_signal_candidate': key in groups[signal]['pre_signal'],
                        'prior_audit_event_types_at_ex_date': flags.get((signal, key, day), ''),
                        'interval_edge': ('entry' if day == sessions[0] else
                                          'exit' if day == sessions[-1] else 'inside'),
                    })
    return hits


def released_terms(hits):
    terms = {(row['security_id'], row['ex_date']): row for row in csv_rows(HERE / 'issuer_terms.csv')}
    records = archive_records()
    archives = {name: read_archive(records[name], '2025-12-31')
                for name in sorted({event['symbol'] for event in terms.values()} & records.keys())}
    matches = []
    for row in hits:
        key = row['security_id'], row['ex_date']
        if key not in terms:
            continue
        event = terms[key]
        assert row['issue_symbol'] == event['symbol']
        assert row['record_date'] == event['record_date']
        assert row['pay_date'] == event['distribution_date']
        assert event['distribution_date'] <= event['ex_date']
        assert not row['prior_audit_event_types_at_ex_date'], key
        archive = archives.get(event['symbol'])
        if archive is None:
            archive_row = {'yahoo_archive_state': 'not_downloaded', 'yahoo_archive_flag': ''}
        else:
            assert archive.symbol == event['symbol']
            assert event['ex_date'] in archive.positive_close.index
            flags = sorted(kind for kind, dates in archive.events.items() if event['ex_date'] in dates)
            archive_row = {'yahoo_archive_state': 'event_day_covered', 'yahoo_archive_flag': '|'.join(flags)}
        matches.append((row, {**event, **archive_row}))
    assert {(row['security_id'], row['ex_date']) for row, _ in matches} == terms.keys()
    return matches, [archive.receipt for archive in archives.values()]


def quote_paths(matches, schedules, raw):
    targets = defaultdict(set)
    windows = []
    for row, event in matches:
        parent, credited = event['symbol'], event['credited_symbol']
        sessions = [day for day in schedules[row['signal']] if day >= event['ex_date']]
        for day in sessions:
            targets[day].update((parent, credited))
        windows.append((row, event, sessions))
    archived = json.loads((SOURCE / 'evidence.json').read_text())['receipts']
    assert targets.keys() <= archived.keys()
    observations, receipts = load_cta(raw, targets, archived)
    if observations.keys() != targets.keys():
        raise ValueError('Неполный набор дневных файлов CTA')
    daily, paths = [], []
    for row, event, sessions in windows:
        parent, credited = event['symbol'], event['credited_symbol']
        paired = 0
        for day in sessions:
            parent_venue, parent_price = observations[day].get(parent, (None, None))
            credited_venue, credited_price = observations[day].get(credited, (None, None))
            paired += parent_price is not None and credited_price is not None
            daily.append({
                'signal': row['signal'], 'session': day, 'parent_symbol': parent,
                'parent_cta_market': parent_venue, 'parent_cta_close_usd': parent_price,
                'credited_symbol': credited, 'credited_cta_market': credited_venue,
                'credited_cta_close_usd': credited_price,
            })
        paths.append({
            'signal': row['signal'], **event, 'interval_edge': row['interval_edge'],
            'pre_signal_candidate': row['pre_signal_candidate'],
            'ratio': str(Fraction(int(event['ratio_numerator']), int(event['ratio_denominator']))),
            'quote_sessions_required': len(sessions), 'quote_sessions_with_both': paired,
        })
    return paths, daily, receipts


def audit(notice_raw, cta_raw):
    notices, counts, dated = exchange_notices(notice_raw)
    _, months, rosters = frozen_rosters(ROOT)
    schedules, _ = reference.schedules_from_calendar(months)
    groups = reference.groups_for_signals(ROOT, months, rosters)
    _, lookups, _ = reference.dated_assignments(ROOT, rosters, schedules)
    hits = signal_notices(notices, schedules, lookups, groups)
    cash = cash_dates(notices)
    matches, archive_receipts = released_terms(hits)
    paths, daily, cta_receipts = quote_paths(matches, schedules, cta_raw)
    evidence = {
        'historical_notice_rows_by_query': counts,
        'historical_notice_rows_with_queried_date_by_query': dated,
        'historical_notice_unique_rows': len(notices),
        'cancelled_notice_rows': sum(row['is_cancelled'] for row in notices),
        'notice_signal_rows': len(hits),
        'notice_issue_dates': len({(row['security_id'], row['ex_date']) for row in hits}),
        'issuer_verified_events_outside_prior_corporate_action_audit': len({
            (row['security_id'], row['ex_date']) for row in paths}),
        'issuer_verified_events_with_yahoo_split_flag': len({
            (row['security_id'], row['ex_date']) for row in paths if 'splits' in row['yahoo_archive_flag'].split('|')}),
        'issuer_verified_event_signal_rows': len(paths),
        'issuer_verified_event_pre_signal_candidate_rows': sum(row['pre_signal_candidate'] for row in paths),
        'issuer_verified_notice_intervals_with_all_marks': sum(
            row['quote_sessions_required'] == row['quote_sessions_with_both'] for row in paths),
        'cash_dividend_checks': len(cash),
        'cash_provider_dates_matching_standard_settlement': sum(row['provider_matches_standard'] for row in cash),
        'cash_issuer_dates_present_and_different_from_standard': sum(
            bool(row['issuer_ex_date']) and
            row['issuer_ex_date'] != row['standard_first_order_settling_after_record'] for row in cash),
        'cash_rows_matching_published_nyse_exception_by_symbol_and_record': sum(
            row['published_nyse_exception_matches_record'] for row in cash),
        'cash_credits_verified': 0,
        'strategy_outcomes_read': False,
        'yahoo_archive_receipts': archive_receipts,
        'cta_session_receipts': cta_receipts,
    }
    return {
        'active_on_roster.csv': csv_text(hits),
        'issuer_terms_by_signal.csv': csv_text(paths),
        'new_action_daily_marks.csv': csv_text(daily),
        'cash_dates.csv': csv_text(cash),
        'evidence.json': json.dumps(evidence, ensure_ascii=False, indent=2) + '\n',
    }, evidence


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--notices', type=Path, required=True)
    parser.add_argument('--cta', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    outputs, evidence = audit(args.notices, args.cta)
    for name, value in outputs.items():
        path = HERE / name
        if args.check:
            if path.read_text() != value:
                raise ValueError(f'Не воспроизведен файл {path}')
        else:
            path.write_text(value)
    print({key: value for key, value in evidence.items() if not key.endswith('_receipts')})


if __name__ == '__main__':
    main()
