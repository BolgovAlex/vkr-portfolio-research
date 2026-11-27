"""Сверка покрытия рыночных входов на замороженной сетке S01."""

from argparse import ArgumentParser
from importlib.metadata import version
import json
from pathlib import Path

import exchange_calendars as xcals
import pandas as pd

from research.completion.s01_primary_price_panel import audit as panel


HERE = Path(__file__).resolve().parent
COMPLETION = Path('research/completion')
LATE_CANDIDATES = COMPLETION / 'm02_reserved_late_supplement/metadata_candidates.parquet'
LATE_SHA256 = '907dcb7cbd5b894da25995d15983c76abb98b685194c63921244a7a46b0f10f1'


def schedules_from_calendar(months):
    calendar = json.loads((HERE / 'price_calendar.json').read_text())
    schedules = calendar['sessions_by_signal']
    signals = list(months)
    assert list(schedules) == signals
    market = xcals.get_calendar('XNYS')
    for i, signal in enumerate(signals):
        entry = months[signal]['scheduled_trade_date']
        end = months[signals[i + 1]]['scheduled_trade_date'] if i + 1 < len(signals) else calendar['terminal']
        sessions = market.sessions_in_range(entry, end).strftime('%Y-%m-%d').tolist()
        assert sessions and (sessions[0], sessions[-1]) == (entry, end)
        assert schedules[signal] == sessions
    assert all(schedules[signal] == interval['sessions']
               for signal, interval in panel.PLAN['sessions_by_signal'].items())
    return schedules, calendar


def groups_for_signals(root, months, rosters):
    groups = panel.admission_groups(root)
    path = root / LATE_CANDIDATES
    assert panel.monthly_paths.digest(path) == LATE_SHA256
    fields = ['joint_cfo_and_nominal_253', 'joint_cfo_and_next_mark', 'raw_holder_path_complete']
    late = pd.read_parquet(path, columns=['signal_date', 'security_id', 'ticker', *fields])
    assert not late.duplicated(['signal_date', 'security_id']).any()
    assert not late[['ticker', *fields]].isna().any().any()
    assert not (set(late.signal_date) & groups.keys())
    for signal, group in late.groupby('signal_date', sort=True):
        issues = group.set_index('security_id')
        assert issues.ticker.to_dict() == rosters[signal]
        pre_signal, next_quote, vendor = (set(issues.index[issues[name]]) for name in fields)
        assert next_quote <= pre_signal
        groups[signal] = {'all_ids': set(issues.index), 'pre_signal': pre_signal,
                          'next_quote_diagnostic': next_quote, 'vendor_daily': vendor}
    assert list(groups) == list(months)
    for signal, views in groups.items():
        reference = months[signal]
        assert views['all_ids'] == rosters[signal].keys()
        assert len(views['pre_signal']) == int(reference['conditional_cfo_and_nominal_signal'])
        assert len(views['next_quote_diagnostic']) == int(reference['conditional_cfo_and_next_mark'])
    return groups


def dated_assignments(root, rosters, schedules):
    listings = panel.verify(root / COMPLETION / 's01_identity_continuity/listings.json', 'listing_evidence')
    aliases = json.loads((HERE / 'cta_aliases.json').read_text())
    assert not (listings.keys() & aliases.keys())
    for security, alias in aliases.items():
        assert {roster[security] for roster in rosters.values() if security in roster} == set(alias['roster_symbols'])
        listings[security] = {'initial': [alias['cta_symbol'], alias['mic']], 'transfers': []}
    targets, assignments = panel.assignments(rosters, schedules, listings)
    retired = json.loads((HERE / 'retired_issue_evidence.json').read_text())['issues']
    for (_, day), routes in assignments.items():
        for security, issue in retired.items():
            if day >= issue['first_session_with_successor']:
                routes.pop(security, None)
    return targets, assignments, retired


def audit(root, raw, frozen_receipts=None):
    root = root.resolve()
    monthly = panel.monthly_paths
    freeze, months, rosters = monthly.frozen_rosters(root)
    schedules, calendar = schedules_from_calendar(months)
    groups = groups_for_signals(root, months, rosters)
    archive = panel.verify(root / COMPLETION / 's01_calendar_evidence/evidence.json', 'calendar_evidence')
    targets, lookups, retired = dated_assignments(root, rosters, schedules)
    selected = targets
    if frozen_receipts is not None:
        assert frozen_receipts.keys() <= targets.keys()
        selected = {day: targets[day] for day in frozen_receipts}
    marks, receipts = monthly.load_cta(raw, selected, archive['raw_cta_receipts'])
    if frozen_receipts is not None and receipts != frozen_receipts:
        raise ValueError('Квитанции опубликованного среза изменились')
    adjustment = panel.recover_padded_venue(raw, targets, marks, receipts)

    rows = []
    no_marks = []
    terminal_signal = next(reversed(schedules))
    for signal, sessions in schedules.items():
        views = groups[signal]
        records = panel.mark_records(signal, sessions, views['pre_signal'], marks, lookups)
        row, _ = panel.by_signal(signal, sessions, 'pre_signal', records, marks, views['vendor_daily'])
        row['next_quote_diagnostic_issues'] = len(views['next_quote_diagnostic'])
        row['retired_issues_on_or_before_exit'] = sum(security in views['pre_signal']
                                                     and event['first_session_with_successor'] <= row['end']
                                                     for security, event in retired.items())
        row['end_in_issued_calendar'] = signal != terminal_signal
        row['strict_execution_cash_paths_in_issued_release'] = int(months[signal]['strict_execution_cash_paths'])
        rows.append(row)
    for session, quotes in marks.items():
        if not quotes:
            no_marks.append(session)
    width = freeze['minimum_primary_width']
    summary = {
        'frozen_reference_revision': calendar['base_revision'],
        'package_versions': {name: version(name) for name in ('exchange_calendars', 'pandas', 'pyarrow')},
        'reused_code_sha256': {str(path.relative_to(root)): monthly.digest(path) for path in
                               (Path(panel.__file__).resolve(), Path(monthly.__file__).resolve())},
        'sessions_required': len(targets), 'sessions_read': len(receipts),
        'boundary_sessions_required': len({day for dates in schedules.values() for day in (dates[0], dates[-1])}),
        'read_sessions_without_any_primary_marks': no_marks,
        'minimum_primary_width': width,
        'pre_signal_issues': sum(row['issues'] for row in rows),
        'next_quote_diagnostic_issues': sum(row['next_quote_diagnostic_issues'] for row in rows),
        'intervals_at_price_width': sum(row['full_daily_same_venue'] is not None
                                        and row['full_daily_same_venue'] >= width for row in rows),
        'intervals_below_width_ceiling_under_current_mapping': sum(
            row['cta_upper_bound_with_unread_sessions'] < width for row in rows),
        'intervals_without_all_cta_files': sum(row['full_daily_same_venue'] is None for row in rows),
        'strict_months_in_frozen_release': sum(row['strict_execution_cash_paths_in_issued_release'] >= width
                                              for row in rows),
        'selected_candidate': freeze['selected_candidate'],
        'source_format_adjustment': adjustment, 'receipts': receipts,
    }
    return rows, summary


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path.cwd())
    parser.add_argument('--raw', type=Path, required=True)
    parser.add_argument('--out', type=Path, default=HERE)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    expected = json.loads((args.out / 'evidence.json').read_text())['receipts'] if args.check else None
    rows, summary = audit(args.root, args.raw, expected)
    outputs = {'by_month.csv': panel.monthly_paths.csv_text(rows),
               'evidence.json': json.dumps(summary, ensure_ascii=False, indent=2) + '\n'}
    for name, body in outputs.items():
        path = args.out / name
        if args.check:
            if path.read_text() != body:
                raise ValueError(f'Не воспроизведен файл {path}')
        else:
            path.write_text(body)
    print(json.dumps({key: value for key, value in summary.items() if key != 'receipts'}, ensure_ascii=False))


if __name__ == '__main__':
    main()
