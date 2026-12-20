"""Выбрать источники по датам очереди, не по торговому результату."""

import argparse
import csv
import hashlib
import io
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
QUEUE_SHA = '99a59c469366d0c1ce740d65b0f67afd15be2382108668cc02f636df175249a2'
INDEX_SHA = 'a10388508cdbc1b29f8d40b038a458056246d9e4b9d2730be73e26246e90adf7'


def load(path, digest):
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError(f'не совпал SHA-256: {path.name}')
    return list(csv.DictReader(io.StringIO(raw.decode('utf-8'), newline='')))


def select(queue, filings):
    groups = defaultdict(list)
    for r in queue:
        if r['year'] == '2021':
            groups[r['prior_symbol']].append(r)
    result = []
    for symbol in sorted(groups):
        records = [r for r in filings if r['symbol_hint'] == symbol]
        last_signal = max(r['signal'] for r in groups[symbol])
        prior = [r for r in records if r['filed_date'] < last_signal]
        chosen = max(prior, key=lambda x: (x['filed_date'], x['filename'])) if prior else None
        for r in records:
            matches = sorted({stage + ':' + q[stage] for q in groups[symbol]
                              for stage in ('lag', 'signal', 'execution') if q[stage] == r['filed_date']})
            reasons = matches + (['latest_before_last_signal'] if r is chosen else [])
            if reasons:
                result.append({**r, 'selection_reason': ';'.join(reasons)})
    return sorted(result, key=lambda x: (x['symbol_hint'], x['filed_date'], x['filename']))


def encoded(rows):
    out = io.StringIO(newline='')
    columns = ['symbol_hint', 'cik', 'form', 'filed_date', 'filename',
               'source_quarter', 'source_sha256', 'selection_reason']
    writer = csv.DictWriter(out, fieldnames=columns, lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue().encode('utf-8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--write', action='store_true')
    action.add_argument('--check', action='store_true')
    args = parser.parse_args()
    queue = load(REPO / 'research/hq_reviews/r16/terra_a.csv', QUEUE_SHA)
    filings = load(HERE / 'sec_index_extract.csv', INDEX_SHA)
    rows = select(queue, filings)
    if len({r['symbol_hint'] for r in rows}) != 27:
        raise ValueError('нет выбранного источника для каждого выпуска')
    data = encoded(rows)
    output = HERE / 'filing_selection.csv'
    if args.check and output.read_bytes() != data:
        raise ValueError('выбор источников не совпал')
    if args.write:
        output.write_bytes(data)
    print('выбрано отчетов:', len(rows), 'выпуски:', len({r['symbol_hint'] for r in rows}))


if __name__ == '__main__':
    main()
