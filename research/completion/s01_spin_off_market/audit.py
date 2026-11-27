"""Coverage of parent and child closes after observed spin-off flags."""

from argparse import ArgumentParser
from collections import defaultdict
import csv
from fractions import Fraction
import gzip
import json
from pathlib import Path

from research.completion.s01_monthly_paths.audit import csv_text, load_cta


HERE = Path(__file__).resolve().parent
SOURCE = HERE.parent / 's01_48_source_admission'


def case_windows():
    plans = json.loads((SOURCE / 'price_calendar.json').read_text())['sessions_by_signal']
    with (SOURCE / 'spin_off_flags.csv').open(newline='') as stream:
        cases = {(f"CUSIP.{row['parent_cusip']}", row['provider_flag_date']): row
                 for row in csv.DictReader(stream)}
    windows = []
    observed = set()
    with gzip.open(SOURCE / 'dividend_events.csv.gz', mode='rt', newline='') as stream:
        for row in csv.DictReader(stream):
            key = row['security_id'], row['ex_session']
            if key not in cases or 'splits' not in row['provider_event_types'].split('|'):
                continue
            event = cases[key]
            signal = row['signal']
            sessions = [day for day in plans[signal] if day >= row['ex_session']]
            assert sessions[0] == row['ex_session']
            observed.add(key)
            windows.append((signal, event, sessions))
    assert observed == cases.keys()
    return sorted(windows, key=lambda item: (item[0], item[1]['parent_symbol']))


def audit(raw):
    windows = case_windows()
    targets = defaultdict(set)
    for _, event, sessions in windows:
        parent, child = event['parent_symbol'], event['distributed_symbol']
        for day in sessions:
            targets[day].update((parent, child if day >= event['regular_way_trading_date'] else child + 'w'))
    archived = json.loads((SOURCE / 'evidence.json').read_text())['receipts']
    marks, receipts = load_cta(raw, targets, archived)
    assert marks.keys() == targets.keys()

    monthly, daily = [], []
    for signal, event, sessions in windows:
        parent, child = event['parent_symbol'], event['distributed_symbol']
        fraction = Fraction(int(event['distributed_shares']), int(event['qualifying_parent_shares']))
        paired = parents = children = 0
        for day in sessions:
            regular = day >= event['regular_way_trading_date']
            child_symbol = child if regular else child + 'w'
            parent_venue, parent_price = marks[day].get(parent, (None, None))
            child_venue, child_price = marks[day].get(child_symbol, (None, None))
            parents += parent_price is not None
            children += child_price is not None
            paired += parent_price is not None and child_price is not None
            daily.append({'signal': signal, 'session': day, 'parent_symbol': parent,
                          'parent_cta_market': parent_venue, 'parent_cta_close_usd': parent_price,
                          'expected_child_cta_symbol': child_symbol, 'child_cta_market': child_venue,
                          'child_cta_close_usd': child_price,
                          'child_regime': 'regular_way' if regular else 'when_issued'})
        monthly.append({'signal': signal, 'parent_symbol': parent, 'child_symbol': child,
                        'marker_session': sessions[0], 'scheduled_exit': sessions[-1],
                        'distribution_date': event['issuer_distribution_date'],
                        'regular_trading_start': event['regular_way_trading_date'],
                        'child_shares_per_eligible_parent_share': str(fraction),
                        'sessions_required': len(sessions), 'parent_marks': parents, 'child_marks': children,
                        'concurrent_marks': paired, 'every_session_has_both': paired == len(sessions)})
    return monthly, daily, {
        'events': len({item['parent_symbol'] for item in monthly}),
        'signal_event_intervals': len(monthly),
        'intervals_with_both_marks_every_session': sum(item['every_session_has_both'] for item in monthly),
        'cta_session_receipts': receipts,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--raw', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    intervals, daily, evidence = audit(args.raw)
    outputs = {
        'by_signal.csv': csv_text(intervals),
        'by_day.csv': csv_text(daily),
        'evidence.json': json.dumps(evidence, ensure_ascii=False, indent=2) + '\n',
    }
    for name, value in outputs.items():
        path = HERE / name
        if args.check:
            if path.read_text() != value:
                raise ValueError(f'Не воспроизведен файл {path}')
        else:
            path.write_text(value)
    print({key: value for key, value in evidence.items() if key != 'cta_session_receipts'})


if __name__ == '__main__':
    main()
