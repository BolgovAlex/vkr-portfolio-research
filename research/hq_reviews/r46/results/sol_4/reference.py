"""Сверка с таблицей штаба после фиксации самостоятельных распределений"""

import hashlib
import json

from source import BASE, PINS, SCOPE, Stop, csv_table, integer, pinned_bytes, require


REFERENCE = 'research/hq_reviews/r46/inputs/slices.csv'
REFERENCE_PINS = {REFERENCE: 'ca455182f818043d256d85ce09c1982501e1d3e79d86535b83ae498ab4aab159'}
REFERENCE_FIELDS = ('case', 'model', 'security_id', 'level', 'price_cents', 'signed_qty', 'scope')
KEY = ('case', 'model', 'security_id', 'level')
VALUES = ('price_cents', 'signed_qty', 'scope')


def read_artifact(out, name):
    try:
        return (out / name).read_bytes()
    except OSError as error:
        raise Stop('independent artifact unavailable', {'artifact': name}) from error


def lock(out, artifacts):
    raw = read_artifact(out, 'independent.json')
    try:
        manifest = json.loads(raw)
    except (ValueError, UnicodeError) as error:
        raise Stop('invalid independent manifest', {'artifact': 'independent.json'}) from error
    require(isinstance(manifest, dict) and manifest.get('base_commit') == BASE
            and manifest.get('scope') == SCOPE and manifest.get('reference_read') is False
            and manifest.get('orders') == 287 and manifest.get('levels') == 1148
            and manifest.get('input_sha256') == PINS, 'invalid independent manifest', {'artifact': 'independent.json'})
    hashes = manifest.get('output_sha256')
    if not isinstance(hashes, dict) or set(hashes) != set(artifacts):
        raise Stop('incomplete independent artifact manifest', {'artifact': 'independent.json'})
    levels = None
    for name in artifacts:
        content = read_artifact(out, name)
        require(hashlib.sha256(content).hexdigest() == hashes[name], 'independent artifact SHA mismatch', {'artifact': name})
        if name == 'levels.csv':
            levels = content
    require(levels is not None, 'independent level distributions are missing', {'artifact': 'levels.csv'})
    return manifest, hashlib.sha256(raw).hexdigest(), levels


def keyed_values(rows, label):
    output = {}
    for row in rows:
        key = tuple(row[name] for name in KEY[:-1]) + (integer(row['level'], {'path': label, **row}),)
        require(key not in output, 'duplicate level key', {'path': label, **dict(zip(KEY, key, strict=True))})
        output[key] = {field: row[field] for field in VALUES}
    return output


def compare_rows(independent, reference):
    left = keyed_values(independent, 'levels.csv')
    right = keyed_values(reference, REFERENCE)
    matched = zero_levels = 0
    for key in sorted(left.keys() | right.keys()):
        actual, expected = left.get(key), right.get(key)
        if actual is None or expected is None or actual != expected:
            return dict(status='STOP', matched_levels=matched, matched_zero_levels=zero_levels,
                        first_key=dict(zip(KEY, key, strict=True)), independent=actual, reference=expected,
                        reason='missing level key' if actual is None or expected is None else 'level values differ')
        matched += 1
        zero_levels += int(actual['signed_qty'] == '0')
    return dict(status='PASS', matched_levels=matched, matched_zero_levels=zero_levels, first_key=None)


def check(root, out, artifacts, level_fields):
    manifest = None
    context = {'scope': SCOPE, 'reference_path': REFERENCE, 'reference_sha256': None,
               'independent_manifest_sha256': None}
    try:
        manifest, digest, levels = lock(out, artifacts)
        context['independent_manifest_sha256'] = digest
        independent = csv_table(levels, level_fields, 'levels.csv')
        require(len(independent) == manifest['levels'], 'invalid independent level count', {'artifact': 'levels.csv'})
        raw, context['reference_sha256'] = pinned_bytes(root, REFERENCE, REFERENCE_PINS)
        reference = csv_table(raw, REFERENCE_FIELDS, REFERENCE)
        result = compare_rows(independent, reference)
        if result['status'] == 'PASS' and manifest['unknown_orders'] != 0:
            result.update(status='STOP', reason='unresolved independent orders')
        result.update(independent_levels=len(independent), reference_levels=len(reference))
    except Stop as error:
        result = dict(status='STOP', first_key=error.key, reason=str(error))
    return {**context, **result}, manifest
