"""Условия одной сессии из отдельно закрепленного документа R32"""

import csv
import hashlib
import io
import json
from datetime import date as Date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from types import MappingProxyType

MANIFEST = 'research/hq_reviews/r32/source_days.csv'
MANIFEST_SHA = '42409eeb182286f75e16ae873ee6438e0e73b10e2b0fb550a5f613c44accf45c'
SLOTS = 'research/hq_reviews/r29/inputs/slots.csv'
SLOTS_SHA = '02b4bb1ce2a4c2d861cbd2fcb30c787b4e1897aa6e83f401de5d4636132d6fd3'
EVENT_FIELDS = frozenset('signal date security_id event_type source_status cash_per_share_usd source_cash_usd '
                         'split_ratio source_split_ratio scheduled_date basis_failure cash_failure '
                         'cash_source_grade v1_security_id source_symbol event_evidence usability '
                         'pay_after_window pay_after_year actual_payment cash_available'.split())
MANIFEST_FIELDS = ('signal', 'date', 'records', 'source_sha256', 'example')
SLOT_FIELDS = ('slot', 'path', 'model', 'signal', 'execution', 'end', 'sessions', 'method',
               'previous_slot', 'forecast_sha256', 'representations', 'authorization')


class TermsStop(ValueError):
    """Вход не принят, условия и частичный результат не выдаются"""

    status = 'STOP'

    def __init__(self, reason, key=None):
        self.reason = reason
        self.key = {} if key is None else dict(key)
        self.last_closed_date = 'UNKNOWN'
        super().__init__(f'{reason}: {self.key}')


def sha(payload):
    return hashlib.sha256(payload).hexdigest()


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')


def _hex(value):
    return isinstance(value, str) and len(value) == 64 and all(c in '0123456789abcdef' for c in value)


def _iso(value):
    try:
        return isinstance(value, str) and Date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def _csv(raw, fields):
    try:
        reader = csv.DictReader(io.StringIO(raw.decode('utf-8'), newline=''), strict=True)
        if tuple(reader.fieldnames or ()) != fields:
            raise ValueError('bad_header')
        rows = list(reader)
        if any(None in row or None in row.values() for row in rows):
            raise ValueError('bad_record')
        return rows
    except (UnicodeError, ValueError, csv.Error) as error:
        raise TermsStop('invalid_pinned_metadata') from error


def _load_metadata():
    """Разово загрузить только закрепленные описи до вызова поставщика"""
    root = Path(__file__).resolve().parents[5]
    try:
        manifest_raw = (root / MANIFEST).read_bytes()
        slots_raw = (root / SLOTS).read_bytes()
    except OSError as error:
        raise TermsStop('pinned_metadata_unavailable') from error
    if sha(manifest_raw) != MANIFEST_SHA or sha(slots_raw) != SLOTS_SHA:
        raise TermsStop('pinned_metadata_hash_mismatch')
    days, slots = {}, {}
    for row in _csv(manifest_raw, MANIFEST_FIELDS):
        key = (row['signal'], row['date'])
        if (key in days or not all(_iso(x) for x in key) or not key[0] < key[1]
                or not _hex(row['source_sha256']) or not row['records'].isdigit()
                or str(int(row['records'])) != row['records'] or row['example'] not in ('SHORT', 'EVENT_ONLY')):
            raise TermsStop('invalid_day_manifest')
        days[key] = (int(row['records']), row['source_sha256'], row['example'])
    if (len(days) != 35 or sum(item[2] == 'SHORT' for item in days.values()) != 22
            or sum(item[2] == 'EVENT_ONLY' for item in days.values()) != 13):
        raise TermsStop('invalid_day_manifest_coverage')
    for row in _csv(slots_raw, SLOT_FIELDS):
        if (row['slot'] in slots or row['authorization'] != 'NOT_GRANTED'
                or not all(_iso(row[name]) for name in ('signal', 'execution', 'end'))):
            raise TermsStop('invalid_pinned_schedule')
        slots[row['slot']] = tuple(row[name] for name in SLOT_FIELDS)
    if len(slots) != 72:
        raise TermsStop('invalid_pinned_schedule_coverage')
    return MappingProxyType(days), MappingProxyType(slots)


_DAYS, _SLOTS = _load_metadata()


def _pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError('duplicate_json_key')
        result[key] = value
    return result


def _read_document(raw):
    try:
        value = json.loads(raw.decode('utf-8'), object_pairs_hook=_pairs,
                           parse_constant=lambda x: (_ for _ in ()).throw(ValueError(x)))
        if not isinstance(value, dict) or set(value) != {'signal', 'date', 'events'} or encode(value) != raw:
            raise ValueError('not_canonical_day')
        return value
    except (UnicodeError, ValueError, TypeError) as error:
        raise TermsStop('invalid_source_day_json') from error


def _amount(value):
    try:
        result = Decimal(value)
    except (InvalidOperation, ValueError, TypeError) as error:
        raise ValueError('invalid_per_share') from error
    if not result.is_finite() or result < 0:
        raise ValueError('invalid_per_share')
    return result


def provide(slot, date, source_day, source_sha256):
    """Вернуть условия текущего дня и исходные блокировки, не открывая файлы"""
    key = {name: slot.get(name, 'UNKNOWN') if isinstance(slot, dict) and isinstance(slot.get(name), str)
           else 'UNKNOWN' for name in ('path', 'model', 'signal')}
    key['date'] = date if isinstance(date, str) else 'UNKNOWN'
    try:
        if (not isinstance(slot, dict) or set(slot) != set(SLOT_FIELDS)
                or any(not isinstance(slot[name], str) for name in SLOT_FIELDS)
                or _SLOTS.get(slot['slot']) != tuple(slot[name] for name in SLOT_FIELDS)):
            raise ValueError('slot_not_in_pinned_schedule')
        if not _iso(date) or not slot['signal'] < date <= slot['end']:
            raise ValueError('date_outside_slot')
        registered = _DAYS.get((slot['signal'], date))
        if registered is None:
            raise ValueError('source_day_not_in_manifest')
        count, expected_sha, _ = registered
        if not _hex(source_sha256) or source_sha256 != expected_sha:
            raise ValueError('source_day_independent_pin_mismatch')
        if not isinstance(source_day, bytes) or sha(source_day) != expected_sha:
            raise ValueError('source_day_hash_mismatch')
        document = _read_document(source_day)
        if document['signal'] != slot['signal'] or document['date'] != date:
            raise ValueError('source_day_signal_or_date_mismatch')
        events = document['events']
        if not isinstance(events, list) or len(events) != count:
            raise ValueError('source_day_record_count_mismatch')
        seen, ordered, terms, blocked = set(), [], [], []
        for row in events:
            if (not isinstance(row, dict) or set(row) != EVENT_FIELDS
                    or any(not isinstance(value, str) for value in row.values())
                    or row['signal'] != slot['signal'] or row['date'] != date
                    or not row['security_id'] or not row['event_type']):
                raise ValueError('invalid_source_event')
            event_key = (row['security_id'], row['event_type'])
            if event_key in seen:
                raise ValueError('duplicate_source_event')
            seen.add(event_key)
            ordered.append(event_key)
            # Точная проверка R27 base_gate без зависимости от позиций
            admitted = (row['event_type'] == 'dividends' and row['basis_failure'] == 'False'
                        and row['cash_failure'] == 'False' and row['usability'] == 'CONDITIONAL')
            if not admitted:
                blocked.append(event_key)
                continue
            if (row['source_status'] != 'cash_amount_and_payable_supported'
                    or not _iso(row['scheduled_date']) or row['scheduled_date'] < date
                    or _amount(row['cash_per_share_usd']) != _amount(row['source_cash_usd'])):
                raise ValueError('ambiguous_admitted_event_terms')
            terms.append(dict(security_id=row['security_id'], origin=date, known_on=date,
                              planned=row['scheduled_date'], per_share=row['cash_per_share_usd']))
        if ordered != sorted(ordered):
            raise ValueError('source_day_events_not_sorted')
        packet = dict(signal=slot['signal'], date=date, authorization='NOT_GRANTED',
                      scope='SOURCE', complete=True, terms=terms)
        return dict(terms=encode(packet), blocked=blocked)
    except TermsStop as error:
        raise TermsStop(error.reason, key) from error
    except (ValueError, KeyError, TypeError, InvalidOperation) as error:
        raise TermsStop(str(error), key) from error
