"""Дневные отметки и исчезновения выпусков в исходных составах S01."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
import csv
from datetime import date
from decimal import Decimal, ROUND_CEILING
from hashlib import sha256
from io import StringIO
from inspect import getfile
import json
from pathlib import Path

import pandas as pd

from research.completion.s01_identity_continuity.audit import resolve
from tools.data_foundation.m02_reserved_roster import coverage
from tools.data_foundation.sources_cta_summary import parse_summary


HERE = Path(__file__).resolve().parent
PLAN = json.loads((HERE / 'protocol.json').read_text())
LATE_CONDITIONAL = 'research/completion/m02_reserved_late_supplement/metadata_candidates.parquet'


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def csv_text(rows):
    output = StringIO()
    writer = csv.DictWriter(output, fieldnames=list(rows[0]), lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue()


def frozen_rosters(root):
    for path, expected in PLAN['frozen_inputs_sha256'].items():
        assert digest(root / path) == expected, path
    assert Path(getfile(parse_summary)).resolve() == (root / 'tools/data_foundation/sources_cta_summary.py').resolve()
    freeze = json.loads((root / 'research/completion/m06_freeze/protocol.json').read_text())['reserved']
    with (root / 'research/completion/m06_reserved_release_review/by_month.csv').open(newline='') as stream:
        months = {row['signal_date']: row for row in csv.DictReader(stream)}
    assert len(months) == freeze['scheduled_signals'] and list(months) == sorted(months)
    assert not freeze['admission'] and freeze['selected_candidate'] is None
    s02 = pd.read_parquet(root / 'research/data_foundation/s02/admissions.parquet',
                          columns=['signal_date', 'signal_at_utc', 'security_id', 'ticker',
                                   'ticker_known_at_utc', 'cusip_known_at_utc'])
    s02 = s02.assign(signal_date=s02.signal_date.astype(str))
    sample = s02.loc[s02.signal_date.isin(months)]
    assert not sample.duplicated(['signal_date', 'security_id']).any()
    assert sample.ticker_known_at_utc.le(sample.signal_at_utc).all()
    assert sample.cusip_known_at_utc.le(sample.signal_at_utc).all()
    rosters = {signal: group.set_index('security_id').ticker.to_dict()
               for signal, group in sample.groupby('signal_date', sort=True)}
    for day, roster in rosters.items():
        assert len(roster) == int(months[day]['dated_s02_issues'])
        assert all(isinstance(ticker, str) and ticker for ticker in roster.values())
    return freeze, months, rosters


def departures(rosters):
    appearances = defaultdict(list)
    for signal, roster in rosters.items():
        for security in roster:
            appearances[security].append(signal)
    rows = []
    dates = list(rosters)
    for old, new in zip(dates, dates[1:]):
        for security in sorted(rosters[old].keys() - rosters[new].keys()):
            present_again = next((day for day in appearances[security] if day > new), None)
            rows.append({'signal': old, 'next_signal': new, 'security_id': security,
                         'ticker': rosters[old][security], 'first_signal_reappeared': present_again})
    return rows


def load_cta(raw, targets, archived):
    marks, receipts = {}, {}
    for day, symbols in sorted(targets.items()):
        path = raw / f"CTA.Summary.EODSUM.{day.replace('-', '')}.csv"
        receipt_path = raw / f'{day}.json'
        if not path.is_file() or not receipt_path.is_file():
            continue
        body = path.read_bytes()
        receipt = {'file': path.name, 'bytes': len(body), 'sha256': sha256(body).hexdigest()}
        assert receipt == json.loads(receipt_path.read_text()), day
        if day in archived:
            assert all(value == archived[day][key] for key, value in receipt.items()), day
        parsed, _, _, _ = parse_summary(body, symbols, date.fromisoformat(day))
        marks[day] = {r['source_symbol']: (r['cta_primary_listing_market'], r['cta_primary_close_usd'])
                      for r in parsed if r['cta_primary_close_usd'] is not None}
        receipts[day] = receipt
    return marks, receipts


def path_counts(sessions, assignments, marks):
    seen, venues = set(), set()
    for day, (ticker, expected) in zip(sessions, assignments, strict=True):
        actual, price = marks.get(day, {}).get(ticker, (None, None))
        if price is not None and (expected is None or expected == actual):
            seen.add(day)
            venues.add(actual)
    full = len(seen) == len(sessions)
    return len(seen), sessions[0] in seen, sessions[-1] in seen, len(venues), full


def lookup_marks(events, marks, rosters, absent, schedules):
    rows = []
    for event in events:
        signal, security = event['signal'], event['security_id']
        assert (signal, security) in absent
        assert rosters[signal][security] == event['ticker']
        entry, end = schedules[signal][0], schedules[signal][-1]
        assert entry < event['effective'] <= end
        assert event['announced'] < signal <= event['completion_published']
        successor = event.get('successor')
        successor_id = event.get('successor_security_id')
        if successor_id:
            assert rosters[signal][successor_id] == successor
        ratio = Decimal(event['successor_ratio'])
        total = 100 * ratio
        whole = int(total)
        fraction = total - whole
        fixed = Decimal(event['fixed_cash_per_share_usd']) * 100
        rate = event.get('fractional_cash_price_usd')
        due = None if fraction and rate is None else fixed + fraction * Decimal(rate or '0')
        rows.append({
            'ticker': event['ticker'],
            'security_id': security,
            'signal': signal,
            'entry': entry,
            'end': end,
            'entry_predecessor_cta_usd': marks.get(entry, {}).get(event['ticker'], (None, None))[1],
            'end_predecessor_cta_usd': marks.get(end, {}).get(event['ticker'], (None, None))[1],
            'end_successor_cta_usd': marks.get(end, {}).get(successor, (None, None))[1],
            'original_shares_example': 100,
            'whole_successor_shares_due': whole,
            'fractional_successor_shares_redeemable': str(fraction),
            'gross_fixed_cash_due_usd': str(fixed.quantize(Decimal('0.01'))),
            'gross_total_cash_due_usd': str(due.quantize(Decimal('0.01'), rounding=ROUND_CEILING))
            if due is not None else None,
            'available_cash_date': None,
            'available_shares_date': None,
        })
    return rows


def conditional_ids(root, signal, roster, end):
    if signal < '2024-01-01':
        known = coverage(signal)
        assert known.holder_exit_session.astype(str).eq(end).all(), signal
    else:
        data = pd.read_parquet(root / LATE_CONDITIONAL,
                               filters=[('signal_date', '==', signal)],
                               columns=['security_id', 'ticker', 'joint_cfo_and_next_mark'])
        known = data.set_index('security_id', verify_integrity=True).rename(
            columns={'joint_cfo_and_next_mark': 'joint_candidate'})
    assert known.ticker.to_dict() == roster, signal
    return set(known.index[known.joint_candidate])


def audit(root, raw, calendar_path, listings_path):
    assert digest(calendar_path) == PLAN['calendar_evidence_sha256']
    assert digest(listings_path) == PLAN['listing_evidence_sha256']
    archived = json.loads(calendar_path.read_text())['raw_cta_receipts']
    listings = json.loads(listings_path.read_text())
    events = json.loads((HERE / 'corporate_events.json').read_text())
    freeze, months, rosters = frozen_rosters(root)
    departure_rows = departures(rosters)
    absent = {(row['signal'], row['security_id']) for row in departure_rows}
    next_month = dict(zip(months, list(months)[1:]))
    schedules = {key: meta['sessions'] for key, meta in PLAN['sessions_by_signal'].items()}

    targets = defaultdict(set)
    assignments = {}
    for signal, sessions in schedules.items():
        assert sessions == sorted(set(sessions))
        assert sessions[0] == months[signal]['scheduled_trade_date']
        assert sessions[-1] == months[next_month[signal]]['scheduled_trade_date']
        roster = rosters[signal]
        unique = Counter(roster.values())
        for day in sessions:
            chosen = {}
            for security, ticker in roster.items():
                if unique[ticker] != 1:
                    continue
                symbol, mic = resolve(listings[security], day, signal) if security in listings else (ticker, None)
                chosen[security] = (symbol, {'XNYS': 'NYSE', 'XNAS': 'NASDAQ'}.get(mic))
            used = Counter(symbol for symbol, _ in chosen.values())
            assignments[signal, day] = {key: pair for key, pair in chosen.items() if used[pair[0]] == 1}
            targets[day].update(ticker for ticker, count in unique.items() if count == 1)
            targets[day].update(symbol for symbol, _ in assignments[signal, day].values())

    for event in events:
        if event.get('successor'):
            targets[schedules[event['signal']][-1]].add(event['successor'])

    marks, receipts = load_cta(raw, targets, archived)
    by_issue, summaries = [], []
    for signal, sessions in schedules.items():
        roster = rosters[signal]
        conditional = conditional_ids(root, signal, roster, sessions[-1])
        assert len(conditional) == int(months[signal]['conditional_cfo_and_next_mark']), signal
        files_read = sum(day in marks for day in sessions)
        raw_available = files_read == len(sessions)
        literal_symbols = Counter(roster.values())
        rows = []
        for security, ticker in sorted(roster.items()):
            dated = [assignments[signal, day].get(security, (None, None)) for day in sessions]
            count, entry, end, venues, full = path_counts(sessions, dated, marks)
            literal = ticker if literal_symbols[ticker] == 1 else None
            original, _, _, original_venues, original_full = path_counts(
                sessions, [(literal, None)] * len(sessions), marks)
            rows.append({
                'signal': signal, 'security_id': security, 'ticker': ticker,
                'conditional_candidate': security in conditional,
                'sessions_required': len(sessions), 'cta_files_read': files_read,
                'literal_cta_observed_days': original, 'dated_cta_observed_days': count,
                'cta_entry_mark': entry if sessions[0] in marks else None,
                'cta_end_mark': end if sessions[-1] in marks else None,
                'cta_one_venue_full_literal': (original_full and original_venues == 1) if raw_available else None,
                'cta_one_venue_full_dated': (full and venues == 1) if raw_available else None,
            })
        by_issue.extend(rows)
        for name, group in [('S02', rows), ('conditional', [row for row in rows if row['conditional_candidate']])]:
            def count_field(field):
                return sum(row[field] is True for row in group)
            boundaries_present = sessions[0] in marks and sessions[-1] in marks
            pairs = sum(row['cta_entry_mark'] and row['cta_end_mark'] for row in group) if boundaries_present else None
            summaries.append({
                'signal': signal, 'entry': sessions[0], 'end': sessions[-1], 'scope': name,
                'issues': len(group), 'sessions_required': len(sessions), 'cta_files_read': files_read,
                'cta_entry_marks': count_field('cta_entry_mark') if sessions[0] in marks else None,
                'cta_end_marks': count_field('cta_end_mark') if sessions[-1] in marks else None,
                'cta_two_boundary_marks': pairs,
                'cta_full_literal_one_venue': count_field('cta_one_venue_full_literal') if raw_available else None,
                'cta_full_dated_one_venue': count_field('cta_one_venue_full_dated') if raw_available else None,
                'absent_from_next_s02': sum((signal, row['security_id']) in absent for row in group),
            })

    facts = {
        'calendar_signals': len(months), 'adjacent_transitions': len(months) - 1,
        'transitions_with_departures': len({r['signal'] for r in departure_rows}),
        'departures': len(departure_rows),
        'distinct_departed_issues': len({r['security_id'] for r in departure_rows}),
        'departures_with_reappearance': sum(r['first_signal_reappeared'] is not None for r in departure_rows),
        'audit_intervals': len(schedules), 'cta_files_required': len(targets), 'cta_files_read': len(marks),
        'missing_cta_files': sorted(targets.keys() - marks.keys()),
        'strict_months_in_frozen_release': sum(int(r['strict_execution_cash_paths']) > 0 for r in months.values()),
        'minimum_common_completed_months': freeze['minimum_common_completed_months'],
        'minimum_primary_width': freeze['minimum_primary_width'],
        'selected_candidate': freeze['selected_candidate'],
        'corporate_event_witnesses': lookup_marks(events, marks, rosters, absent, schedules),
        'receipts': receipts,
    }
    return {'evidence.json': json.dumps(facts, indent=2) + '\n',
            'by_month.csv': csv_text(summaries), 'by_issue.csv': csv_text(by_issue),
            'departures.csv': csv_text(departure_rows)}


def main():
    parser = ArgumentParser(description=__doc__)
    for param in ('root', 'raw', 'calendar', 'listings'):
        parser.add_argument(f'--{param}', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    for name, body in audit(args.root, args.raw, args.calendar, args.listings).items():
        path = HERE / name
        if args.check:
            if path.read_text() != body:
                raise SystemExit(f'Артефакт отличается: {path}')
        else:
            path.write_text(body)


if __name__ == '__main__':
    main()
