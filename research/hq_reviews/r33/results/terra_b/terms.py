"""Условия одной февральской сессии из закрепленной описи R33"""

import csv
import hashlib
import io
import types
from datetime import date as Date
from pathlib import Path
from types import MappingProxyType

HANDOFF = 'research/hq_reviews/r33/inputs/handoff.sha256'
HANDOFF_SHA = 'e6c009091715352bb81fa3e74c3220ea08adb58f7c7228aa972456b3cc0a4a2d'
KIT = 'research/hq_reviews/r33/inputs/kit.csv'
FEBRUARY = 'research/hq_reviews/r33/inputs/february.csv'
FEBRUARY_SHA = '78b4089328dd588e8ed597973db359abcb3c45b0c84fd6e9f9cfb67acc190351'
PREVIOUS = 'research/hq_reviews/r32/results/terra_b/terms.py'
PREVIOUS_SHA = 'a9f03094dd7504de7266e64f23982606c3205708b5fcccd6ab301af7a9636642'
SLOTS = 'research/hq_reviews/r29/inputs/slots.csv'
SLOTS_SHA = '02b4bb1ce2a4c2d861cbd2fcb30c787b4e1897aa6e83f401de5d4636132d6fd3'
R32_MANIFEST_SHA = '42409eeb182286f75e16ae873ee6438e0e73b10e2b0fb550a5f613c44accf45c'
FEB_FIELDS = ('signal', 'date', 'role', 'source_records', 'prices', 'source_sha256', 'prices_sha256', 'authorization')
SIGNAL, OPENING, LAST = '2020-01-31', '2020-02-03', '2020-02-28'
ALLOWED_SLOTS = {'4': 'H', '5': 'B', '6': 'M'}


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
    """Разово проверить опись и загрузить закрепленный поставщик R32"""
    root = Path(__file__).resolve().parents[5]
    try:
        handoff = (root / HANDOFF).read_bytes()
        if sha(handoff) != HANDOFF_SHA:
            raise TermsStop('handoff_hash_mismatch')
        pins = {}
        for line in handoff.decode('utf-8').splitlines():
            digest, path = line.split('  ', 1)
            if not _hex(digest) or path in pins or Path(path).is_absolute() or '..' in Path(path).parts:
                raise TermsStop('invalid_handoff')
            pins[path] = digest
        if pins.get(FEBRUARY) != FEBRUARY_SHA:
            raise TermsStop('february_pin_mismatch')
        february = (root / FEBRUARY).read_bytes()
        kit = (root / KIT).read_bytes()
        if sha(february) != FEBRUARY_SHA or sha(kit) != pins.get(KIT):
            raise TermsStop('input_hash_mismatch')
        kit_rows = _csv(kit, ('path', 'sha256'))
        kit_pins = {}
        for row in kit_rows:
            path, digest = row['path'], row['sha256']
            if (not _hex(digest) or Path(path).is_absolute() or '..' in Path(path).parts
                    or path in kit_pins and kit_pins[path] != digest):
                raise TermsStop('invalid_or_conflicting_kit')
            kit_pins[path] = digest
        if kit_pins.get(PREVIOUS) != PREVIOUS_SHA or kit_pins.get(SLOTS) != SLOTS_SHA:
            raise TermsStop('previous_provider_or_slots_pin_mismatch')
        raw = (root / PREVIOUS).read_bytes()
        if sha(raw) != PREVIOUS_SHA:
            raise TermsStop('previous_provider_hash_mismatch')
        previous = types.ModuleType('r33_pinned_r32_terra_b_terms')
        previous.__file__ = str(root / PREVIOUS)
        exec(compile(raw, PREVIOUS, 'exec'), previous.__dict__)
        if previous.SLOTS_SHA != SLOTS_SHA or previous.MANIFEST_SHA != R32_MANIFEST_SHA:
            raise TermsStop('previous_metadata_pin_mismatch')
        days = {}
        entries = _csv(february, FEB_FIELDS)
        for row in entries:
            day, signal = row['date'], row['signal']
            key = signal, day
            if (key in days or signal != SIGNAL or not _iso(day) or not OPENING <= day <= LAST
                    or not row['source_records'].isdigit() or str(int(row['source_records'])) != row['source_records']
                    or not _hex(row['source_sha256']) or row['authorization'] != 'NOT_GRANTED'
                    or row['role'] not in ('OPENING_ONLY', 'FIXED_HOLDINGS')):
                raise TermsStop('invalid_february_manifest')
            days[key] = (int(row['source_records']), row['source_sha256'], row['role'])
        if (len(days) != 19 or sum(v[0] for v in days.values()) != 7
                or sum(v[2] == 'OPENING_ONLY' for v in days.values()) != 1
                or days.get((SIGNAL, OPENING), (None, '', ''))[0] != 0
                or days[(SIGNAL, OPENING)][2] != 'OPENING_ONLY'
                or max(key[1] for key in days) != LAST):
            raise TermsStop('invalid_february_manifest_coverage')
        for number, model in ALLOWED_SLOTS.items():
            values = previous._SLOTS.get(number)
            if values is None:
                raise TermsStop('missing_allowed_slot')
            slot = dict(zip(previous.SLOT_FIELDS, values))
            if (slot['path'], slot['model'], slot['signal'], slot['end'], slot['authorization']) != (
                    'nominal', model, SIGNAL, LAST, 'NOT_GRANTED'):
                raise TermsStop('invalid_allowed_slot')
        # Отдельная копия R32 использует только метаданные февральских документов
        previous._DAYS = MappingProxyType(days)
        return previous
    except TermsStop:
        raise
    except (OSError, UnicodeError, ValueError, KeyError, TypeError) as error:
        raise TermsStop('pinned_input_initialization_failed') from error


_PREVIOUS = _load_metadata()


def provide(slot, date, source_day, source_sha256):
    """Проверить и выдать только условия одного закрепленного февральского дня"""
    key = {name: slot.get(name, 'UNKNOWN') if isinstance(slot, dict) and isinstance(slot.get(name), str)
           else 'UNKNOWN' for name in ('path', 'model', 'signal')}
    key['date'] = date if isinstance(date, str) else 'UNKNOWN'
    if (not isinstance(slot, dict) or not isinstance(slot.get('slot'), str)
            or slot.get('slot') not in ALLOWED_SLOTS
            or slot.get('model') != ALLOWED_SLOTS.get(slot.get('slot')) or slot.get('path') != 'nominal'):
        raise TermsStop('slot_not_in_r33_schedule', key)
    try:
        return _PREVIOUS.provide(slot, date, source_day, source_sha256)
    except _PREVIOUS.TermsStop as error:
        raise TermsStop(error.reason, error.key) from error
