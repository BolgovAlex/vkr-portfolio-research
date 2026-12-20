"""Оставить разрешенные выпуски в индексах SEC 2019-2020."""

import argparse
import csv
import hashlib
import io
import json
import re
from datetime import date

QUEUE_SHA256 = '99a59c469366d0c1ce740d65b0f67afd15be2382108668cc02f636df175249a2'
MAP_SHA256 = '86e1a957456dc2ed8b05b9403c5596216f1e836fa39b35ee472ce14acb3c1a3a'
PINS_SHA256 = 'cf88c29ba6a536ec7318b40e2dff5e2c680194ea1a874a2d0102df1f636c313f'
ALLOWED = {(2019, 1): {'LNT'}, (2019, 2): {'LNT'},
           (2020, 1): {'EXPD'}, (2020, 2): {'EXPD'}, (2020, 3): {'EXPD'},
           (2020, 4): {'BAX', 'BMY', 'CHD', 'CL', 'D', 'DG', 'DUK', 'EVRG', 'FE',
                       'GIS', 'ICE', 'JNJ', 'KMB', 'MCD', 'MRK', 'NI', 'O', 'ORCL',
                       'PM', 'PPL', 'RSG', 'T', 'TSN', 'VZ', 'WM', 'WMT', 'YUM'}}


def _filter_rows(raw, ciks, year, quarter):
    if (year, quarter) not in ALLOWED:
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
            day = date.fromisoformat(filed)
        except (ValueError, UnicodeDecodeError):
            discarded += 1
            continue
        if (day.isoformat() != filed or day.year != year or (day.month - 1) // 3 + 1 != quarter
                or form not in {'10-K', '10-Q'}
                or not re.fullmatch(r'edgar/data/' + re.escape(cik) + r'/[0-9]{10}-' + str(year)[-2:] + r'-[0-9]{6}\.txt', filename)):
            discarded += 1
            continue
        result.append({'cik': cik, 'form': form, 'filed_date': filed, 'filename': filename})
    return result, discarded


def extract_validated(raw, queue_raw, mapping_raw, pins_raw, year, quarter):
    if (hashlib.sha256(queue_raw).hexdigest() != QUEUE_SHA256
            or hashlib.sha256(mapping_raw).hexdigest() != MAP_SHA256
            or hashlib.sha256(pins_raw).hexdigest() != PINS_SHA256):
        raise ValueError('не совпал SHA-256 очереди, карты или манифеста')
    if (year, quarter) not in ALLOWED:
        raise ValueError('период вне задания')
    pins = json.loads(pins_raw)
    sources = [r for r in pins['sources'] if r['year'] == year and r['quarter'] == quarter]
    url = f'https://www.sec.gov/Archives/edgar/full-index/{year}/QTR{quarter}/master.idx'
    if (len(sources) != 1 or sources[0]['url'] != url or sources[0]['status'] != 200
            or hashlib.sha256(raw).hexdigest() != sources[0]['sha256']):
        raise ValueError('не совпал индекс SEC или период')
    queue = list(csv.DictReader(io.StringIO(queue_raw.decode('utf-8'))))
    mapping = list(csv.DictReader(io.StringIO(mapping_raw.decode('utf-8'))))
    if len(queue) != 108 or len(mapping) != 29:
        raise ValueError('не совпало покрытие очереди')
    for r in mapping:
        if {x['security_id'] for x in queue if x['prior_symbol'] == r['symbol_hint']} != {r['target_security_id']}:
            raise ValueError('не совпали CUSIP в очереди и карте')
    ciks = {r['issuer_cik_candidate'] for r in mapping if r['symbol_hint'] in ALLOWED[(year, quarter)]}
    if len(ciks) != len(ALLOWED[(year, quarter)]):
        raise ValueError('неверный список CIK')
    return _filter_rows(raw, ciks, year, quarter)


def synthetic_test():
    rows = [
        b'352541|TARGET|10-Q|2019-05-03|edgar/data/352541/0000352541-19-000053.txt',
        b'3525410|OTHER|10-Q|2019-05-03|edgar/data/3525410/0000352541-19-000053.txt',
        b'352541|TARGET|10-Q|2020-05-03|edgar/data/352541/0000352541-20-000053.txt',
        b'352541|TARGET|8-K|2019-05-03|edgar/data/352541/0000352541-19-000053.txt',
        b'352541|TARGET|10-Q|2019-02-03|edgar/data/352541/0000352541-19-000053.txt',
        b'352541|TARGET|10-Q|20190503|edgar/data/352541/0000352541-19-000053.txt',
    ]
    found, discarded = _filter_rows(b'\n'.join(rows), {'352541'}, 2019, 2)
    if len(found) != 1 or discarded != 5:
        raise AssertionError('фильтр не ограничил выпуск, период, форму или CIK')
    try:
        _filter_rows(rows[0], {'352541'}, 2022, 1)
    except ValueError:
        pass
    else:
        raise AssertionError('поздний период принят')
    print('PASS: одна запись, пять отброшены, поздний период отклонен')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--selftest', action='store_true')
    args = parser.parse_args()
    if not args.selftest:
        parser.error('укажите --selftest')
    synthetic_test()


if __name__ == '__main__':
    main()
