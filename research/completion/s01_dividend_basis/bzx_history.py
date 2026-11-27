"""Первичный архив корпоративных событий BZX на календаре S01."""

from argparse import ArgumentParser
from collections import defaultdict
import csv
from fractions import Fraction
import gzip
from hashlib import sha256
import json
from pathlib import Path

from research.completion.s01_48_source_admission import audit as source
from research.completion.s01_dividend_basis import audit as basis


ARCHIVE_END = '2026-01-30'
PREFIX = 'bzx_equities_'
CBOE = 'CUSIP.12503M108'


def read_reports(raw, kind, days, columns, receipts):
    for day in sorted(days):
        name = f"{PREFIX}{kind}_rpt_{day.replace('-', '')}.txt"
        payload = (raw / name).read_bytes()
        metadata, labels, *physical = payload.decode('utf-8-sig').splitlines()
        # В старом corporate_action поле Notes иногда продолжается на новой строке.
        records = [line for line in physical if '|' in line]
        expected = f'Environment=PROD|Report Date={day}|Record Count={len(records) + 2}'
        assert metadata == expected, name
        fields = labels.split('|')
        indices = [fields.index(column) for column in columns]
        receipts.append({'report': kind, 'date': day, 'file': name, 'bytes': len(payload),
                         'sha256': sha256(payload).hexdigest(), 'records': len(records),
                         'continued_note_lines': len(physical) - len(records)})
        for line in records:
            cells = line.split('|')
            assert len(cells) >= len(fields), name
            yield day, tuple(cells[index].strip() for index in indices)


def dated_scopes(schedules, groups, assignments):
    boundaries = defaultdict(set)
    symbols = set()
    for signal, days in schedules.items():
        for day in (days[0], days[-1]):
            group = groups[signal]['pre_signal']
            boundaries[day].update((issue, symbol) for issue, (symbol, _) in assignments[signal, day].items()
                                   if issue in group)
        for day in days:
            symbols.update(symbol for issue, (symbol, _) in assignments[signal, day].items()
                           if issue in groups[signal]['pre_signal'])
    return boundaries, symbols


def audit(raw):
    _, months, rosters = source.panel.monthly_paths.frozen_rosters(basis.ROOT)
    schedules, _ = source.schedules_from_calendar(months)
    groups = source.groups_for_signals(basis.ROOT, months, rosters)
    _, assignments, _ = source.dated_assignments(basis.ROOT, rosters, schedules)
    boundaries, symbols = dated_scopes(schedules, groups, assignments)
    needed = {day for days in schedules.values() for day in days}
    days = {day for day in needed if day <= ARCHIVE_END}
    edges = set(boundaries) & days
    receipts = []
    listings = []
    for day, (ticker, cusip, name, kind, test) in read_reports(
        raw, 'listed_security', edges, ('Symbol', 'CUSIP', 'Issue Name', 'Issue Type', 'Test Symbol'), receipts
    ):
        if ticker in symbols:
            assert (ticker, name, kind, test) == ('CBOE', 'Cboe Global Markets, Inc.', 'Primary Equity', 'N')
            assert cusip in ('', CBOE.removeprefix('CUSIP.'))
            listings.append({'date': day, 'ticker': ticker, 'dated_cusip_if_published': cusip,
                             'in_dated_pre_signal_scope': (CBOE, ticker) in boundaries[day]})
    assert {row['date'] for row in listings} == edges and len(listings) == len(edges)

    terms = defaultdict(set)
    reports = defaultdict(list)
    for day, (ticker, cusip, name, kind, currency, action, action_id, status, ex_day, record, pay, amount) in read_reports(
        raw, 'distribution', days,
        ('Symbol', 'CUSIP', 'Issue Name', 'Issue Type', 'Currency', 'Corporate Action Type', 'Corporate Action ID',
         'Corporate Action Status', 'Ex-Date', 'Record Date', 'Payment Date', 'Cash Amount'), receipts
    ):
        if ticker in symbols:
            assert (ticker, name, kind, currency, action) == (
                'CBOE', 'Cboe Global Markets, Inc.', 'Primary Equity', 'USD', 'Cash Dividend')
            assert cusip in ('', CBOE.removeprefix('CUSIP.'))
            assert status in ('Added', 'Updated', 'Unchanged') and Fraction(amount) > 0
            terms[action_id].add((ex_day, record, pay, Fraction(amount)))
            reports[action_id].append((day, status))
    corporate = [(day, row) for day, row in read_reports(
        raw, 'corporate_action', days, ('Symbol', 'Corporate Action ID', 'Corporate Action Type'), receipts
    ) if row[0] in symbols]
    assert not corporate, corporate

    with gzip.open(basis.HERE / 'cash_terms.csv.gz', 'rt', newline='') as fp:
        yahoo = {r['provider_ex_date']: r for r in csv.DictReader(fp) if r['security_id'] == CBOE}
    supplemental = {r['bzx_ex_date']: r for r in basis.csv_rows(basis.HERE / 'unflagged_cash_terms.csv')}
    rows = []
    for action_id, variants in sorted(terms.items()):
        (ex_day, record, pay, amount), = variants
        assert ex_day in days
        sightings = reports[action_id]
        assert len(sightings) == len({day for day, _ in sightings})
        assert ex_day in {day for day, _ in sightings}
        present = [signal for signal, sessions in schedules.items() if ex_day in sessions and
                   CBOE in groups[signal]['pre_signal'] and assignments[signal, ex_day].get(CBOE, (None,))[0] == 'CBOE']
        if ex_day in yahoo:
            data = yahoo[ex_day]
            assert (record, pay, amount) == (
                data['record_date'], data['scheduled_pay_date'], Fraction(data['source_amount_in_event_basis_usd']))
            source_flag = 'matched_archived_yahoo_flag'
        else:
            data = supplemental[ex_day]
            assert (record, pay, amount, action_id) == (
                data['issuer_record_date'], data['scheduled_pay_date'], Fraction(data['issuer_gross_usd']),
                data['bzx_action_id'])
            source_flag = 'recovered_outside_archived_yahoo_flags'
        rows.append({'security_id': CBOE, 'bzx_action_id': action_id, 'ex_date': ex_day,
                     'record_date': record, 'scheduled_pay_date': pay, 'gross_usd': basis.exact_amount(amount),
                     'first_report': sightings[0][0], 'first_report_status': sightings[0][1],
                     'last_report': sightings[-1][0], 'reports': len(sightings),
                     'pre_signal_windows': '|'.join(present), 'comparison': source_flag})
    rows.sort(key=lambda row: row['ex_date'])
    assert {r['ex_date'] for r in rows} == yahoo.keys() | supplemental.keys()
    return rows, listings, receipts, {
        'archive_end': ARCHIVE_END, 'required_sessions': len(needed), 'event_report_sessions': len(days),
        'required_history_dates_outside_archive': sorted(needed - days),
        'required_boundaries': len(boundaries), 'listed_security_reports': len(edges),
        'boundary_listings_with_published_cusip': sum(bool(row['dated_cusip_if_published']) for row in listings),
        'boundary_listings_in_dated_pre_signal_scope': sum(row['in_dated_pre_signal_scope'] for row in listings),
        'matched_issue_ids': [CBOE], 'cash_distributions': len(rows),
        'cash_distributions_outside_archived_yahoo_flags': len(supplemental),
        'other_corporate_action_rows_matching_pre_signal_symbols': len(corporate),
        'verified_account_credit_rows': 0, 'portfolio_outcomes_read': False,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--raw', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    rows, listings, receipts, overview = audit(args.raw)
    outputs = {
        'bzx_cash_history.csv': basis.csv_text(rows).encode(),
        'bzx_boundary_listings.csv': basis.csv_text(listings).encode(),
        'bzx_history_receipts.csv.gz': gzip.compress(basis.csv_text(receipts).encode(), mtime=0),
        'bzx_history_evidence.json': (json.dumps(overview, ensure_ascii=False, indent=2) + '\n').encode(),
    }
    for name, payload in outputs.items():
        path = basis.HERE / name
        if args.check:
            if path.read_bytes() != payload:
                raise ValueError(f'Не воспроизведен файл {path}')
        else:
            path.write_bytes(payload)
    print(overview)


if __name__ == '__main__':
    main()
