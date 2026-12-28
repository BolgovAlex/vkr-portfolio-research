"""Сопоставить строки отчета фонда Miami с сохраненными календарями T+3."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
import csv
from datetime import datetime
from decimal import Decimal
from hashlib import file_digest
import json
from pathlib import Path
import re

from pypdf import PdfReader


HERE = Path(__file__).resolve().parent
CALENDAR = HERE.parent.parent / 's04_next/trade_dates.csv'
PDF_SHA256 = '48be8c98858c839a007e9b337eb6844a2e71fa35eeb9308d5bf53d912bd4600a'
CALENDAR_SHA256 = 'a0eb6a4a46232248f6f8de2b0b38444ba2f48855eac643f4fd013238b40ec62a'
SOURCE = 'https://www.gese.org/wp-content/uploads/board-meetings/20150320/FYI-Insight%20Portfolio%20Review.pdf'
COLUMNS = ('Trade Date', 'Settle Date', 'Quantity', 'Security', 'Unit Price', 'Amount')
SECTIONS = ('Purchases', 'Sells')


def verify(path, expected):
    with path.open('rb') as stream:
        if file_digest(stream, 'sha256').hexdigest() != expected:
            raise ValueError(f'Отличается отпечаток {path.name}')


def page_rows(page):
    rows = defaultdict(list)

    def collect(text, transform, position, _font, _size):
        x, y = position[4:6]
        if text.strip():
            column = x * transform[0] + y * transform[2] + transform[4]
            line = x * transform[1] + y * transform[3] + transform[5]
            rows[round(line, 1)].append((round(column, 2), text.strip()))

    page.extract_text(visitor_text=collect)
    headings, section = None, None
    for y, row in sorted(rows.items(), reverse=True):
        columns, fields = zip(*sorted(row), strict=True)
        if fields == COLUMNS:
            headings = columns
        elif len(fields) == 1 and fields[0] in SECTIONS:
            section = fields[0]
        elif len(fields) == 2 and fields[0] in ('TOTAL Purchases', 'TOTAL Sells'):
            yield fields[0][len('TOTAL '):], y, fields[1:]
        elif headings is not None and columns[0] == headings[0] and re.fullmatch(r'\d{1,2}/\d{1,2}/2014', fields[0]):
            if (section is None or len(fields) != 6 or columns[1] != headings[1] or columns[3] != headings[3]
                    or not headings[2] <= columns[2] < headings[3]):
                raise ValueError('Не совпали колонки дат, количества и выпуска')
            yield section, y, fields
    if headings is None:
        raise ValueError('Не найдены названия колонок отчета')


def decimal_usd(value):
    if not re.fullmatch(r'\$[0-9,]+\.\d{2}', value):
        raise ValueError(f'Некорректная сумма USD {value}')
    return Decimal(value.removeprefix('$').replace(',', ''))


def audit(raw):
    verify(raw, PDF_SHA256)
    verify(CALENDAR, CALENDAR_SHA256)
    document = PdfReader(raw)
    if len(document.pages) != 11:
        raise ValueError('Не совпало число страниц отчета')
    with CALENDAR.open(newline='') as stream:
        dates = {row['trade_date']: row for row in csv.DictReader(stream)}
    rows = []
    totals, found_totals, counts, holiday_counts = Counter(), {}, Counter(), Counter()
    agreements = Counter()
    for number in (5, 6, 7):
        for side, line, fields in page_rows(document.pages[number - 1]):
            if len(fields) == 1:
                if side in found_totals:
                    raise ValueError('Неоднозначный итог раздела')
                found_totals[side] = decimal_usd(fields[0])
                continue
            trade, settle = [datetime.strptime(field, '%m/%d/%Y').date().isoformat() for field in fields[:2]]
            shares, name = int(fields[2].replace(',', '')), fields[3]
            price, total = map(decimal_usd, fields[4:])
            calendar = dates[trade]
            if calendar['standard_lag'] != '3' or min(shares, price, total) <= 0:
                raise ValueError(f'Неожиданная запись {trade} {name}')
            expected = calendar['candidate_settlement_date']
            baseline = calendar['xnys_only_settlement_date']
            holiday = calendar['inferred_bank_holidays_in_window'] or None
            agreements['candidate'] += settle == expected
            agreements['xnys_only'] += settle == baseline
            if holiday:
                holiday_counts[holiday] += 1
            totals[side] += total
            counts[side] += 1
            rows.append({'physical_page': number, 'pdf_row_y': line, 'section': side, 'security': name,
                         'shares': shares, 'trade_date': trade, 'reported_settle_date': settle,
                         'printed_unit_price_usd': str(price), 'printed_amount_usd': str(total),
                         'frozen_candidate_date': expected, 'xnys_only_date': baseline,
                         'inferred_bank_holiday_in_window': holiday})
    if dict(totals) != found_totals or tuple(sorted(counts)) != SECTIONS:
        raise ValueError('Суммы извлеченных строк не равны итогам разделов')
    return {'source': {'url': SOURCE, 'bytes': raw.stat().st_size, 'sha256': PDF_SHA256,
                       'server_date': 'Tue, 01 Dec 2026 14:54:09 GMT', 'last_modified': 'Thu, 11 May 2023 22:14:21 GMT',
                       'http_status': 200, 'physical_pages': [5, 6, 7]},
            'frozen_trade_dates_sha256': CALENDAR_SHA256, 'rows_by_section': dict(counts),
            'amount_usd_by_section': {side: str(totals[side]) for side in SECTIONS},
            'calendar_matches_by_model': dict(agreements), 'observations_by_inferred_bank_holiday': dict(holiday_counts),
            'new_direct_dtc_nscc_notices': 0, 'model_cash_postings_observed': 0, 'rows': rows}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--raw', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = audit(args.raw)
    rendered = json.dumps(result, indent=2) + '\n'
    destination = HERE / 'result.json'
    if args.check:
        if destination.read_text() != rendered:
            raise ValueError('Сверка отчета Miami отличается')
    else:
        destination.write_text(rendered)
    print(json.dumps({key: value for key, value in result.items() if key != 'rows'}))


if __name__ == '__main__':
    main()
