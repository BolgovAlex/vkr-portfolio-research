"""Условия одной мартовской сессии из закрепленной описи R34"""

import csv
import hashlib
import io
import types
from datetime import date as Date
from pathlib import Path
from types import MappingProxyType

HANDOFF = 'research/hq_reviews/r34/inputs/handoff.sha256'
KIT = 'research/hq_reviews/r34/inputs/kit.csv'
MARCH = 'research/hq_reviews/r34/inputs/march.csv'
PREVIOUS = 'research/hq_reviews/r33/results/terra_b/terms.py'
SLOTS = 'research/hq_reviews/r29/inputs/slots.csv'
INPUT_PINS = MappingProxyType({
    HANDOFF: '8f64a38a7e7cb37408bd8d3fcc8863b6bd6a7afb5dca50bbf3892084f6fee9fa',
    KIT: 'e3ff593b8b9045f665f1a03e46164ba2f315c1f1ccbfb60990db68f2761b04e3',
    MARCH: 'b747a75e64563ff80c48a0d5d2fe5e527291e51be46d8f2689eb3c24bd8cc629',
    PREVIOUS: 'eb7e64af4780081cbc83c6ba394e04785a102c3ebb5c9e0e323f08cfb50c2271',
    SLOTS: '02b4bb1ce2a4c2d861cbd2fcb30c787b4e1897aa6e83f401de5d4636132d6fd3',
    'research/hq_reviews/r33/inputs/handoff.sha256': 'e6c009091715352bb81fa3e74c3220ea08adb58f7c7228aa972456b3cc0a4a2d',
    'research/hq_reviews/r33/inputs/kit.csv': 'ec7dc4e46cfd475c53e375b1c78c736aaf08ec10228536f06d964bd34dce9dc6',
    'research/hq_reviews/r33/inputs/february.csv': '78b4089328dd588e8ed597973db359abcb3c45b0c84fd6e9f9cfb67acc190351',
    'research/hq_reviews/r32/results/terra_b/terms.py': 'a9f03094dd7504de7266e64f23982606c3205708b5fcccd6ab301af7a9636642',
    'research/hq_reviews/r32/source_days.csv': '42409eeb182286f75e16ae873ee6438e0e73b10e2b0fb550a5f613c44accf45c',
})
MARCH_FIELDS = ('signal', 'date', 'events', 'source_sha256', 'authorization')
SIGNAL, FIRST, LAST = '2020-02-28', '2020-03-02', '2020-03-31'
ALLOWED_SLOTS = MappingProxyType({'7': 'H', '8': 'B', '9': 'M'})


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
    """Проверить опись R34 и изолированно загрузить закрепленный поставщик R33"""
    root = Path(__file__).resolve().parents[5]
    try:
        handoff = (root / HANDOFF).read_bytes()
        if sha(handoff) != INPUT_PINS[HANDOFF]:
            raise TermsStop('handoff_hash_mismatch')
        handoff_pins = {}
        for line in handoff.decode('utf-8').splitlines():
            digest, path = line.split('  ', 1)
            if not _hex(digest) or path in handoff_pins or Path(path).is_absolute() or '..' in Path(path).parts:
                raise TermsStop('invalid_handoff')
            handoff_pins[path] = digest
        if any(handoff_pins.get(path) != INPUT_PINS[path] for path in (KIT, MARCH)):
            raise TermsStop('handoff_pin_mismatch')
        kit = (root / KIT).read_bytes()
        march = (root / MARCH).read_bytes()
        if sha(kit) != INPUT_PINS[KIT] or sha(march) != INPUT_PINS[MARCH]:
            raise TermsStop('input_hash_mismatch')
        kit_pins = {}
        for row in _csv(kit, ('path', 'sha256')):
            path, digest = row['path'], row['sha256']
            if (not _hex(digest) or Path(path).is_absolute() or '..' in Path(path).parts
                    or path in kit_pins and kit_pins[path] != digest):
                raise TermsStop('invalid_or_conflicting_kit')
            kit_pins[path] = digest
        for path, digest in INPUT_PINS.items():
            if path not in (HANDOFF, KIT, MARCH) and kit_pins.get(path) != digest:
                raise TermsStop('previous_input_pin_mismatch')
        raw = (root / PREVIOUS).read_bytes()
        if sha(raw) != INPUT_PINS[PREVIOUS]:
            raise TermsStop('previous_provider_hash_mismatch')
        previous = types.ModuleType('r34_pinned_r33_terra_b_terms')
        previous.__file__ = str(root / PREVIOUS)
        exec(compile(raw, PREVIOUS, 'exec'), previous.__dict__)
        if (previous.PREVIOUS_SHA != INPUT_PINS['research/hq_reviews/r32/results/terra_b/terms.py']
                or previous.SLOTS_SHA != INPUT_PINS[SLOTS]
                or previous.R32_MANIFEST_SHA != INPUT_PINS['research/hq_reviews/r32/source_days.csv']):
            raise TermsStop('previous_metadata_pin_mismatch')
        days = {}
        entries = _csv(march, MARCH_FIELDS)
        for row in entries:
            day, signal = row['date'], row['signal']
            key = signal, day
            if (key in days or signal != SIGNAL or not _iso(day) or not FIRST <= day <= LAST
                    or not row['events'].isdigit() or str(int(row['events'])) != row['events']
                    or not _hex(row['source_sha256']) or row['authorization'] != 'NOT_GRANTED'):
                raise TermsStop('invalid_march_manifest')
            days[key] = (int(row['events']), row['source_sha256'], 'MARCH')
        dates = [key[1] for key in days]
        if (len(days) != 22 or sum(item[0] for item in days.values()) != 10
                or dates != sorted(dates) or dates[0] != FIRST or dates[-1] != LAST):
            raise TermsStop('invalid_march_manifest_coverage')
        for number, model in ALLOWED_SLOTS.items():
            values = previous._PREVIOUS._SLOTS.get(number)
            if values is None:
                raise TermsStop('missing_allowed_slot')
            slot = dict(zip(previous._PREVIOUS.SLOT_FIELDS, values))
            if (slot['path'], slot['model'], slot['signal'], slot['execution'], slot['end'],
                    slot['sessions'], slot['authorization']) != (
                    'nominal', model, SIGNAL, FIRST, LAST, '22', 'NOT_GRANTED'):
                raise TermsStop('invalid_allowed_slot')
        # Изолированная копия R33 делегирует только одному документу марта
        previous.ALLOWED_SLOTS = ALLOWED_SLOTS
        previous._PREVIOUS._DAYS = MappingProxyType(days)
        return previous
    except TermsStop:
        raise
    except (OSError, UnicodeError, ValueError, KeyError, TypeError) as error:
        raise TermsStop('pinned_input_initialization_failed') from error


_PREVIOUS = _load_metadata()


def provide(slot, date, source_day, source_sha256):
    """Выдать условия только одного проверенного дня без чтения файлов"""
    key = {name: slot.get(name, 'UNKNOWN') if isinstance(slot, dict) and isinstance(slot.get(name), str)
           else 'UNKNOWN' for name in ('path', 'model', 'signal')}
    key['date'] = date if isinstance(date, str) else 'UNKNOWN'
    if (not isinstance(slot, dict) or not isinstance(slot.get('slot'), str)
            or slot.get('slot') not in ALLOWED_SLOTS
            or slot.get('model') != ALLOWED_SLOTS.get(slot.get('slot')) or slot.get('path') != 'nominal'):
        raise TermsStop('slot_not_in_r34_schedule', key)
    try:
        return _PREVIOUS.provide(slot, date, source_day, source_sha256)
    except _PREVIOUS.TermsStop as error:
        raise TermsStop(error.reason, error.key) from error
