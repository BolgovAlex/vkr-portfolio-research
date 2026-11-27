"""Сопоставление публичных остановок NYSE с календарем и датированным S02."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
import csv
from datetime import datetime, time
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path

import pandas as pd

from audit import HERE, PLAN, ROOT


HISTORICAL_CSV = 'https://www.nyse.com/api/trade-halts/historical/download'
SOURCE_SHA256 = '570db1287d5e14bb849e04a9771143c0a4e822af71a629562b22b18e81ec2f83'


def source_events(path):
    content = path.read_bytes()
    assert sha256(content).hexdigest() == SOURCE_SHA256
    by_day, by_symbol = Counter(), defaultdict(list)
    for number, row in enumerate(csv.DictReader(StringIO(content.decode('utf-8-sig'))), 2):
        start_date, end_date = row['Halt Date'].strip(), row['Resume Date'].strip()
        start = timestamp(start_date, row['Halt Time'])
        end = timestamp(end_date, row['NYSE Resume Time'])
        symbol = row['Symbol'].strip()
        by_day[start_date] += 1
        by_symbol[symbol].append((start_date, start, end, row['Exchange'].strip(), row['Reason'].strip(), number))
    return content, by_day, by_symbol


def timestamp(day, clock):
    try:
        return datetime.fromisoformat(f'{day}T{clock.strip()}')
    except ValueError:
        return None


def audit_window(targets, rosters, close_times, by_day, by_symbol):
    matched = []
    for day, signal in targets:
        clock = close_times[day]
        cutoff = datetime.fromisoformat(f'{day}T{clock}')
        for symbol, key in rosters[signal].items():
            for start_day, start, end, venue, reason, row in by_symbol[symbol]:
                valid = start is not None and end is not None and end >= start
                active = valid and start <= cutoff < end
                if start_day != day and not active:
                    continue
                if start is None:
                    state = 'unknown'
                elif start > cutoff:
                    state = 'began_after_close'
                elif not valid:
                    state = 'unknown'
                elif active:
                    state = 'known_halt_at_close'
                else:
                    state = 'resumed_by_close'
                matched.append({'day': day, 'close_time_et': clock, 'roster_signal': signal,
                                'security_id': key, 'ticker': symbol, 'source_venue': venue,
                                'halt_et': start.isoformat() if start else None,
                                'resume_et': end.isoformat() if end else None,
                                'reason': reason, 'relation_to_scheduled_close': state, 'source_line': row})
    count = Counter(event['relation_to_scheduled_close'] for event in matched)
    return {'sessions': len(targets), 'dated_symbol_sessions': sum(len(rosters[signal]) for _, signal in targets),
            'source_rows_begun_on_selected_dates': sum(by_day[day] for day, _ in targets),
            'dates_with_matched_events': len({event['day'] for event in matched}),
            'known_halts_at_scheduled_close': count['known_halt_at_close'],
            'events_by_relation_to_close': dict(sorted(count.items())), 'events': matched}


def run(path):
    for rel, expected in PLAN['pinned_inputs'].items():
        assert sha256((ROOT / rel).read_bytes()).hexdigest() == expected, rel
    schedule = pd.read_csv(ROOT / 'research/completion/m06_reserved_release_review/by_month.csv', dtype=str)
    assert len(schedule) == 48
    boundary = list(schedule[['scheduled_trade_date', 'signal_date']].itertuples(index=False, name=None))
    prior_roster_exits = [(ending[0], opening[1]) for opening, ending in zip(boundary[:-1], boundary[1:], strict=True)]
    admissions = pd.read_parquet(ROOT / 'research/data_foundation/s02/admissions.parquet',
                                 columns=['signal_date', 'ticker', 'security_id', 'signal_at_utc',
                                          'ticker_known_at_utc', 'cusip_known_at_utc'])
    admissions = admissions.loc[admissions.signal_date.dt.strftime('%Y-%m-%d').isin(schedule.signal_date)]
    assert admissions.ticker_known_at_utc.le(admissions.signal_at_utc).all()
    assert admissions.cusip_known_at_utc.le(admissions.signal_at_utc).all()
    rosters = {}
    for signal, group in admissions.groupby('signal_date'):
        assert group.ticker.is_unique and group.security_id.is_unique and group.ticker.str.len().gt(0).all()
        rosters[signal.strftime('%Y-%m-%d')] = dict(zip(group.ticker, group.security_id, strict=True))

    sessions = pd.read_csv(ROOT / 'data/long_history/market/sessions.csv', usecols=['date', 'close_at_utc'])
    eastern = pd.to_datetime(sessions.close_at_utc, utc=True).dt.tz_convert('America/New_York')
    close_times = dict(zip(sessions.date, eastern.dt.strftime('%H:%M:%S'), strict=True))
    assert close_times['2023-07-03'] == '13:00:00'
    latest = boundary[-1][0]
    assert latest == '2026-01-02' and latest not in close_times
    close_times[latest] = time(16).isoformat()
    june = [(day, PLAN['opening_signal']) for day in sessions.date
            if PLAN['opening_close'] <= day <= PLAN['ending_close']]
    assert len(june) == PLAN['sessions']
    data, by_day, by_symbol = source_events(path)
    return {'source': HISTORICAL_CSV, 'bytes': len(data), 'sha256': SOURCE_SHA256,
            'source_rows': sum(by_day.values()), 'source_first_day': min(by_day), 'source_last_day': max(by_day),
            'boundary': audit_window(boundary, rosters, close_times, by_day, by_symbol),
            'boundary_prior_rosters': audit_window(prior_roster_exits, rosters, close_times, by_day, by_symbol),
            'june_entry_roster': audit_window(june, rosters, close_times, by_day, by_symbol),
            'july_exit_next_roster': audit_window(
                [(PLAN['ending_close'], PLAN['next_signal'])], rosters, close_times, by_day, by_symbol),
            'october_exit_held_roster': audit_window(
                [('2023-11-01', '2023-09-29')], rosters, close_times, by_day, by_symbol)}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--historical', required=True, type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = json.dumps(run(args.historical), ensure_ascii=False, indent=2) + '\n'
    out = HERE / 'halts_evidence.json'
    if args.check:
        assert out.read_text() == result
    else:
        out.write_text(result, encoding='utf-8')


if __name__ == '__main__':
    main()
