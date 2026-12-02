"""Verify when the captured CTA file versions could be used as evidence."""

import argparse
from datetime import date, datetime, time, timedelta
from email.utils import parsedate_to_datetime
from hashlib import sha256
import json
from pathlib import Path
from statistics import median
from zoneinfo import ZoneInfo

import exchange_calendars


HERE = Path(__file__).resolve().parent
NEW_YORK = ZoneInfo('America/New_York')
MOSCOW = ZoneInfo('Europe/Moscow')
INPUTS = {
    HERE.parent / 'cta_result.json': 'f1654b228ce95a56804425b1a558de192dad6ffee363bb8e9163e2370469ffe8',
    HERE.parents[1] / 'auction_execution_holdout/protocol.json':
        '6fa61e487bd683836ca9dc0d255a05ca579cf531c578eea83f9da378ec8dfa83',
}


def frozen(path, expected):
    payload = path.read_bytes()
    if sha256(payload).hexdigest() != expected:
        raise ValueError(f'Unexpected input SHA-256: {path.name}')
    return json.loads(payload)


def verified_sessions(cta_report, calendar):
    rows = cta_report['daily_source_observations']
    if any(row['status'] != 'verified' for row in rows):
        raise ValueError('The frozen CTA source has unverified sessions')
    sessions = {row['date']: row for row in rows}
    expected = calendar.sessions_in_range(cta_report['opening_mark_session'], cta_report['as_of_session'])
    if list(sessions) != [day.date().isoformat() for day in expected] or len(rows) != len(sessions):
        raise ValueError('The source days differ from the XNYS calendar')
    return sessions


def direct_observations(sessions, calendar):
    result = []
    for day, row in sessions.items():
        if row['source_acquisition'] != 'public_https':
            continue
        last_modified = parsedate_to_datetime(row['source_last_modified'])
        captured = datetime.fromisoformat(row['source_archived_at_utc'])
        close = calendar.session_close(day).to_pydatetime()
        next_open = calendar.session_open(calendar.next_session(day)).to_pydatetime()
        next_moscow_date = date.fromisoformat(day) + timedelta(days=1)
        moscow_cutoff = datetime.combine(next_moscow_date, time(4), MOSCOW)
        if last_modified > captured:
            raise ValueError(f'HTTP version time is after the capture: {day}')
        result.append({
            'session': day,
            'last_modified_utc': last_modified.isoformat(),
            'captured_utc': captured.isoformat(),
            'next_open_utc': next_open.isoformat(),
            'seconds_from_close': int((last_modified - close).total_seconds()),
            'last_modified_by_next_open': last_modified <= next_open,
            'captured_by_next_open': captured <= next_open,
            'last_modified_by_0400_next_moscow_day': last_modified <= moscow_cutoff,
        })
    return result


def scheduled_comparison(sessions, protocol, calendar):
    rows = []
    last_session = max(sessions)
    for execution in protocol['scheduled_exec']:
        if execution > last_session:
            continue
        previous = calendar.previous_session(execution).date().isoformat()
        row = sessions[previous]
        capture = datetime.fromisoformat(row['source_archived_at_utc'])
        cutoff = datetime.combine(datetime.fromisoformat(execution).date(), time(15, 45), NEW_YORK)
        direct = row['source_acquisition'] == 'public_https'
        modified = parsedate_to_datetime(row['source_last_modified']) if direct else None
        rows.append({
            'execution_session': execution, 'previous_session': previous,
            'comparison_cutoff_et': cutoff.isoformat(),
            'direct_capture': direct, 'recorded_capture_utc': capture.isoformat(),
            'last_modified_utc': modified.isoformat() if modified else None,
            'direct_capture_by_cutoff': direct and capture <= cutoff,
        })
    return rows


def calculate():
    if exchange_calendars.__version__ != '4.13.3':
        raise ValueError('Expected the frozen exchange_calendars 4.13.3')
    calendar = exchange_calendars.get_calendar('XNYS')
    cta_report, protocol = (frozen(path, expected) for path, expected in INPUTS.items())
    sessions = verified_sessions(cta_report, calendar)
    direct = direct_observations(sessions, calendar)
    releases = scheduled_comparison(sessions, protocol, calendar)
    delays = [row['seconds_from_close'] for row in direct]
    return {
        'source_sessions': len(sessions), 'direct_http_captures': len(direct),
        'previous_local_captures_without_http_metadata': len(sessions) - len(direct),
        'last_modified_seconds_after_close': {'min': min(delays), 'median': median(delays), 'max': max(delays)},
        'by_next_xnys_open': {
            'last_modified': sum(row['last_modified_by_next_open'] for row in direct),
            'direct_capture': sum(row['captured_by_next_open'] for row in direct),
        },
        'after_next_xnys_open': [row for row in direct if not row['last_modified_by_next_open']],
        'captured_by_next_xnys_open': [row for row in direct if row['captured_by_next_open']],
        'last_modified_by_0400_next_moscow_day': sum(row['last_modified_by_0400_next_moscow_day'] for row in direct),
        'scheduled_execution_comparison': releases,
        'preceding_close_with_direct_capture_by_cutoff': sum(row['direct_capture_by_cutoff'] for row in releases),
    }


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    output = (json.dumps(calculate(), indent=2) + '\n').encode()
    target = HERE / 'result.json'
    if args.check:
        if output != target.read_bytes():
            raise SystemExit('result.json differs')
        print('result.json: OK')
    else:
        target.write_bytes(output)
