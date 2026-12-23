"""Изолированный пример передачи одного результата R28 в resolve R29."""

import base64
import hashlib
import json
import re
import sys
from pathlib import Path


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import conditions


def load_call(path, pin_path):
    """Восстановить байты из JSON и взять закрепленный SHA из отдельного файла."""
    document = json.loads(Path(path).read_bytes())
    expected = Path(pin_path).read_text(encoding='ascii').strip()
    if not re.fullmatch(r'[0-9a-f]{64}', expected):
        raise ValueError('invalid_external_evidence_sha256')
    if set(document) != {'slot', 'before', 'result', 'evidence_b64', 'evidence_sha256'}:
        raise ValueError('invalid_example_schema')
    evidence = base64.b64decode(document['evidence_b64'], validate=True)
    if hashlib.sha256(evidence).hexdigest() != expected or document['evidence_sha256'] != expected:
        raise ValueError('external_evidence_sha256_mismatch')
    result = dict(document['result'])
    if 'checkpoint' in result or 'checkpoint_b64' not in result:
        raise ValueError('invalid_checkpoint_encoding')
    encoded = result.pop('checkpoint_b64')
    result['checkpoint'] = None if encoded is None else base64.b64decode(encoded, validate=True)
    return dict(slot=document['slot'], before=document['before'], result=result,
                evidence=evidence, evidence_sha256=expected)


def demonstrate(root, document, pin):
    args = load_call(document, pin)
    rows = conditions.resolve(root, **args)
    result = args['result']
    digest = conditions.result_sha256(result)
    if not rows or any(row['result_sha256'] != digest for row in rows):
        raise ValueError('result_and_separate_events_not_bound')
    if (args['slot']['authorization'] != 'NOT_GRANTED' or result['status'] != 'CONDITIONAL'
            or any(row['scope'] != 'SYNTHETIC' or row['source_status'] != 'STOP'
                   or row['action_status'] != 'CONDITIONAL'
                   or row['action'] != 'SKIP_NEW_ACCRUAL_CONDITIONAL' for row in rows)):
        raise ValueError('unexpected_example_scope_or_authorization')
    return dict(conditions=rows, result_sha256=digest, events=result['events'],
                event_terms=result['event_terms'], authorization='NOT_GRANTED',
                actual_cash_available=result['actual_cash_available'])


def main(argv):
    if len(argv) != 4:
        raise SystemExit('usage: example.py ROOT EXAMPLE_JSON EXTERNAL_EVIDENCE_SHA256_FILE')
    print(json.dumps(demonstrate(argv[1], argv[2], argv[3]), ensure_ascii=False,
                     sort_keys=True, indent=2))


if __name__ == '__main__':
    main(sys.argv)
