"""Прием только закрепленных искусственных извещений R35"""

from datetime import date
from decimal import Decimal, InvalidOperation
import hashlib
import json
from pathlib import Path
from types import MappingProxyType, ModuleType


HANDOFF = 'research/hq_reviews/r35/inputs/handoff.sha256'
SYNTHETIC = 'research/hq_reviews/r35/inputs/synthetic.json'
FIXTURES = 'research/hq_reviews/r35/fixtures.py'
INPUT_PINS = MappingProxyType({
    HANDOFF: '2917dadd1ff5b4233cdc79d8d17b007145532255ddc9f13ed270d7364d046168',
    SYNTHETIC: '3d204fc2f03effcf6736b55a0350908af25953b58b6663c7ae8c52d9cf5a2c6d',
    FIXTURES: '76588b020ba061055ba78d3f8b4b3f1cf2b32fff230af69a038767fdbb040974',
})
RIGHT_FIELDS = frozenset(('scope', 'model', 'security_id', 'origin', 'planned', 'amount_usd'))
NOTICE_FIELDS = RIGHT_FIELDS | frozenset(('kind', 'paid_date', 'reference'))
ALLOWED = frozenset(('TEST.RIGHT.H', 'TEST.RIGHT.B', 'TEST.RIGHT.M'))


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _pairs(items):
    output = {}
    for key, value in items:
        if key in output:
            raise ValueError('duplicate_json_field')
        output[key] = value
    return output


def _decode(raw):
    return json.loads(raw.decode('utf-8'), object_pairs_hook=_pairs,
                      parse_constant=lambda value: (_ for _ in ()).throw(ValueError('nonfinite_json_number')))


def _hex(value):
    return type(value) is str and len(value) == 64 and all(ch in '0123456789abcdef' for ch in value)


def _valid_date(value):
    try:
        return type(value) is str and date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def _valid_amount(value):
    if type(value) is not str or not value or value.strip() != value:
        return False
    try:
        amount = Decimal(value)
    except (InvalidOperation, ValueError):
        return False
    return amount.is_finite() and amount >= 0 and all(ch in '0123456789.' for ch in value)


def _registry():
    """Загрузить три записи из независимо закрепленного файла"""
    root = Path(__file__).resolve().parents[5]
    blobs = {}
    for path, digest in INPUT_PINS.items():
        raw = (root / path).read_bytes()
        if sha(raw) != digest:
            raise ValueError('input_hash_mismatch:' + path)
        blobs[path] = raw
    handoff = {}
    for line in blobs[HANDOFF].decode('utf-8').splitlines():
        digest, path = line.split('  ', 1)
        if not _hex(digest) or path in handoff or Path(path).is_absolute() or '..' in Path(path).parts:
            raise ValueError('invalid_handoff')
        handoff[path] = digest
    if handoff.get(SYNTHETIC) != INPUT_PINS[SYNTHETIC]:
        raise ValueError('synthetic_not_pinned_by_handoff')
    fixtures = ModuleType('r35_pinned_fixtures')
    fixtures.__file__ = str(root / FIXTURES)
    exec(compile(blobs[FIXTURES], FIXTURES, 'exec'), fixtures.__dict__)
    doc = _decode(blobs[SYNTHETIC])
    if (type(doc) is not dict or fixtures.encode(doc) != blobs[SYNTHETIC]
            or set(doc) != {'authorization', 'cases', 'opening_cash_usd', 'orders', 'positions',
                            'scope', 'session', 'start'}
            or doc['authorization'] != 'NOT_GRANTED' or doc['scope'] != 'SYNTHETIC'
            or doc['start'] != '2020-02-28' or doc['session'] != '2020-03-02'
            or doc['opening_cash_usd'] != '100' or doc['orders'] != [] or doc['positions'] != []
            or type(doc['cases']) is not list or len(doc['cases']) != 3):
        raise ValueError('invalid_synthetic_inventory')
    cases, references = {}, set()
    for case in doc['cases']:
        if type(case) is not dict or set(case) != {'right', 'notice', 'notice_sha256'}:
            raise ValueError('invalid_synthetic_case')
        right, notice, digest = case['right'], case['notice'], case['notice_sha256']
        if (type(right) is not dict or set(right) != RIGHT_FIELDS or any(type(v) is not str for v in right.values())
                or right['scope'] != 'SYNTHETIC' or right['model'] not in ('H', 'B', 'M')
                or right['security_id'] != 'TEST.RIGHT.' + right['model'] or right['security_id'] in cases
                or not _valid_date(right['origin']) or not _valid_date(right['planned'])
                or right['origin'] > right['planned'] or not _valid_amount(right['amount_usd'])):
            raise ValueError('invalid_synthetic_right')
        if (type(notice) is not dict or set(notice) != NOTICE_FIELDS
                or any(type(v) is not str for v in notice.values())
                or any(notice[name] != right[name] for name in RIGHT_FIELDS)
                or notice['kind'] != 'TEST_PAYMENT' or notice['paid_date'] != right['planned']
                or notice['reference'] != 'TEST.REF.' + right['model'] or notice['reference'] in references
                or not _hex(digest) or sha(fixtures.encode(notice)) != digest):
            raise ValueError('invalid_synthetic_notice')
        references.add(notice['reference'])
        cases[right['security_id']] = (MappingProxyType(right), MappingProxyType(notice), digest)
    if set(cases) != ALLOWED:
        raise ValueError('incomplete_synthetic_cases')
    return MappingProxyType(cases), fixtures.encode


def _result(status, reason, payment=None):
    result = dict(status=status, reason=reason, scope='SYNTHETIC', authorization='NOT_GRANTED')
    if payment is not None:
        result['payment'] = payment
    return result


def provide(right, raw, expected_sha256):
    """Проверить искусственное право и независимый хеш его извещения"""
    try:
        cases, encode = _registry()
    except OSError:
        return _result('STOP', 'pinned_inventory_unavailable')
    except (UnicodeError, ValueError, TypeError, KeyError):
        return _result('STOP', 'pinned_inventory_error')
    if type(right) is not dict or set(right) != RIGHT_FIELDS or any(type(v) is not str for v in right.values()):
        return _result('STOP', 'invalid_right_schema')
    candidate = cases.get(right['security_id'])
    if candidate is None or right != candidate[0]:
        return _result('STOP', 'right_not_in_pinned_inventory')
    if not _hex(expected_sha256) or expected_sha256 != candidate[2]:
        return _result('STOP', 'independent_notice_pin_mismatch')
    if raw is None:
        return _result('UNKNOWN', 'notice_missing')
    if type(raw) is not bytes:
        return _result('STOP', 'invalid_notice_bytes')
    if sha(raw) != expected_sha256:
        return _result('STOP', 'notice_hash_mismatch')
    try:
        notice = _decode(raw)
    except (UnicodeError, ValueError, TypeError):
        return _result('STOP', 'invalid_notice_json')
    if type(notice) is not dict or set(notice) != NOTICE_FIELDS or any(type(v) is not str for v in notice.values()):
        return _result('STOP', 'invalid_notice_schema')
    if encode(notice) != raw:
        return _result('STOP', 'noncanonical_notice')
    if notice != candidate[1]:
        return _result('STOP', 'notice_not_in_pinned_inventory')
    payment = {name: notice[name] for name in ('model', 'security_id', 'origin', 'planned')}
    payment.update(date=notice['paid_date'], amount_usd=notice['amount_usd'], reference=notice['reference'])
    return _result('PASS', 'pinned_synthetic_notice', payment)
