"""Дневные сведения R21 и локальная выдача одного пакета по ключу"""

import csv
import hashlib
import json
from collections import defaultdict
from pathlib import Path

from .inputs import (ARCHIVE, BASE, EVENTS, EVENT_FIELDS, FRAMES, MANIFEST, MARKET, MARKS, MARK_FIELDS, MODELED_EVENTS,
                     MODELED_FIELDS, MODELS, PINS, Stop, date_iso, exact, require, universe_sha256, usd_text)


INDEX_FIELDS = ('signal', 'date', 'scope', 'offset_bytes', 'size_bytes', 'sha256')
INDEX_NAME = 'daily_packet_index.csv'
PACKETS_NAME = 'daily_packets.jsonl'
EVENT_LAYOUT = {'new_ex': 'dividend_entitlement', 'planned_payments': 'dividend_payment'}


def archive_key(signal, day):
    key = {'signal': signal, 'date': day}
    require(signal in MARKS and signal < date_iso(day, key) <= '2020-02-03', 'no R21 archive for requested frame', key)
    return signal, day


def archived_universe(rows, signal):
    by_id = {}
    next_sessions = set()
    for row in rows:
        sid = row['security_id']
        require(row['signal'] == signal and sid and sid not in by_id and row['active'] in ('0', '1'),
                'invalid or duplicate signal security', {'signal': signal, 'security_id': sid})
        by_id[sid] = {'security_id': sid, 'active_at_signal': row['active'] == '1'}
        next_sessions.add(date_iso(row['next_session'], row))
    require(len(next_sessions) == 1, 'archive marks disagree on next session', {'signal': signal})
    return by_id, next_sessions.pop()


def event_lanes(events_by_signal, universes, frames):
    new_ex = defaultdict(list)
    planned = defaultdict(list)
    seen = set()
    archive_days = {day for (_, day), row in frames.items() if row['scope'] == ARCHIVE}
    for signal, rows in events_by_signal.items():
        for row in rows:
            origin = date_iso(row['date'], row)
            due = date_iso(row['scheduled_date'], row)
            sid = row['security_id']
            event_key = (sid, origin)
            require((signal, origin) in frames and sid in universes[signal] and event_key not in seen and origin <= due,
                    'invalid or duplicate dividend ex identity', {'signal': signal, **row})
            amount = exact(row['per_share_usd'], row)
            require(amount > 0, 'nonpositive archived dividend per share', row)
            seen.add(event_key)
            event = {
                'security_id': sid, 'origin': origin, 'per_share_usd': usd_text(amount), 'scheduled_date': due,
                'source_signal': signal, 'source': EVENTS[signal],
            }
            new_ex[(signal, origin)].append(event)
            if due in archive_days:
                planned[due].append({**event, 'payment_basis': 'MODEL_AT_CLOSE', 'actual_credit': 'UNKNOWN',
                                     'actual_available': 'UNKNOWN'})
    return new_ex, planned


def verify_modeled_event_keys(rows, new_ex, planned):
    expected = {(model, origin, event['security_id'], EVENT_LAYOUT['new_ex'], origin)
                for (_, origin), events in new_ex.items() for event in events for model in MODELS}
    expected.update((model, due, event['security_id'], EVENT_LAYOUT['planned_payments'], event['origin'])
                    for due, events in planned.items() for event in events for model in MODELS)
    actual = set()
    for row in rows:
        key = tuple(row[name] for name in ('model', 'date', 'security_id', 'type', 'origin'))
        require(key not in actual, 'duplicate modeled event key', row)
        actual.add(key)
    require(actual == expected, 'archive event dates or identities differ from modeled calendar')


def build_packets(inputs, frames):
    """Отделяет новые ex от сроков ранее открытых прав"""

    manifest = inputs.table(MANIFEST, ('file', 'sha256'))
    version_by_file = {row['file']: row['sha256'] for row in manifest}
    require(len(version_by_file) == len(manifest), 'duplicate R21 market manifest path', {'path': MANIFEST})
    for path in (*MARKS.values(), *EVENTS.values()):
        require(version_by_file.get(path.removeprefix(MARKET + '/')) == PINS[path],
                'signal input SHA differs from archive manifest', {'path': path})

    universes = {}
    next_session = {}
    for signal, path in MARKS.items():
        universes[signal], next_session[signal] = archived_universe(inputs.table(path, MARK_FIELDS), signal)
    events = {signal: inputs.table(path, EVENT_FIELDS) for signal, path in EVENTS.items()}
    new_ex, planned = event_lanes(events, universes, frames)
    verify_modeled_event_keys(inputs.table(MODELED_EVENTS, MODELED_FIELDS), new_ex, planned)

    packets = []
    for (signal, day), frame in sorted(frames.items()):
        if frame['scope'] != ARCHIVE:
            continue
        archive_key(signal, day)
        universe = universes[signal]
        ids = sorted(universe)
        require(len(ids) == exact(frame['universe_count'], frame) and universe_sha256(ids) == frame['universe_sha256']
                and (signal, next_session[signal]) in frames and next_session[signal] <= day,
                'universe or next session differs from assigned R47 frame', {'signal': signal, 'date': day})
        new = sorted(new_ex[(signal, day)], key=event_order)
        due = sorted(planned[day], key=event_order)
        sources = {FRAMES, MANIFEST, MARKS[signal], EVENTS[signal], MODELED_EVENTS}
        sources.update(event['source'] for event in due)
        packets.append({
            'base_commit': BASE, 'signal': signal, 'date': day, 'scope': ARCHIVE,
            'next_session_after_signal': next_session[signal],
            'universe_count': len(ids), 'universe_sha256': frame['universe_sha256'],
            'securities': [universe[sid] for sid in ids], 'new_ex': new, 'planned_payments': due,
            'market_completeness': 'UNKNOWN', 'archive_version_timeliness': 'UNKNOWN',
            'actual_credit': 'UNKNOWN', 'actual_available': 'UNKNOWN',
            'actual_execution': 'UNKNOWN', 'submission': 'STOP',
            'input_sha256': {path: inputs.hashes[path] for path in sorted(sources)},
        })
    return packets


def event_order(event):
    return event['security_id'], event['origin']


def write_packets(file, index_file, packets):
    """Фиксирует байтовые границы и хеш каждого дневного пакета"""

    with Path(file).open('wb') as data, Path(index_file).open('w', encoding='utf-8', newline='') as index:
        writer = csv.DictWriter(index, fieldnames=INDEX_FIELDS, lineterminator='\n')
        writer.writeheader()
        for packet in packets:
            raw = (json.dumps(packet, separators=(',', ':'), sort_keys=True) + '\n').encode('utf-8')
            writer.writerow({'signal': packet['signal'], 'date': packet['date'], 'scope': packet['scope'],
                             'offset_bytes': data.tell(), 'size_bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()})
            data.write(raw)


def read_packet(file, signal, day, *, index_file=None):
    """Из переданного локального файла читает только один запрошенный дневной пакет"""

    archive_key(signal, day)
    key = {'signal': signal, 'date': day}
    data_file = Path(file)
    index_path = Path(index_file) if index_file is not None else data_file.with_name(INDEX_NAME)
    try:
        with index_path.open('r', encoding='utf-8', newline='') as handle:
            reader = csv.DictReader(handle, strict=True)
            require(tuple(reader.fieldnames or ()) == INDEX_FIELDS, 'invalid daily packet index header', key)
            matches = [row for row in reader if row['signal'] == signal and row['date'] == day]
        require(len(matches) == 1, 'daily packet missing or duplicated', key)
        row = matches[0]
        require(row['scope'] == ARCHIVE, 'requested frame is not an archive packet', key)
        offset, size = int(row['offset_bytes']), int(row['size_bytes'])
        require(offset >= 0 and size > 0, 'invalid daily packet range', key)
        with data_file.open('rb') as handle:
            handle.seek(0, 2)
            require(offset + size <= handle.tell(), 'daily packet range exceeds file', key)
            handle.seek(offset)
            raw = handle.read(size)
        require(len(raw) == size and hashlib.sha256(raw).hexdigest() == row['sha256'],
                'daily packet SHA mismatch', key)
        packet = json.loads(raw)
    except Stop:
        raise
    except (OSError, ValueError, csv.Error, TypeError) as error:
        raise Stop('cannot read requested local packet', key) from error
    require(isinstance(packet, dict) and (packet.get('signal'), packet.get('date'), packet.get('scope')) ==
            (signal, day, ARCHIVE), 'packet key differs from index', key)
    return packet
