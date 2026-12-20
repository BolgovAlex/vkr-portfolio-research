"""Проверить метаданные SEC в закрепленных подачах без вывода текста."""

import argparse
import csv
import hashlib
import io
import json
import re
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
PRIVATE = Path('/Users/asbolgov/Documents/ChatGPT/вкр/R16_TERRA_A_draft/private/filings')
QUEUE_SHA = '99a59c469366d0c1ce740d65b0f67afd15be2382108668cc02f636df175249a2'
MAP_SHA = '86e1a957456dc2ed8b05b9403c5596216f1e836fa39b35ee472ce14acb3c1a3a'
SELECTION_SHA = '9531149d8ac8ab18a135139bed9d049122d0a397150754e7a5a2fc2601838d9a'
PINS_SHA = 'e33b520649dced3b0eebeba42fde1825550051264befdcf1746fd2f6f11d1ddb'


def checked(path, expected):
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError(f'не совпал SHA-256: {path.name}')
    return raw


def metadata(raw, cik, accession, form, filed_date):
    if not re.fullmatch(r'20(?:19|20|21)-[0-9]{2}-[0-9]{2}', filed_date):
        raise ValueError('период вне задания')
    start = raw.find(b'<SEC-HEADER>')
    end = raw.find(b'</SEC-HEADER>')
    if start < 0 or end < start or end - start > 1024 * 1024:
        raise ValueError('заголовок SEC не найден')
    header = raw[start:end].decode('ascii', errors='ignore')
    def field(pattern):
        values = re.findall(pattern, header, flags=re.I | re.M)
        return values[0] if len(set(values)) == 1 else ''
    got_accession = field(r'^\s*ACCESSION NUMBER:\s*([0-9]{10}-[0-9]{2}-[0-9]{6})\s*$')
    got_form = field(r'^\s*CONFORMED SUBMISSION TYPE:\s*(10-[KQ])\s*$')
    got_date = field(r'^\s*FILED AS OF DATE:\s*([0-9]{8})\s*$')
    ciks = {str(int(x)) for x in re.findall(r'^\s*CENTRAL INDEX KEY:\s*([0-9]+)\s*$', header, flags=re.I | re.M)}
    acceptance = field(r'<ACCEPTANCE-DATETIME>\s*([0-9]{14})')
    if (got_accession != accession or got_form != form or got_date != filed_date.replace('-', '') or cik not in ciks):
        raise ValueError('не совпали CIK, accession, форма или дата SEC')
    if acceptance:
        parsed = datetime.strptime(acceptance, '%Y%m%d%H%M%S').replace(tzinfo=ZoneInfo('America/New_York'))
        if parsed.year > 2021:
            raise ValueError('позднее время приема')
        acceptance = parsed.isoformat()
    return acceptance


def synthetic_test():
    header = (b'<SEC-HEADER>\nACCESSION NUMBER: 0000732712-21-000054\n'
              b'CONFORMED SUBMISSION TYPE: 10-Q\nFILED AS OF DATE: 20211026\n'
              b'CENTRAL INDEX KEY: 0000732712\n<ACCEPTANCE-DATETIME>20211026163000\n</SEC-HEADER>')
    if not metadata(header, '732712', '0000732712-21-000054', '10-Q', '2021-10-26'):
        raise AssertionError('не прочитано время')
    for cik, accession, form, filed in [('1', '0000732712-21-000054', '10-Q', '2021-10-26'),
                                        ('732712', '0000732712-21-000055', '10-Q', '2021-10-26'),
                                        ('732712', '0000732712-21-000054', '10-K', '2021-10-26'),
                                        ('732712', '0000732712-21-000054', '10-Q', '2022-10-26')]:
        try:
            metadata(header, cik, accession, form, filed)
        except ValueError:
            continue
        raise AssertionError('принята подмена метаданных')
    print('PASS: метаданные и четыре подмены')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--selftest', action='store_true')
    args = parser.parse_args()
    if not args.selftest:
        parser.error('укажите --selftest')
    synthetic_test()


if __name__ == '__main__':
    main()
