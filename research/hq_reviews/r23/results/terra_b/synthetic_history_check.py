#!/usr/bin/env python3
"""Восстановить первые версии искусственного теста и сверить их хеши"""
import hashlib
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
SEQUENCE = (
    ('synthetic_third_snapshot.patch', 'synthetic_third_attempt.json'),
    ('synthetic_second_grid.patch', 'synthetic_second_attempt.json'),
    ('synthetic_first_fixture.patch', 'synthetic_first_attempt.json'),
)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def expected(receipt):
    return json.loads((HERE / receipt).read_text(encoding='utf-8'))['test_sha256']


def reverse_patch(text, patch):
    current = text.splitlines(keepends=True)
    lines = patch.splitlines(keepends=True)
    if len(lines) < 3 or not lines[0].startswith('--- ') or not lines[1].startswith('+++ '):
        raise ValueError('неверный заголовок diff')
    result, current_pos, line_pos = [], 0, 2
    while line_pos < len(lines):
        match = re.match(r'^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@', lines[line_pos])
        if not match:
            raise ValueError('неверный заголовок фрагмента')
        start = int(match.group(3)) - 1
        count = int(match.group(4) or '1')
        if start < current_pos:
            raise ValueError('пересекающиеся фрагменты')
        result.extend(current[current_pos:start])
        current_pos = start
        consumed = 0
        line_pos += 1
        while line_pos < len(lines) and not lines[line_pos].startswith('@@ '):
            row = lines[line_pos]
            if not row or row[0] not in ' +-':
                raise ValueError('неверная строка diff')
            if row[0] in ' +':
                if current_pos >= len(current) or current[current_pos] != row[1:]:
                    raise ValueError('контекст diff не совпал')
                current_pos += 1
                consumed += 1
            if row[0] in ' -':
                result.append(row[1:])
            line_pos += 1
        if consumed != count:
            raise ValueError('размер фрагмента diff не совпал')
    result.extend(current[current_pos:])
    return ''.join(result)


def main():
    verified = []
    with TemporaryDirectory(prefix='r23-test-history-') as name:
        target = Path(name) / 'test.py'
        target.write_bytes((HERE / 'synthetic_test.py').read_bytes())
        if sha(target) != expected('synthetic_fourth_attempt.json'):
            raise ValueError('текущая версия теста не совпала с отчетом')
        verified.append('synthetic_fourth_attempt.json')
        for patch, receipt in SEQUENCE:
            previous = reverse_patch(target.read_text(encoding='utf-8'), (HERE / patch).read_text(encoding='utf-8'))
            target.write_text(previous, encoding='utf-8')
            if sha(target) != expected(receipt):
                raise ValueError('не восстановлена версия: ' + receipt)
            verified.append(receipt)
    print(json.dumps({'status': 'PASS', 'verified': verified}, ensure_ascii=False, sort_keys=True))


if __name__ == '__main__':
    main()
