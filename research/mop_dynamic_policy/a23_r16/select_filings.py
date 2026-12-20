"""Выбрать SEC-отчеты по календарю закрепленных ключей."""

import argparse
import csv
import hashlib
import io
import re
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
QUEUE_SHA = '99a59c469366d0c1ce740d65b0f67afd15be2382108668cc02f636df175249a2'
INDEX_2021_SHA = 'a10388508cdbc1b29f8d40b038a458056246d9e4b9d2730be73e26246e90adf7'
INDEX_EARLY_SHA = 'c02967026abe5ceb01e3732b6e22450afd2c3283cbb5279fc1df0be595df651d'
MAP_SHA = '86e1a957456dc2ed8b05b9403c5596216f1e836fa39b35ee472ce14acb3c1a3a'


def load(path, digest):
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError(f'не совпал SHA-256: {path.name}')
    return list(csv.DictReader(io.StringIO(raw.decode('utf-8'), newline='')))


def select(queue, filings, mapping):
    ciks = {r['symbol_hint']: r['issuer_cik_candidate'] for r in mapping}
    if len(ciks) != 29 or set(ciks) != {r['prior_symbol'] for r in queue}:
        raise ValueError('не совпала карта выпусков')
    for r in mapping:
        if {q['security_id'] for q in queue if q['prior_symbol'] == r['symbol_hint']} != {r['target_security_id']}:
            raise ValueError('не совпали CUSIP очереди и карты')
    by_symbol = defaultdict(list)
    for r in filings:
        expected = ciks.get(r['symbol_hint'])
        if (not expected or r['cik'] != expected
                or not re.fullmatch(r'edgar/data/' + re.escape(expected) + r'/[0-9]{10}-(?:19|20|21)-[0-9]{6}\.txt', r['filename'])):
            raise ValueError('не совпали тикер, CIK и путь SEC')
        by_symbol[r['symbol_hint']].append(r)
    chosen, coverage = {}, []
    for q in queue:
        candidates = by_symbol[q['prior_symbol']]
        before = [r for r in candidates if r['filed_date'] <= q['lag']]
        previous = max(before, key=lambda x: (x['filed_date'], x['filename'])) if before else None
        coverage.append({**q, 'prior_filing_date': previous['filed_date'] if previous else '',
                         'prior_filing_path': previous['filename'] if previous else '',
                         'prior_filing_status': 'candidate_not_independent_identity' if previous else 'unknown_no_prior_in_indexes'})
        if previous:
            key = (previous['symbol_hint'], previous['filename'])
            chosen.setdefault(key, {'record': previous, 'reasons': set()})['reasons'].add('prior_to:' + q['signal'])
        for r in candidates:
            stages = [stage for stage in ('lag', 'signal', 'execution') if q[stage] == r['filed_date']]
            if stages:
                key = (r['symbol_hint'], r['filename'])
                chosen.setdefault(key, {'record': r, 'reasons': set()})['reasons'].update(
                    'exact:' + stage + ':' + r['filed_date'] for stage in stages)
    selected = [{**entry['record'], 'selection_reason': ';'.join(sorted(entry['reasons']))}
                for entry in chosen.values()]
    return sorted(selected, key=lambda x: (x['symbol_hint'], x['filed_date'], x['filename'])), coverage


def encoded(rows):
    if not rows:
        raise ValueError('пустая таблица')
    out = io.StringIO(newline='')
    writer = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator='\n')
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
    mapping = load(HERE / 'target_map.csv', MAP_SHA)
    filings = load(HERE / 'sec_index_extract.csv', INDEX_2021_SHA)
    filings += load(HERE / 'sec_index_early_extract.csv', INDEX_EARLY_SHA)
    selected, coverage = select(queue, filings, mapping)
    if len(coverage) != 108:
        raise ValueError('изменилось покрытие')
    for name, rows in [('filing_selection.csv', selected), ('filing_coverage.csv', coverage)]:
        data = encoded(rows)
        target = HERE / name
        if args.check and target.read_bytes() != data:
            raise ValueError(f'выбор источников не совпал: {name}')
        if args.write:
            target.write_bytes(data)
        print(name, 'строк:', len(rows), 'SHA-256:', hashlib.sha256(data).hexdigest())
    print('выпуски:', len({r['symbol_hint'] for r in selected}),
          'ключи без предсигнального кандидата:', sum(not r['prior_filing_path'] for r in coverage))


if __name__ == '__main__':
    main()
