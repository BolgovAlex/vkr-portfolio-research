"""Календарная классификация плановых сроков событий R25"""

from bisect import bisect_left
from collections import Counter
import csv
from datetime import date
import hashlib
import io
from pathlib import Path

EVENTS = 'research/hq_reviews/r25/results/terra_b/final/events.csv'
SESSIONS = 'research/hq_reviews/r25/inputs/sessions.csv'
INPUT_PINS = {
    EVENTS: '1c4354a5dc756bc3ffd093c1dd03cf67be4d31745a3ac142cc2f4fad3ea1e592',
    SESSIONS: '9a27fff93a8e96697aa8c4dc16625e0b9fb4b32137a0e0b7e8d256ec04ed184b',
}
FIRST, LAST = '2020-01-02', '2020-12-30'
CLASSES = ('ON_SESSION', 'BETWEEN_SESSIONS', 'OUTSIDE_WINDOW', 'UNKNOWN')


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def iso_day(value):
    try:
        return type(value) is str and date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def classify(planned, sessions):
    """Проверить срок только в пределах входного календаря"""
    if planned in ('', None, 'UNKNOWN'):
        return 'UNKNOWN', 'UNKNOWN', 'UNKNOWN'
    require(iso_day(planned), 'invalid_planned_date')
    require(sessions and sessions == tuple(sorted(set(sessions)))
            and all(iso_day(d) for d in sessions), 'invalid_session_calendar')
    if planned < sessions[0] or planned > sessions[-1]:
        return 'OUTSIDE_WINDOW', 'NOT_LOOKED_UP', 'NOT_LOOKED_UP'
    pos = bisect_left(sessions, planned)
    if sessions[pos] == planned:
        return 'ON_SESSION', 'NOT_APPLICABLE', 'NOT_APPLICABLE'
    require(0 < pos < len(sessions), 'missing_in_window_neighbors')
    return 'BETWEEN_SESSIONS', sessions[pos - 1], sessions[pos]


def parse_csv(raw):
    reader = csv.DictReader(io.StringIO(raw.decode('utf-8'), newline=''), strict=True)
    require(reader.fieldnames and len(set(reader.fieldnames)) == len(reader.fieldnames), 'invalid_csv_header')
    rows = list(reader)
    require(all(None not in row and None not in row.values() for row in rows), 'invalid_csv_record')
    return rows


def audit(events, session_rows):
    """Разделить дивиденды и сохранить прочие события с исходным статусом"""
    pairs = [(r['signal'], r['date']) for r in session_rows]
    days = tuple(r['date'] for r in session_rows)
    require(len(pairs) == len(set(pairs)) and len(days) == len(set(days))
            and days == tuple(sorted(days)) and days and days[0] == FIRST and days[-1] == LAST
            and all(iso_day(signal) and iso_day(day) and signal < day for signal, day in pairs),
            'invalid_session_calendar')
    session_keys = set(pairs)
    full_keys = [(r['signal'], r['date'], r['security_id'], r['event_type']) for r in events]
    event_keys = [(r['date'], r['security_id'], r['event_type']) for r in events]
    require(len(full_keys) == len(set(full_keys)) and len(event_keys) == len(set(event_keys)),
            'duplicate_event_key')
    require(all((r['signal'], r['date']) in session_keys and r['security_id'] and r['event_type']
                for r in events), 'event_outside_session_grid')
    rows, excluded = [], []
    for event in events:
        event_type = event['event_type']
        if event_type != 'dividends':
            require(event_type == 'splits', 'unknown_non_payment_event_type')
            excluded.append(dict(signal=event['signal'], origin=event['date'], security_id=event['security_id'],
                                 symbol=event['source_symbol'], event_type=event_type,
                                 source_status=event['source_status'], source_usability=event['usability'],
                                 cash_per_share_usd=event['cash_per_share_usd'] or 'UNKNOWN',
                                 planned_date=event['scheduled_date'] or 'UNKNOWN',
                                 actual_payment=event['actual_payment'] or 'UNKNOWN',
                                 cash_available=event['cash_available'] or 'UNKNOWN',
                                 exclusion_reason='SPLIT_CASH_UNRESOLVED'))
            continue
        planned = event['scheduled_date']
        kind, before, after = classify(planned, days)
        rows.append(dict(signal=event['signal'], origin=event['date'], security_id=event['security_id'],
                         symbol=event['source_symbol'], event_type=event_type,
                         source_status=event['source_status'], source_usability=event['usability'],
                         cash_per_share_usd=event['cash_per_share_usd'] or 'UNKNOWN',
                         planned_date=planned or 'UNKNOWN', calendar_class=kind,
                         previous_session=before, next_session=after,
                         actual_payment=event['actual_payment'] or 'UNKNOWN',
                         cash_available=event['cash_available'] or 'UNKNOWN'))
    require(len(rows) + len(excluded) == len(events), 'event_coverage_mismatch')
    counts = Counter(r['calendar_class'] for r in rows)
    summary = [dict(category=category, count=counts[category]) for category in CLASSES]
    summary.extend([dict(category='PAYMENT_EVENT_TOTAL', count=len(rows)),
                    dict(category='NON_DIVIDEND_EXCLUDED', count=len(excluded)),
                    dict(category='SOURCE_EVENT_TOTAL', count=len(events))])
    return dict(rows=rows, excluded=excluded, summary=summary)


def compute(root):
    """Прочитать только два закрепленных входа и классифицировать события"""
    root = Path(root).resolve()
    inputs = {}
    for path, digest in INPUT_PINS.items():
        try:
            raw = (root / path).read_bytes()
        except OSError as error:
            raise ValueError('input_unavailable:' + path) from error
        require(sha(raw) == digest, 'input_hash_mismatch:' + path)
        inputs[path] = raw
    result = audit(parse_csv(inputs[EVENTS]), parse_csv(inputs[SESSIONS]))
    require(len(result['rows']) == 151 and len(result['excluded']) == 1, 'source_coverage_mismatch')
    result['input_versions'] = dict(sorted(INPUT_PINS.items()))
    return result
