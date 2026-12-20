"""Сохранить только разрешенные CUSIP и классы из двух списков SEC."""

import argparse
import csv
import hashlib
import importlib.util
import io
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
PRIVATE = Path('/Users/asbolgov/Documents/ChatGPT/вкр/R16_TERRA_A_draft/private/inputs')
spec = importlib.util.spec_from_file_location('safe_13f', HERE / 'filter_13f.py')
f = importlib.util.module_from_spec(spec)
spec.loader.exec_module(f)


def build(repo, source):
    queue = (repo / 'research/hq_reviews/r16/terra_a.csv').read_bytes()
    result = []
    for quarter in ('Q1', 'Q3'):
        period = '2021-' + quarter
        raw = (source / f'sec13f_{quarter.lower()}.txt').read_bytes()
        rows, _ = f.extract_validated(raw, queue, period)
        for cusip in sorted(rows):
            record = rows[cusip]
            result.append({'security_id': 'CUSIP.' + cusip, 'issuer': record['issuer'],
                           'class': record['class'], 'period': period, 'line': record['line'],
                           'source_sha256': hashlib.sha256(raw).hexdigest()})
    return result


def encoded(rows):
    output = io.StringIO(newline='')
    writer = csv.DictWriter(output, fieldnames=['security_id', 'issuer', 'class', 'period', 'line',
                                                'source_sha256'], lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue().encode('utf-8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', type=Path, default=REPO)
    parser.add_argument('--source', type=Path, default=PRIVATE)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--write', action='store_true')
    action.add_argument('--check', action='store_true')
    args = parser.parse_args()
    f.synthetic_test()
    rows = build(args.repo, args.source)
    if len(rows) != 54 or len({r['security_id'] for r in rows}) != 27:
        raise ValueError('неполное покрытие')
    raw = encoded(rows)
    output = HERE / 'sec13f_extract.csv'
    if args.check and output.read_bytes() != raw:
        raise ValueError('извлечение не совпало')
    if args.write:
        output.write_bytes(raw)
    print('целевых записей:', len(rows), 'выпуски:', len({r['security_id'] for r in rows}))


if __name__ == '__main__':
    main()
