"""Сверка даты расчета выкупа ATVI в открытом отчете управляющего."""

from argparse import ArgumentParser
import csv
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import re

from pypdf import PdfReader


HERE = Path(__file__).resolve().parent
URL = 'https://www.gese.org/wp-content/uploads/board-meetings/20240322/FYI-COOKE%20%26%20BIELER%204Q23.pdf'
DIGEST = 'e6000d92f7d48e5ba48a9ea92a67bc39a7228516d38c218893ee60f8ddaa6c1f'


def audit(raw):
    content = raw.read_bytes()
    if sha256(content).hexdigest() != DIGEST:
        raise ValueError('Изменились байты отчета Cooke & Bieler')
    report = PdfReader(raw)
    sales = report.pages[9].extract_text(extraction_mode='layout')
    fees = report.pages[15].extract_text(extraction_mode='layout')
    elimination = report.pages[29].extract_text(extraction_mode='layout')
    trade = re.search(r'(10/13/2023)\s+(10/13/2023)\s+([\d,]+)\s+atvi\s+Activision Blizzard Inc\s+'
                      r'([\d.]+)\s+([\d,.]+)', sales)
    commission = re.search(r'10/13/2023\s+sl\s+(00507V109)\s+Activision Blizzard Inc\s+'
                           r'([\d,]+)\s+([\d,.]+)\s+([\d.]+)', fees)
    if (not trade or not commission or len(report.pages) != 31 or 'Trade Date' not in sales
            or 'Settle Date' not in sales or 'Broker Commission Summary' not in fees
            or not re.search(r'Activision Blizzard \(ATVI\)\s+was acquired by Microsoft', elimination)):
        raise ValueError('Не подтверждено содержание страниц отчета')

    shares = int(trade[3].replace(',', ''))
    price = Decimal(trade[4])
    proceeds = Decimal(trade[5].replace(',', ''))
    if (shares, proceeds) != (int(commission[2].replace(',', '')), Decimal(commission[3].replace(',', ''))):
        raise ValueError('Количество или сумма отличаются в разделах отчета')
    if shares * price != proceeds or Decimal(commission[4]) != 0:
        raise ValueError('Сумма выбытия не согласуется с количеством и ценой при нулевой комиссии')

    gate = HERE.parent / 'm06_reserved_release_review/by_month.csv'
    with gate.open(newline='') as stream:
        months = list(csv.DictReader(stream))
    strict = sum(int(month['strict_execution_cash_paths']) > 0 for month in months)
    if (strict, len(months)) != (0, 48):
        raise ValueError('Изменилась базовая редакция допуска S01')
    return {'source': {'url': URL, 'bytes': len(content), 'sha256': DIGEST,
                       'pages': {'sales': 10, 'commissions': 16, 'elimination': 30}},
            'fund': 'City of Miami General Employees and Sanitation Employees Retirement Trust',
            'manager': 'Cooke & Bieler', 'ticker': 'ATVI', 'cusip': commission[1],
            'reported_trade_date': datetime.strptime(trade[1], '%m/%d/%Y').date().isoformat(),
            'reported_settle_date': datetime.strptime(trade[2], '%m/%d/%Y').date().isoformat(),
            'shares': shares, 'usd_per_share': str(price), 'proceeds_usd': str(proceeds),
            'commission_usd': commission[4], 'cash_posting_time': None, 'spendable_at': None,
            'model_postings_added': 0, 'strict_admitted_months': strict, 'total_months': len(months),
            'strict_reference_sha256': sha256(gate.read_bytes()).hexdigest()}


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--raw', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    rendered = json.dumps(audit(args.raw), indent=2, ensure_ascii=False) + '\n'
    artifact = HERE / 'result.json'
    if args.check:
        if artifact.read_text() != rendered:
            raise SystemExit('Квитанция изменилась')
    else:
        artifact.write_text(rendered)
    print('ATVI: подтверждены шесть полей в двух таблицах, строгий допуск S01 0 из 48')
