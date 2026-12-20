"""Сохранить разрешенные метаданные четырех выпусков за 2019-2020."""

import argparse
import csv
import importlib.util
import io
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
PRIVATE = Path('/Users/asbolgov/Documents/ChatGPT/вкр/R16_TERRA_A_draft/private/inputs')
spec = importlib.util.spec_from_file_location('early_index_filter', HERE / 'filter_index_early.py')
f = importlib.util.module_from_spec(spec)
spec.loader.exec_module(f)


def build(repo, source):
    queue = (repo / 'research/hq_reviews/r16/terra_a.csv').read_bytes()
    mapping = (HERE / 'target_map.csv').read_bytes()
    pins_raw = (HERE / 'index_pins_early.json').read_bytes()
    pins = json.loads(pins_raw)
    records = list(csv.DictReader(io.StringIO(mapping.decode())))
    labels = {r['issuer_cik_candidate']: r['symbol_hint'] for r in records}
    result = []
    for year, quarter in sorted(f.ALLOWED):
        raw = (source / f'sec_index_{year}q{quarter}.idx').read_bytes()
        rows, _ = f.extract_validated(raw, queue, mapping, pins_raw, year, quarter)
        digest = next(r['sha256'] for r in pins['sources'] if r['year'] == year and r['quarter'] == quarter)
        for r in rows:
            result.append({'symbol_hint': labels[r['cik']], **r,
                           'source_quarter': f'{year}-Q{quarter}', 'source_sha256': digest})
    return sorted(result, key=lambda x: (x['symbol_hint'], x['filed_date'], x['filename']))


def encoded(rows):
    output = io.StringIO(newline='')
    writer = csv.DictWriter(output, fieldnames=['symbol_hint', 'cik', 'form', 'filed_date',
                                                'filename', 'source_quarter', 'source_sha256'], lineterminator='\n')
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
    data = encoded(rows)
    output = HERE / 'sec_index_early_extract.csv'
    if args.check and output.read_bytes() != data:
        raise ValueError('извлечение не совпало')
    if args.write:
        output.write_bytes(data)
    print('метаданные целевых отчетов:', len(rows), 'выпуски:', len({r['symbol_hint'] for r in rows}))


if __name__ == '__main__':
    main()
