"""Сопоставить отчет Palm Beach с закрепленным календарем расчетов S04."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
import csv
from datetime import datetime
from decimal import Decimal
from hashlib import file_digest
import json
from pathlib import Path
import re

import pdfplumber


HERE = Path(__file__).resolve().parent
DEFAULT_CALENDAR = HERE.parent.parent / 's04_next/trade_dates.csv'
PDF_SHA256 = '98a3a95992e3aac81ddb6f197bb45e0457c7132ffea5eb0737ad526a34248233'
CALENDAR_SHA256 = 'a0eb6a4a46232248f6f8de2b0b38444ba2f48855eac643f4fd013238b40ec62a'
SOURCE = ('https://www.resourcecenters.com/Pension%20Funds/Select%20Your%20Fund/'
          'Palm%20Beach%20Gardens%20Police%20Pension%20Fund/70Fund%20Performance/'
          'Archive/102013/Palm%20Beach%20Gardens%20Police%2012-31-2013%20Quarterly%20Performance%20Report.pdf')
DATE = re.compile(r'^\d{1,2}/\d{1,2}/2013$')


def verify(path, expected):
    with path.open('rb') as stream:
        if file_digest(stream, 'sha256').hexdigest() != expected:
            raise ValueError(f'Отличается отпечаток {path.name}')


def extract_rows(raw):
    with pdfplumber.open(raw) as document:
        if len(document.pages) != 31:
            raise ValueError('Не совпало число страниц отчета')
        sections = [index + 1 for index, page in enumerate(document.pages)
                    if 'Purchases and Sales - Growth' in (page.extract_text() or '')]
        if sections != [17]:
            raise ValueError(f'Не совпали страницы раздела Growth: {sections}')
        page = document.pages[16]
        lines = defaultdict(list)
        for word in page.extract_words(x_tolerance=2):
            lines[round(word['top'], 1)].append(word)

    rows, totals, section = [], {}, None
    all_text = ' '.join(word['text'] for words in lines.values() for word in words)
    for heading in ('Trade', 'Settle', 'Quantity', 'Security', 'Price', 'Amount'):
        if heading not in all_text:
            raise ValueError(f'Не найден заголовок {heading}')
    if 'Purchases and Sales - Growth' not in all_text:
        raise ValueError('Не найден раздел Growth')
    for top, words in sorted(lines.items()):
        words.sort(key=lambda word: word['x0'])
        text = ' '.join(word['text'] for word in words)
        if text in ('PURCHASES', 'SALES'):
            section = text
            continue
        if len(words) == 1 and section and re.fullmatch(r'\d+\.\d{2}', text):
            if section in totals or not 604 <= words[0]['x0'] <= 610:
                raise ValueError('Неоднозначный итог раздела')
            totals[section] = Decimal(text)
            continue
        if not DATE.fullmatch(words[0]['text']):
            continue
        if section not in ('PURCHASES', 'SALES'):
            raise ValueError('Строка вне раздела покупок или продаж')
        # Границы колонок установлены по странице 17 и проверены на ее изображении
        groups = [[], [], [], [], [], []]
        for word in words:
            x = word['x0']
            idx = 0 if x < 230 else 1 if x < 290 else 2 if x < 338 else 3 if x < 535 else 4 if x < 600 else 5
            groups[idx].append(word['text'])
        fields = [' '.join(group) for group in groups]
        if (not DATE.fullmatch(fields[0]) or not DATE.fullmatch(fields[1])
                or not fields[2].isdigit() or not fields[3]
                or not re.fullmatch(r'\d+\.\d{1,2}', fields[4])
                or not re.fullmatch(r'\d+\.\d{1,2}', fields[5])):
            raise ValueError(f'Не совпали колонки строки на высоте {top}')
        if not (abs(words[0]['x1'] - 218.4) < 0.3 and abs(words[1]['x1'] - 279.0) < 0.3
                and abs(words[-2]['x1'] - 584.3) < 0.3 and abs(words[-1]['x1'] - 643.3) < 0.3):
            raise ValueError(f'Не совпали границы колонок на высоте {top}')
        trade, settle = [datetime.strptime(field, '%m/%d/%Y').date().isoformat() for field in fields[:2]]
        shares, price, amount = int(fields[2]), Decimal(fields[4]), Decimal(fields[5])
        if min(shares, price, amount) <= 0:
            raise ValueError('Обнаружена неположительная величина')
        rows.append({'physical_page': 17, 'pdf_row_top': top, 'section': section,
                     'trade_date': trade, 'reported_settle_date': settle, 'shares': shares,
                     'security': fields[3], 'printed_unit_price_usd': str(price),
                     'printed_amount_usd': f'{amount:.2f}'})
    counts = Counter(row['section'] for row in rows)
    actual = {side: sum((Decimal(row['printed_amount_usd']) for row in rows if row['section'] == side), Decimal('0'))
              for side in ('PURCHASES', 'SALES')}
    if counts != {'PURCHASES': 14, 'SALES': 10} or actual != totals:
        raise ValueError(f'Количество или суммы не совпали: {counts}, {actual}, {totals}')
    return rows, actual


def audit(raw, calendar):
    verify(raw, PDF_SHA256)
    verify(calendar, CALENDAR_SHA256)
    with calendar.open(newline='') as stream:
        dates = {row['trade_date']: row for row in csv.DictReader(stream)}
    rows, totals = extract_rows(raw)
    matches = Counter()
    differences = []
    for row in rows:
        item = dates[row['trade_date']]
        if item['standard_lag'] != '3':
            raise ValueError('Ожидался T+3')
        candidate, baseline = item['candidate_settlement_date'], item['xnys_only_settlement_date']
        row['frozen_candidate_date'], row['xnys_only_date'] = candidate, baseline
        row['inferred_bank_holiday_in_window'] = item['inferred_bank_holidays_in_window'] or None
        matches['frozen_candidate'] += row['reported_settle_date'] == candidate
        matches['xnys_only'] += row['reported_settle_date'] == baseline
        if candidate != baseline:
            differences.append({'trade_date': row['trade_date'], 'security': row['security'],
                                'reported_settle_date': row['reported_settle_date'],
                                'frozen_candidate_date': candidate, 'xnys_only_date': baseline,
                                'inferred_bank_holiday_in_window': row['inferred_bank_holiday_in_window']})
    return {'source': {'url': SOURCE, 'sha256': PDF_SHA256, 'bytes': raw.stat().st_size,
                       'physical_pages': [17], 'printed_page': 16},
            'frozen_trade_dates_sha256': CALENDAR_SHA256,
            'rows_by_section': dict(Counter(row['section'] for row in rows)),
            'amount_usd_by_section': {side: f'{total:.2f}' for side, total in totals.items()},
            'calendar_matches_by_model': dict(matches), 'calendar_differences': differences,
            'rows': rows}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--raw', type=Path, required=True)
    parser.add_argument('--calendar', type=Path, default=DEFAULT_CALENDAR)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = audit(args.raw, args.calendar)
    rendered = json.dumps(result, indent=2, ensure_ascii=False) + '\n'
    destination = HERE / 'result.json'
    if args.check:
        if destination.read_text() != rendered:
            raise ValueError('Сверка отчета Palm Beach отличается')
    else:
        destination.write_text(rendered)
    print(json.dumps({key: value for key, value in result.items() if key != 'rows'}, ensure_ascii=False))


if __name__ == '__main__':
    main()
