"""24 последовательных интервала S01, проверка только дневной оценки."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from hashlib import sha256
from io import StringIO
from itertools import pairwise
import json
from pathlib import Path

import pandas as pd

from research.completion.s01_identity_continuity.audit import resolve
from research.completion.s01_monthly_paths import audit as monthly_paths
from tools.data_foundation import m02_reserved_cfo_crosscheck as cfo
from tools.data_foundation import m02_reserved_join as joint
from tools.data_foundation.sources_cta_summary import parse_summary


HERE = Path(__file__).resolve().parent
PLAN = json.loads((HERE / 'protocol.json').read_text())


def verify(path, label):
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != PLAN['prior_reference_sha256'][label]:
        raise ValueError(f'Файл отличается от исходной ревизии: {path}')
    return json.loads(raw)


def admission_groups(root):
    _, payload, _ = cfo.run(cfo.SOURCES)
    accounts = pd.read_csv(StringIO(payload), dtype=str, usecols=[*joint.KEY, 'status'])
    fields = ['signal_nominal_and_window', 'potential_next_mark']
    anchors = pd.read_parquet(joint.ANCHORS, columns=[*joint.KEY, *fields])
    left = accounts.set_index(joint.KEY, verify_integrity=True)
    right = anchors.set_index(joint.KEY, verify_integrity=True)
    assert set(left.index) == set(right.index)
    archive_key = ['signal_date', 'security_id']
    archive_path = root / 'research/completion/m02_reserved_quotes/execution_coverage.parquet'
    archive = pd.read_parquet(archive_path,
                              filters=[('signal_date', '>=', '2022-01-01'), ('signal_date', '<', '2024-01-01')],
                              columns=[*archive_key, 'raw_holder_path_complete']).set_index(
                                  archive_key, verify_integrity=True)
    assert set(archive.index) == set(left.index)
    joined = left.join(right, validate='one_to_one').join(archive, validate='one_to_one')
    assert joined[[*fields, 'raw_holder_path_complete']].notna().all().all()
    assert (joined.potential_next_mark <= joined.signal_nominal_and_window).all()
    groups = {}
    for day, group in joined.groupby(level='signal_date', sort=True):
        exact = group.droplevel('signal_date')
        known_cfo = exact.status.eq('observed_asof_in_saved_snapshot')
        groups[day] = {
            'all_ids': set(exact.index),
            'vendor_daily': set(exact.index[exact.raw_holder_path_complete]),
            'pre_signal': set(exact.index[known_cfo & exact.signal_nominal_and_window]),
            'next_quote_diagnostic': set(exact.index[known_cfo & exact.potential_next_mark]),
        }
    return groups


def membership_snapshot(root, rosters):
    columns = ['signal_date', 'security_id', 'membership_accession', 'ticker_evidence_accession',
               'admission_pass']
    evidence = pd.read_parquet(root / 'research/data_foundation/s02/admissions.parquet', columns=columns)
    evidence = evidence.assign(signal_date=evidence.signal_date.astype(str))
    evidence = evidence.loc[evidence.signal_date.isin(rosters)]
    by_date = {day: group.set_index('security_id', verify_integrity=True)
               for day, group in evidence.groupby('signal_date', sort=True)}
    one_filing = {}
    for day, group in by_date.items():
        assert set(group.index) == rosters[day].keys()
        accession, = group.membership_accession.unique()
        one_filing[day] = accession

    rows, total, same_filing_pairs = [], 0, 0
    facts = json.loads((HERE / 'membership_evidence.json').read_text())
    corporate = facts['corporate_events']
    for old, later in pairwise(rosters):
        dropped = rosters[old].keys() - rosters[later].keys()
        total += len(dropped)
        if one_filing[old] != one_filing[later]:
            continue
        same_filing_pairs += 1
        for security in sorted(dropped):
            ticker = rosters[old][security]
            event = corporate.get(ticker)
            if event:
                assert old < event['effective'] <= later, (ticker, old, later)
            rows.append({'signal': old, 'next_signal': later, 'security_id': security,
                         'ticker': ticker, 'same_membership_accession': one_filing[old],
                         'old_ticker_evidence_accession': by_date[old].at[security, 'ticker_evidence_accession'],
                         'documented_corporate_effective_date': event['effective'] if event else None})
    assert corporate.keys() == {r['ticker'] for r in rows if r['documented_corporate_effective_date']}
    fiserv = facts['fiserv']
    assert any(row['security_id'] == fiserv['security_id']
               and row['signal'] == fiserv['s02_last_present_signal']
               and row['next_signal'] == fiserv['s02_first_absent_signal']
               and row['same_membership_accession'] == fiserv['same_membership_accession'] for row in rows)
    first_absence = fiserv['s02_first_absent_signal']
    source_file = root / 'research/stages/s02/final/admission_dispositions_2000_2025.csv'
    disposition = pd.read_csv(source_file, dtype={'signal_date': str})
    base_admitted = disposition.loc[
        disposition.signal_date.eq(first_absence)
        & disposition.status.eq('admitted_dated_disclosed_cohort'), 'admitted'].item()
    final_rows = by_date[first_absence]
    assert final_rows.admission_pass.eq('s02_final').all()
    assert base_admitted == len(final_rows) and fiserv['security_id'] not in final_rows.index
    return {'adjacent_pairs_same_sec_membership_filing': same_filing_pairs,
            'departures_on_all_47_adjacent_pairs': total,
            'departures_when_membership_filing_unchanged': len(rows),
            'same_filing_departures_with_documented_merger': len(corporate),
            'fiserv_first_absent_signal': first_absence,
            'fiserv_first_absent_signal_base_admissions': int(base_admitted),
            'fiserv_first_absent_signal_rows_from_base_in_final': len(final_rows),
            'base_admission_dispositions_sha256': sha256(source_file.read_bytes()).hexdigest()}, rows


def assignments(rosters, schedules, listings):
    targets = defaultdict(set)
    lookups = {}
    for signal, sessions in schedules.items():
        roster = rosters[signal]
        unique = Counter(roster.values())
        for day in sessions:
            resolved = {}
            for security, ticker in roster.items():
                if unique[ticker] != 1:
                    continue
                symbol, mic = resolve(listings[security], day, signal) if security in listings else (ticker, None)
                resolved[security] = symbol, {'XNYS': 'NYSE', 'XNAS': 'NASDAQ'}.get(mic)
            used = Counter(symbol for symbol, _ in resolved.values())
            lookups[signal, day] = {key: pair for key, pair in resolved.items() if used[pair[0]] == 1}
            targets[day].update(symbol for symbol, _ in lookups[signal, day].values())
    return targets, lookups


def mark_records(signal, sessions, keys, marks, lookups):
    records = {}
    for security in keys:
        route = [lookups[signal, day].get(security, (None, None)) for day in sessions]
        records[security] = monthly_paths.path_counts(sessions, route, marks)
    return records


def by_signal(signal, sessions, scope, records, marks, vendor):
    files_read = sum(day in marks for day in sessions)
    both_dates_available = sessions[0] in marks and sessions[-1] in marks
    all_dates_available = files_read == len(sessions)
    complete = {security for security, (_, _, _, venues, full) in records.items() if full and venues == 1}
    pair = {security for security, (_, entry, end, _, _) in records.items() if entry and end}
    return {
        'signal': signal, 'entry': sessions[0], 'end': sessions[-1], 'scope': scope, 'issues': len(records),
        'sessions_required': len(sessions), 'cta_files_read': files_read,
        'entry_mark_count': sum(item[1] for item in records.values()) if sessions[0] in marks else None,
        'end_mark_count': sum(item[2] for item in records.values()) if sessions[-1] in marks else None,
        'two_boundary_marks': len(pair) if both_dates_available else None,
        'full_daily_same_venue': len(complete) if all_dates_available else None,
        'cta_upper_bound_with_unread_sessions': sum(
            count == files_read and venues <= 1 for count, _, _, venues, _ in records.values()),
        'vendor_full_daily': len(vendor & records.keys()),
        'vendor_full_daily_with_two_cta_boundaries': len(vendor & pair) if both_dates_available else None,
    }, complete


def recover_padded_venue(raw, targets, marks, receipts):
    day = '2023-06-05'
    if day not in receipts:
        return None
    source = receipts[day]
    body = (raw / source['file']).read_bytes()
    assert len(body) == source['bytes'] and sha256(body).hexdigest() == source['sha256']
    lines = body.splitlines(keepends=True)
    header = lines[1].strip().split(b',')
    venue = header.index(b'primaryListingMarketPartiId')
    symbol_col = header.index(b'Symbol')
    symbols = {ticker.encode('ascii') for ticker in targets[day]}
    changed = 0
    for index, line in enumerate(lines[2:], start=2):
        if not line.startswith(b'ConsolidatedEODSummary,'):
            continue
        fields = line.split(b',')
        if fields[symbol_col].strip() not in symbols:
            continue
        assert len(fields) == len(header) and venue < len(fields) - 1
        clean = fields[venue].strip(b' ')
        if clean != fields[venue]:
            fields[venue] = clean
            lines[index] = b','.join(fields)
            changed += 1
    assert changed > 0
    normalized = b''.join(lines)
    rows, _, _, _ = parse_summary(normalized, targets[day], date.fromisoformat(day))
    fresh = {r['source_symbol']: (r['cta_primary_listing_market'], r['cta_primary_close_usd'])
             for r in rows if r['cta_primary_close_usd'] is not None}
    before = marks[day]
    assert all(fresh[key] == price for key, price in before.items())
    marks[day] = fresh
    return {
        'session': day, 'input': source, 'normalized_sha256': sha256(normalized).hexdigest(),
        'modified_reference_fields': changed,
        'operation': 'Trim ASCII spaces from the primary venue field only in consolidated rows for requested symbols.',
        'primary_marks_before': len(before), 'primary_marks_after': len(fresh),
    }


def tax_basis_example(event):
    reference = event['retrospective_tax_basis_example']
    units_per_parent = Decimal(event['shares_per_100_eligible_parent']) / 100
    parent_value = Decimal(reference['parent_reference_usd'])
    child_value = units_per_parent * Decimal(reference['child_reference_usd'])
    share_percent = Decimal(reference['child_basis_percent'])
    assert (100 * child_value / (parent_value + child_value)).quantize(
        share_percent, rounding=ROUND_HALF_UP) == share_percent
    cost_basis = Decimal('10000.00')
    child_basis = (cost_basis * share_percent / 100).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    return {'original_usd': str(cost_basis), 'parent_usd': str(cost_basis - child_basis),
            'child_usd': str(child_basis)}


def audit(root, raw, calendar, listings_path, earlier_protocol, frozen_receipts=None):
    assert monthly_paths.PLAN == verify(earlier_protocol, 'monthly_path_protocol')
    archive = verify(calendar, 'calendar_evidence')
    listings = verify(listings_path, 'listing_evidence')
    freeze, months, rosters = monthly_paths.frozen_rosters(root)
    ordered = list(months)
    schedules = {day: interval['sessions'] for day, interval in PLAN['sessions_by_signal'].items()}
    assert list(schedules) == [signal for signal in ordered if signal < '2024-01-01']
    assert len(schedules) == freeze['minimum_common_completed_months']
    for signal, sessions in schedules.items():
        assert sessions == sorted(set(sessions))
        assert sessions[0] == months[signal]['scheduled_trade_date']
        assert sessions[-1] == months[ordered[ordered.index(signal) + 1]]['scheduled_trade_date']

    groups = admission_groups(root)
    targets, lookups = assignments(rosters, schedules, listings)
    evidence_events = {(row['signal'], row['security_id']): row
                       for row in json.loads((HERE / 'basis_events.json').read_text())}
    for event in evidence_events.values():
        targets[event['signal']].add(event['ticker'])
    selected = targets
    if frozen_receipts is not None:
        assert frozen_receipts.keys() <= targets.keys()
        selected = {day: targets[day] for day in frozen_receipts}
    marks, receipts = monthly_paths.load_cta(raw, selected, archive['raw_cta_receipts'])
    if frozen_receipts is not None and receipts != frozen_receipts:
        raise ValueError('Квитанции для опубликованного среза не воспроизвелись')
    adjustment = recover_padded_venue(raw, targets, marks, receipts)
    by_month, observed_full, next_quote_exclusions = [], [], []
    scopes = ('s02', 'pre_signal', 'next_quote_diagnostic')
    for signal, sessions in schedules.items():
        reference = months[signal]
        dated = groups[signal]
        assert dated['all_ids'] == rosters[signal].keys()
        assert len(dated['pre_signal']) == int(reference['conditional_cfo_and_nominal_signal'])
        assert len(dated['next_quote_diagnostic']) == int(reference['conditional_cfo_and_next_mark'])
        next_quote_exclusions.extend(
            {'signal': signal, 'security_id': security, 'ticker': rosters[signal][security],
             'next_scheduled_session': sessions[0], 'vendor_full_daily': security in dated['vendor_daily']}
            for security in sorted(dated['pre_signal'] - dated['next_quote_diagnostic'])
        )
        membership = dict(zip(scopes, (dated['all_ids'], dated['pre_signal'], dated['next_quote_diagnostic']), strict=True))
        records = mark_records(signal, sessions, dated['all_ids'], marks, lookups)
        for scope, members in membership.items():
            subset = {key: records[key] for key in members}
            line, complete = by_signal(signal, sessions, scope, subset, marks, dated['vendor_daily'])
            by_month.append(line)
            if scope == 'pre_signal':
                observed_full.extend({'signal': signal, 'security_id': security, 'ticker': rosters[signal][security]}
                                     for security in sorted(complete))

    group_counts = {}
    width = freeze['minimum_primary_width']
    for scope in scopes:
        subset = [row for row in by_month if row['scope'] == scope]
        full = [row['full_daily_same_venue'] for row in subset if row['full_daily_same_venue'] is not None]
        vendor = [row['vendor_full_daily'] for row in subset]
        paired = [row['vendor_full_daily_with_two_cta_boundaries'] for row in subset
                  if row['vendor_full_daily_with_two_cta_boundaries'] is not None]
        group_counts[scope] = {
            'intervals_with_all_files': len(full),
            'intervals_observed_complete_at_least_width': sum(count >= width for count in full),
            'full_path_range': [min(full), max(full)] if full else None,
            'verified_full_paths_in_read_intervals': sum(full),
            'intervals_ruled_out_by_observed_cta_prices': sum(
                row['cta_upper_bound_with_unread_sessions'] < width for row in subset),

            'vendor_full_path_range': [min(vendor), max(vendor)],
            'intervals_vendor_and_two_cta_marks_at_least_width': sum(count >= width for count in paired),
            'vendor_and_two_cta_marks_range': [min(paired), max(paired)] if paired else None,
        }
    assert set(evidence_events) == {(row['signal'], row['security_id']) for row in next_quote_exclusions}
    for row in next_quote_exclusions:
        event = evidence_events[row['signal'], row['security_id']]
        assert event['ticker'] == row['ticker']
        assert event['announced'] < row['signal'] < event['distribution_date'] == row['next_scheduled_session']
        row['event_announced_at_signal'] = True
        row['tax_basis_allocation_example'] = tax_basis_example(event)
        row['cta_parent_signal_close_usd'] = marks.get(row['signal'], {}).get(row['ticker'], (None, None))[1]
        row['cta_parent_next_close_usd'] = marks.get(row['next_scheduled_session'], {}).get(
            row['ticker'], (None, None))[1]

    if adjustment:
        june = next(row for row in by_month if row['signal'] == '2023-05-31' and row['scope'] == 'pre_signal')
        assert adjustment['primary_marks_before'] == 0
        adjustment['affected_pre_signal'] = {
            'signal': june['signal'], 'sessions_required': june['sessions_required'],
            'sessions_read': june['cta_files_read'],
            'complete_paths_before': 0 if june['cta_files_read'] == june['sessions_required'] else None,
            'complete_paths_after': june['full_daily_same_venue'],
        }
    filing_counts, filing_rows = membership_snapshot(root, rosters)
    summary = {
        'membership_filing_diagnostic': filing_counts,
        'source_format_adjustment': adjustment,
        'intervals': len(schedules), 'first_signal': next(iter(schedules)), 'last_signal': next(reversed(schedules)),
        'cta_sessions_required': len(targets), 'cta_sessions_read': len(marks),
        'missing_sessions': sorted(targets.keys() - marks.keys()),
        'groups': group_counts, 'minimum_primary_width': width,
        'minimum_common_completed_months': freeze['minimum_common_completed_months'],
        'strict_months_in_frozen_release': sum(int(row['strict_execution_cash_paths']) > 0 for row in months.values()),
        'selected_candidate': freeze['selected_candidate'],
        'pre_signal_excluded_from_next_quote_diagnostic': next_quote_exclusions,
        'receipts': receipts,
    }
    payload = {'by_month.csv': monthly_paths.csv_text(by_month),
               'departures_same_filing.csv': monthly_paths.csv_text(filing_rows),
               'evidence.json': json.dumps(summary, indent=2) + '\n'}
    if observed_full:
        payload['pre_signal_priced_issues.csv'] = monthly_paths.csv_text(observed_full)
    return payload


def main():
    parser = ArgumentParser(description=__doc__)
    for option in ('root', 'raw', 'calendar', 'listings', 'earlier-protocol'):
        parser.add_argument(f'--{option}', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    audit_path = HERE / 'evidence.json'
    frozen_receipts = json.loads(audit_path.read_text())['receipts'] if args.check else None
    results = audit(args.root, args.raw, args.calendar, args.listings, args.earlier_protocol, frozen_receipts)
    for name, body in results.items():
        path = HERE / name
        if args.check:
            if path.read_text() != body:
                raise SystemExit(f'Результат отличается: {name}')
        else:
            path.write_text(body)


if __name__ == '__main__':
    main()
