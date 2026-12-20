"""Оставить в квартальном индексе SEC только допустимые выпуски и даты."""

import argparse
import csv
import hashlib
import io
import json
import re
from datetime import date

QUEUE_SHA256 = '99a59c469366d0c1ce740d65b0f67afd15be2382108668cc02f636df175249a2'
MAP_SHA256 = '86e1a957456dc2ed8b05b9403c5596216f1e836fa39b35ee472ce14acb3c1a3a'
PINS_SHA256 = '0aa666398c5287f262422731d80e533a5933f068a141729c2a05b1cbc9a5d7e0'


def _filter_rows(raw, ciks, year, quarter):
    if year != 2021 or quarter not in (1, 2, 3, 4):
        raise ValueError('период вне задания')
    result, discarded = [], 0
    target_bytes = {value.encode('ascii') for value in ciks}
    for line in raw.splitlines():
        parts = line.split(b'|')
        if len(parts) != 5 or parts[0] not in target_bytes:
            discarded += 1
            continue
        try:
            cik, form, filed, filename = (parts[i].decode('ascii') for i in (0, 2, 3, 4))
            d = date.fromisoformat(filed)
        except (ValueError, UnicodeDecodeError):
            discarded += 1
            continue
        if (d.isoformat() != filed or d.year != year or (d.month - 1) // 3 + 1 != quarter
                or form not in {'10-K', '10-Q'}
                or not re.fullmatch(r'edgar/data/' + re.escape(cik) + r'/[0-9]{10}-21-[0-9]{6}\.txt', filename)):
            discarded += 1
            continue
        result.append({'cik': cik, 'form': form, 'filed_date': filed, 'filename': filename})
    return result, discarded


def extract_validated(raw, queue_raw, mapping_raw, pins_raw, year, quarter):
    if (hashlib.sha256(queue_raw).hexdigest() != QUEUE_SHA256
            or hashlib.sha256(mapping_raw).hexdigest() != MAP_SHA256
            or hashlib.sha256(pins_raw).hexdigest() != PINS_SHA256):
        raise ValueError('не совпал SHA-256 очереди, списка CIK или манифеста индексов')
    pins = json.loads(pins_raw)
    sources = [r for r in pins['sources'] if r['quarter'] == quarter]
    expected_url = f'https://www.sec.gov/Archives/edgar/full-index/{year}/QTR{quarter}/master.idx'
    if (pins['year'] != year or len(sources) != 1 or sources[0]['url'] != expected_url
            or sources[0]['status'] != 200 or hashlib.sha256(raw).hexdigest() != sources[0]['sha256']):
        raise ValueError('не совпал индекс SEC или его период')
    queue = list(csv.DictReader(io.StringIO(queue_raw.decode('utf-8'))))
    mapping = list(csv.DictReader(io.StringIO(mapping_raw.decode('utf-8'))))
    if (len(queue) != 108 or len(mapping) != 29
            or {r['symbol_hint'] for r in mapping} != {r['prior_symbol'] for r in queue}):
        raise ValueError('не совпало покрытие очереди')
    for r in mapping:
        if {x['security_id'] for x in queue if x['prior_symbol'] == r['symbol_hint']} != {r['target_security_id']}:
            raise ValueError('не совпали CUSIP в очереди и карте')
    ciks = {r['issuer_cik_candidate'] for r in mapping if r['symbol_hint'] not in {'LNT', 'EXPD'}}
    if len(ciks) != 27:
        raise ValueError('неверный список CIK 2021')
    return _filter_rows(raw, ciks, year, quarter)


def synthetic_test():
    samples = [
        '732712|VERIZON|10-Q|2021-10-26|edgar/data/732712/0000732712-21-000054.txt',
        '7327120|OTHER|10-Q|2021-10-26|edgar/data/7327120/0000732712-21-000054.txt',
        '732712|VERIZON|10-Q|2022-10-26|edgar/data/732712/0000732712-22-000054.txt',
        '732712|VERIZON|8-K|2021-10-26|edgar/data/732712/0000732712-21-000054.txt',
        '732712|VERIZON|10-Q|2021-07-26|edgar/data/732712/0000732712-21-000054.txt',
        '732712|VERIZON|10-Q|2021-10-26|edgar/data/1/0000732712-21-000054.txt',
        '732712|VERIZON|10-Q|20211026|edgar/data/732712/0000732712-21-000054.txt',
        '732712|VERIZON|10-Q|2021-W43-2|edgar/data/732712/0000732712-21-000054.txt',
        '732712|VERIZON|10-Q|2021-10-26|edgar/data/732712/٠٠٠٠٧٣٢٧١٢-21-000054.txt',
    ]
    found, discarded = _filter_rows(('\n'.join(samples) + '\n').encode(), {'732712'}, 2021, 4)
    if len(found) != 1 or discarded != 8:
        raise AssertionError('фильтр не ограничил выпуск, период, форму или CIK')
    for year, quarter in [(2022, 1), (2021, 5)]:
        try:
            _filter_rows(samples[0].encode(), {'732712'}, year, quarter)
        except ValueError:
            continue
        raise AssertionError('поздний или неверный период принят')
    print('PASS: одна запись, восемь отброшены, неверные периоды отклонены')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--selftest', action='store_true')
    args = parser.parse_args()
    if not args.selftest:
        parser.error('укажите --selftest')
    synthetic_test()


if __name__ == '__main__':
    main()
