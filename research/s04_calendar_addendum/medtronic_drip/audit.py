"""Сверить даты плана Medtronic с двумя календарями T+3."""

from argparse import ArgumentParser
from bisect import bisect_right
from collections import Counter
import csv
from datetime import datetime
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import re


HERE = Path(__file__).resolve().parent
CALENDARS = HERE.parents[1] / 's04_next'
SOURCE_URL = (
    'https://filecache.investorroom.com/mr5ir_medtronic/399/'
    'MDT%20-%20Direct%20Purchase%20Dividend%20Reinvestment%20Purchase%20Price%20History'
    '%20dtd%208-25-22_76984851%281%29.pdf'
)
SOURCE_SHA256 = 'c76979078ec7fa6798a09ee6248e3a09a8bb74d998240591ca0675a955dd2902'
SOURCE_PAGES = (8, 9, 10, 11)
PURCHASE_YEARS = (2012, 2013, 2014)
CALENDAR_SHA256 = {
    'daily_calendar.csv': 'ac418f9cb54e62f3a564afd55d7103c262cd6fbeb1862c35b2d7304f6420cdf4',
    'trade_dates.csv': 'a0eb6a4a46232248f6f8de2b0b38444ba2f48855eac643f4fd013238b40ec62a',
}
HOLIDAYS = ('2012-10-08', '2012-11-12', '2013-10-14', '2014-11-11')
RAW_FIELDS = ('physical_page', 'purchase_raw', 'settlement_raw', 'price_raw')
CALCULATED_FIELDS = ('candidate_t3', 'xnys_t3', 'result', 'calendar_difference_days')
RESULTS = ('both', 'candidate_only', 'xnys_only', 'neither', 'invalid')
SOURCE_ROW = re.compile(
    r'^\s*(\d{1,2}/\d{1,2}/(20\d{2}))\s+'
    r'(\d{1,2}/\d{1,2}/20\d{2})\s+(\d+\.\d{4})\s*\$\s*$'
)


def verify_hash(path, expected):
    observed = sha256(path.read_bytes()).hexdigest()
    if observed != expected:
        raise ValueError(f'Отличается SHA-256 файла {path.name}: {observed}')


def read_csv(path):
    with path.open(encoding='utf-8', newline='') as stream:
        return list(csv.DictReader(stream))


def extract_rows(path):
    from pypdf import PdfReader

    verify_hash(path, SOURCE_SHA256)
    document = PdfReader(path)
    if len(document.pages) != 23:
        raise ValueError('Изменилось число страниц Medtronic')
    for physical_page in SOURCE_PAGES:
        page = document.pages[physical_page - 1]
        for line in page.extract_text(extraction_mode='layout').splitlines():
            match = SOURCE_ROW.fullmatch(line)
            if match:
                purchase, year, settlement, price = match.groups()
                if int(year) in PURCHASE_YEARS:
                    yield dict(zip(RAW_FIELDS, (str(physical_page), purchase, settlement, price)))


def iso_date(value):
    return datetime.strptime(value, '%m/%d/%Y').date().isoformat()


def audit(source_rows, calendar_dir):
    for name, digest in CALENDAR_SHA256.items():
        verify_hash(calendar_dir / name, digest)
    daily = read_csv(calendar_dir / 'daily_calendar.csv')
    frozen = {row['trade_date']: row for row in read_csv(calendar_dir / 'trade_dates.csv')}
    settlement_days = [
        [row['date'] for row in daily if row[field] == '1']
        for field in ('candidate_standard_equity_settlement_day', 'xnys_trading_session')
    ]
    different_days = [
        row['date'] for row in daily
        if row['candidate_standard_equity_settlement_day'] != row['xnys_trading_session']
    ]
    result = []
    seen = set()
    for row in source_rows:
        key = {field: row[field] for field in RAW_FIELDS}
        day = iso_date(key['purchase_raw'])
        if day in seen or int(day[:4]) not in PURCHASE_YEARS:
            raise ValueError(f'Дата покупки вне выборки или повторяется: {day}')
        seen.add(day)
        reference = frozen[day]
        if reference['standard_lag'] != '3':
            raise ValueError(f'Для {day} ожидался цикл T+3')

        # Индекс третьей расчетной даты строго после даты покупки
        candidate, xnys = [days[bisect_right(days, day) + 2] for days in settlement_days]
        start = bisect_right(different_days, day)
        end = bisect_right(different_days, max(candidate, xnys))
        differences = '|'.join(different_days[start:end])
        expected = (
            reference['candidate_settlement_date'],
            reference['xnys_only_settlement_date'],
            reference['calendar_difference_days'],
        )
        if (candidate, xnys, differences) != expected:
            raise ValueError(f'Два представления календаря расходятся на {day}')

        try:
            published = iso_date(key['settlement_raw'])
        except ValueError:
            label = 'invalid'
        else:
            label = {
                (True, True): 'both',
                (True, False): 'candidate_only',
                (False, True): 'xnys_only',
                (False, False): 'neither',
            }[(published == candidate, published == xnys)]
        result.append(dict(
            key, candidate_t3=candidate, xnys_t3=xnys, result=label,
            calendar_difference_days=differences,
        ))

    page_counts = Counter(row['physical_page'] for row in result)
    if page_counts != {'8': 22, '9': 52, '10': 52, '11': 30}:
        raise ValueError(f'Неполная таблица Medtronic: {dict(page_counts)}')
    return result


def serialize(rows):
    stream = StringIO(newline='')
    writer = csv.DictWriter(stream, fieldnames=RAW_FIELDS + CALCULATED_FIELDS, lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode('utf-8')


def summarize(rows, table):
    counts = Counter(row['result'] for row in rows)
    return {
        'source': {
            'url': SOURCE_URL,
            'sha256': SOURCE_SHA256,
            'physical_pages': list(SOURCE_PAGES),
            'purchase_years': list(PURCHASE_YEARS),
        },
        'calendar_sha256': CALENDAR_SHA256,
        'comparison_sha256': sha256(table).hexdigest(),
        'rows': len(rows),
        'rows_by_result': {name: counts[name] for name in RESULTS},
        'focal_holidays': {
            day: [row for row in rows if day in row['calendar_difference_days'].split('|')]
            for day in HOLIDAYS
        },
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--raw', type=Path, help='Исходный PDF для повтора извлечения')
    parser.add_argument('--calendar-dir', type=Path, default=CALENDARS)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()

    comparison = HERE / 'comparison.csv'
    report = HERE / 'result.json'
    source_rows = extract_rows(args.raw) if args.raw else read_csv(comparison)
    rows = audit(source_rows, args.calendar_dir)
    table = serialize(rows)
    summary = summarize(rows, table)
    rendered = (json.dumps(summary, indent=2, ensure_ascii=False) + '\n').encode('utf-8')
    for path, content in ((comparison, table), (report, rendered)):
        if args.check:
            if path.read_bytes() != content:
                raise ValueError(f'Повтор отличается от {path.name}')
        else:
            path.write_bytes(content)
    print(json.dumps(summary['rows_by_result'], ensure_ascii=False))


if __name__ == '__main__':
    main()
