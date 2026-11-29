"""Inventory post-HSIC unresolved corporate-action keys in S09 development windows."""

from argparse import ArgumentParser
import csv
from datetime import date
from io import StringIO
from pathlib import Path

from research.algorithm_growth.round6.coverage.identity import IdentityBridge
from research.algorithm_growth.round6.hsic_forward_split import run as hsic
from tools.data_foundation import s04_close_replay as native
from tools.data_foundation import s04_replay_continuity as continuity

HERE = Path(__file__).resolve().parent
OUTPUT = HERE / 'remaining_rights.csv'
KINDS = (
    'new_roster_unresolved_execution_right',
    'new_roster_unresolved_daily_right',
    'possible_hold_unresolved_right',
    'possible_off_roster_unresolved_right',
)
COLUMNS = ('date', 'security_id', 'source_security_ids', 'ticker', 'native_event_type',
           'native_event_status', 'native_cash_failure', 'native_basis_failure', *KINDS)


def values(events, field):
    # Several native records may map to the same post-bridge key
    return '|'.join(sorted({str(getattr(event, field)) for event in events}))


def run():
    protocol, settings = hsic.coverage_inputs()
    settings['split_terms'] += (hsic.TERMS,)
    evidence = hsic.COVERAGE.run(hsic.ROOT, protocol, **settings)
    layer = evidence['all_gap_keys']['continuity_and_cash']
    sets = {kind: {tuple(key) for key in layer.get(kind, [])} for kind in KINDS}
    keys = set().union(*sets.values())
    identity = IdentityBridge(move for path in settings['identity_path']
                              for move in IdentityBridge.read(path).moves)
    marks, actions, _, _, _, tape, halts, trade, _, _ = native.load_inputs(False)
    continuity.extend_positions(marks, actions, tape, halts, trade)
    original = {day: dict(entries) for day, entries in actions.items()}
    hsic.COVERAGE.cash_supplement(hsic.ROOT, actions, settings['additional_terms'])
    valuation = hsic.COVERAGE.valuation_days(settings['valuation_paths'])
    for path in settings['split_terms']:
        hsic.COVERAGE.split_supplement(actions, path, valuation)
    records = []
    for date_text, issue in sorted(keys):
        day = date.fromisoformat(date_text)
        source_ids = sorted(source_id for source_id, event in actions.get(day, {}).items()
                            if identity.issue(day, source_id) == issue and hsic.COVERAGE.unresolved_right(day, event))
        if not source_ids:
            raise ValueError(f'No unresolved source event for {(date_text, issue)}')
        events = [original[day][source_id] for source_id in source_ids]
        records.append({
            'date': date_text, 'security_id': issue, 'source_security_ids': '|'.join(source_ids),
            'ticker': values(events, 'source_symbol'), 'native_event_type': values(events, 'event_type'),
            'native_event_status': values(events, 'event_status'),
            'native_cash_failure': values(events, 'cash_failure'),
            'native_basis_failure': values(events, 'basis_failure'),
            **{kind: str((date_text, issue) in sets[kind]).lower() for kind in KINDS},
        })
    counts = evidence['counts_by_layers']['continuity_and_cash']
    assert evidence['origin_windows'] == 46
    assert len(keys) == 33
    assert len(sets['new_roster_unresolved_execution_right']) == 5
    assert len(sets['possible_off_roster_unresolved_right']) == 0
    assert len(sets['possible_hold_unresolved_right']) == 32
    assert len(sets['new_roster_unresolved_daily_right']) == 33
    assert len(evidence['missing_off_roster_trade_states']) == 668
    assert counts['entry_support_complete'] == 19
    assert counts['optimistic_own_roster_support_complete'] == 0
    assert counts['conservative_inventory_support_complete'] == 0
    assert not evidence['missing_hold_marks']
    assert not layer.get('new_roster_missing_daily_mark')
    out = StringIO(newline='')
    writer = csv.DictWriter(out, fieldnames=COLUMNS, lineterminator='\n')
    writer.writeheader()
    writer.writerows(records)
    return out.getvalue(), {kind: len(items) for kind, items in sets.items()}, len(keys)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    document, counts, total = run()
    if args.check:
        if OUTPUT.read_text() != document:
            raise AssertionError('Inventory differs from the current calculation')
    else:
        OUTPUT.write_text(document)
    print(f'Unique keys: {total}; categories: {counts}; entry 19/46; full 0/46; missing exit status 668')


if __name__ == '__main__':
    main()
