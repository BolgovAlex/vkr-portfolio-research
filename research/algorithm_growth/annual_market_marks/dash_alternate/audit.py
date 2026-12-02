"""Проверка отдельного ряда дневных цен Nasdaq Historical для DASH."""

from argparse import ArgumentParser
import csv
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path

import exchange_calendars as xcals


HERE = Path(__file__).resolve().parent
START, END = '2025-12-31', '2026-12-01'
BODY_SHA256 = '76ccaa026451cd69ed0d60f20f0d65a32f62d2d0e0499a1960d5809e47cbe0e2'
PRICE_COLS = ('open', 'high', 'low', 'close')


def normalize(body):
    if sha256(body).hexdigest() != BODY_SHA256:
        raise ValueError('Ответ отличается от полученной выгрузки')
    response = json.loads(body)
    if response['status']['rCode'] != 200 or response['data']['symbol'] != 'DASH':
        raise ValueError('Неоднозначный статус ответа Nasdaq')
    rows = {}
    for row in response['data']['tradesTable']['rows']:
        day = datetime.strptime(row['date'], '%m/%d/%Y').date().isoformat()
        opening, high, low, close = (Decimal(row[name].removeprefix('$').replace(',', '')) for name in PRICE_COLS)
        volume = int(row['volume'].replace(',', ''))
        if day in rows or not (0 < low <= min(opening, close) <= max(opening, close) <= high) or volume <= 0:
            raise ValueError(f'Некорректная дневная строка: {day}')
        rows[day] = (opening, high, low, close, volume)
    expected = [stamp.date().isoformat() for stamp in xcals.get_calendar('XNYS').sessions_in_range(START, END)]
    if sorted(rows) != expected or len(expected) != 231:
        raise ValueError('Даты расходятся с календарем годового окна')
    out = StringIO(newline='')
    writer = csv.writer(out, lineterminator='\n')
    writer.writerow(['date', *PRICE_COLS, 'volume'])
    for day in expected:
        writer.writerow([day, *rows[day]])
    return out.getvalue()


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    values = normalize((HERE / 'nasdaq_historical_response.json').read_bytes())
    table = HERE / 'bars.csv'
    if args.check:
        if table.read_text() != values:
            raise ValueError('Ряд дневных цен отличается от исходного выпуска')
    else:
        table.write_text(values)
    print('DASH: 231 дата XNYS, 230 завершенных переходов, дневные оценки')
