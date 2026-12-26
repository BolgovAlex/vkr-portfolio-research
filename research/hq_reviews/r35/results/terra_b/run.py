"""Сборка проверок только для трех искусственных извещений R35"""

import csv
import hashlib
import json
from pathlib import Path
import sys
from types import ModuleType

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
R35 = 'research/hq_reviews/r35'
HANDOFF = f'{R35}/inputs/handoff.sha256'
SYNTHETIC = f'{R35}/inputs/synthetic.json'
FIXTURES = f'{R35}/fixtures.py'
PINS = {
    HANDOFF: '2917dadd1ff5b4233cdc79d8d17b007145532255ddc9f13ed270d7364d046168',
    SYNTHETIC: '3d204fc2f03effcf6736b55a0350908af25953b58b6663c7ae8c52d9cf5a2c6d',
    FIXTURES: '76588b020ba061055ba78d3f8b4b3f1cf2b32fff230af69a038767fdbb040974',
}
PAYMENT_ORDER = ('model', 'security_id', 'origin', 'planned', 'date', 'amount_usd', 'reference')
PAYMENT_FIELDS = set(PAYMENT_ORDER)
RESPONSE_FIELDS = {'status', 'reason', 'scope', 'authorization'}


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def read_pinned(root, path, digest):
    raw = (root / path).read_bytes()
    require(sha(raw) == digest, 'input_hash_mismatch:' + path)
    return raw


def checked_response(result, expected):
    require(isinstance(result, dict) and result.get('status') == expected
            and result.get('scope') == 'SYNTHETIC' and result.get('authorization') == 'NOT_GRANTED'
            and isinstance(result.get('reason'), str), 'provider_response_mismatch:' + expected)
    fields = RESPONSE_FIELDS | ({'payment'} if expected == 'PASS' else set())
    require(set(result) == fields, 'provider_response_fields_mismatch:' + expected)
    if expected == 'PASS':
        payment = result['payment']
        require(isinstance(payment, dict) and set(payment) == PAYMENT_FIELDS
                and all(isinstance(v, str) for v in payment.values()), 'provider_payment_fields_mismatch')
    return result


def calculate(root):
    """Проверить эталонные и измененные искусственные документы"""
    root = Path(root).resolve()
    require(HERE.parents[4] == root, 'repository_root_mismatch')
    raw_inputs = {path: read_pinned(root, path, digest) for path, digest in PINS.items()}
    handoff = {}
    for line in raw_inputs[HANDOFF].decode('utf-8').splitlines():
        digest, path = line.split('  ', 1)
        require(path not in handoff, 'duplicate_handoff_path')
        handoff[path] = digest
    require(handoff.get(SYNTHETIC) == PINS[SYNTHETIC], 'synthetic_pin_not_in_handoff')
    fixtures = ModuleType('r35_pinned_fixtures')
    fixtures.__file__ = str(root / FIXTURES)
    exec(compile(raw_inputs[FIXTURES], FIXTURES, 'exec'), fixtures.__dict__)
    document = json.loads(raw_inputs[SYNTHETIC])
    require(fixtures.encode(document) == raw_inputs[SYNTHETIC]
            and document['scope'] == 'SYNTHETIC' and document['authorization'] == 'NOT_GRANTED',
            'synthetic_input_mismatch')
    cases = document['cases']
    require(len(cases) == 3 and [c['right']['model'] for c in cases] == ['H', 'B', 'M'],
            'synthetic_case_coverage_mismatch')
    provider = ModuleType('r35_notice')
    provider.__file__ = str(HERE / 'notice.py')
    exec(compile((HERE / 'notice.py').read_bytes(), provider.__file__, 'exec'), provider.__dict__)
    input_versions = dict(PINS)
    for path, digest in provider.INPUT_PINS.items():
        require(path not in input_versions or input_versions[path] == digest, 'conflicting_input_hash:' + path)
        read_pinned(root, path, digest)
        input_versions[path] = digest
    notices = []
    for case in cases:
        raw = fixtures.encode(case['notice'])
        anchored = case['notice_sha256']
        require(sha(raw) == anchored, 'fixture_notice_hash_mismatch')
        answer = checked_response(provider.provide(case['right'], raw, anchored), 'PASS')
        expected = {name: case['notice'][name] for name in PAYMENT_FIELDS if name != 'date'}
        expected['date'] = case['notice']['paid_date']
        require(answer['payment'] == expected, 'provider_payment_content_mismatch')
        notices.append(dict(**{key: answer['payment'][key] for key in PAYMENT_ORDER},
                            status=answer['status'], reason=answer['reason'],
                            scope=answer['scope'], authorization=answer['authorization'], notice_sha256=anchored,
                            actual_credit='UNKNOWN', cash_available='UNKNOWN'))
    source = cases[0]
    source_right, source_notice = source['right'], source['notice']
    good_raw = fixtures.encode(source_notice)
    bad_amount = dict(source_notice, amount_usd='12.6')
    missing_amount = dict(source_notice)
    del missing_amount['amount_usd']
    foreign_id = dict(source_right, security_id='TEST.RIGHT.X')
    duplicate = b'{"amount_usd":"12.5",' + good_raw[1:]
    scenarios = [
        ('missing_notice', source_right, None, source['notice_sha256'], source['notice_sha256'], 'UNKNOWN'),
        ('changed_amount_rehashed', source_right, fixtures.encode(bad_amount), None, source['notice_sha256'], 'STOP'),
        ('other_right', cases[1]['right'], good_raw, source['notice_sha256'], cases[1]['notice_sha256'], 'STOP'),
        ('duplicate_json_field', source_right, duplicate, None, source['notice_sha256'], 'STOP'),
        ('missing_amount', source_right, fixtures.encode(missing_amount), None, source['notice_sha256'], 'STOP'),
        ('wrong_paid_date', source_right, fixtures.encode(dict(source_notice, paid_date='2020-03-02')),
         None, source['notice_sha256'], 'STOP'),
        ('wrong_scope', source_right, fixtures.encode(dict(source_notice, scope='EXTERNAL')),
         None, source['notice_sha256'], 'STOP'),
        ('unknown_right_key', foreign_id, good_raw, source['notice_sha256'], 'UNKNOWN', 'STOP'),
        ('other_reference', source_right, fixtures.encode(dict(source_notice, reference=cases[1]['notice']['reference'])),
         None, source['notice_sha256'], 'STOP'),
    ]
    refusals = []
    for name, right, raw, expected, anchored, status in scenarios:
        provided = sha(raw) if expected is None else expected
        result = checked_response(provider.provide(right, raw, provided), status)
        refusals.append(dict(case=name, status=result['status'], reason=result['reason'], scope=result['scope'],
                             authorization=result['authorization'], payment_present='NO',
                             supplied_sha256=provided, bytes_sha256=sha(raw) if raw is not None else 'UNKNOWN',
                             independent_notice_sha256=anchored))
    return dict(notices=notices, refusals=refusals,
                input_versions=[dict(path=path, sha256=value) for path, value in sorted(input_versions.items())])


def write(path, records):
    require(records and all(list(row) == list(records[0]) for row in records), 'invalid_output_schema:' + path.name)
    with path.open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(records[0]), lineterminator='\n')
        writer.writeheader()
        writer.writerows(records)


def main(root, output):
    result = calculate(root)
    out = Path(output)
    out.mkdir(parents=True, exist_ok=True)
    require(not any(out.iterdir()), 'output_directory_not_empty')
    for name in ('notices', 'refusals', 'input_versions'):
        write(out / (name + '.csv'), result[name])
    files = sorted(path for path in out.iterdir() if path.is_file())
    (out / 'output.sha256').write_text(''.join(f'{sha(path.read_bytes())}  {path.name}\n' for path in files),
                                        encoding='utf-8')
    print('PASS: 3 искусственных извещения, 9 отрицательных проверок, FE остается STOP')


if __name__ == '__main__':
    if len(sys.argv) != 3:
        raise SystemExit('usage: run.py REPOSITORY_ROOT OUTPUT_DIRECTORY')
    main(sys.argv[1], sys.argv[2])
