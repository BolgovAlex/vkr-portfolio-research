"""Сверка дат расчета и денежных записей по опубликованным выпискам фондов."""

from argparse import ArgumentParser
from collections import Counter
import csv
from datetime import date
from hashlib import file_digest, sha256
import json
from pathlib import Path

from pypdf import PdfReader


HERE = Path(__file__).resolve().parent
CALENDAR = HERE.parent.parent / 's04_next/trade_dates.csv'
CANDIDATE_DAYS = ('2012-10-08', '2012-11-12', '2013-10-14', '2014-11-11')
ARCHIVE = 'https://990s.foundationcenter.org/990pf_pdf_archive/'
SOURCES = {
    'constantin_2012.pdf': ('Constantin Foundation', '205/205150433/205150433_201212_990PF.pdf',
                            'eda95498994b10466298b403cf4bb133f91bfc471ad5490a57082552a492660c'),
    'constantin_2013.pdf': ('Constantin Foundation', '205/205150433/205150433_201312_990PF.pdf',
                            '451f54d849c1d3f8d2d3aa532f15548a9e3c25eceb84005ae94521ff5454e4fa'),
    'peyton_2014.pdf': ('Peyton Anderson Foundation', '581/581803562/581803562_201412_990PF.pdf',
                        '9ef2d5479fd17758a595f1b906d6281693d59a7feb7f4a745d891db2026d7665'),
}
# Число, даты и название берутся из одной строки выписки. CUSIP может быть на странице начала позиции.
SETTLEMENT_ROWS = (
    ('constantin_2012.pdf', 92, 92, '018802108', 'Alliant Energy Corp', 'ALLIANTENERGYCORP',
     '2012-10-05', '2012-10-11', 100),
    ('constantin_2012.pdf', 67, 67, '260543103', 'Dow Chemical Co', 'DOWCHEMICALCO',
     '2012-11-07', '2012-11-13', 250),
    ('constantin_2012.pdf', 101, 98, '045487105', 'Associated Banc-Corp', 'ASSOCIATEDBANC',
     '2012-11-07', '2012-11-13', 100),
    ('constantin_2012.pdf', 101, 98, '045487105', 'Associated Banc-Corp', 'ASSOCIATEDBANC',
     '2012-11-08', '2012-11-14', 200),
    ('constantin_2013.pdf', 155, 154, '049513104', 'Atmel Corp', 'ATMELCORP',
     '2013-10-09', '2013-10-15', 700),
    ('constantin_2013.pdf', 162, 162, '117043109', 'Brunswick Corp', 'BRUNSWICKCORP',
     '2013-10-09', '2013-10-15', 360),
    ('constantin_2013.pdf', 163, 162, '117043109', 'Brunswick Corp', 'BRUNSWICKCORP',
     '2013-10-10', '2013-10-16', 100),
)
CASH_ROWS = (
    ('Colfax Corp common stock', 'COLFAXCORPCOM', '2014-11-06', '2014-11-12', 475),
    ('SEACOR Holdings Inc', 'SEACORHOLDINGSINC', '2014-11-07', '2014-11-13', 81),
)


def normalized_lines(document, page):
    text = document.pages[page - 1].extract_text(extraction_mode='layout')
    return [''.join(line.split()).upper() for line in text.splitlines()]


def pdf_date(iso):
    return date.fromisoformat(iso).strftime('%m/%d/%Y')


def audit(raw):
    receipts, documents = {}, {}
    for name, (owner, route, expected) in SOURCES.items():
        path = raw / name
        with path.open('rb') as stream:
            if file_digest(stream, 'sha256').hexdigest() != expected:
                raise ValueError(f'Отпечаток выписки отличается: {name}')
        documents[name] = PdfReader(path)
        receipts[name] = {'fund': owner, 'url': ARCHIVE + route, 'bytes': path.stat().st_size,
                          'sha256': expected, 'pages': len(documents[name].pages)}
    with CALENDAR.open(newline='') as stream:
        schedule = {row['trade_date']: row for row in csv.DictReader(stream)}

    def witness(name, page, security, cusip, trade, observed, quantity, field):
        dates = schedule[trade]
        holiday = dates['inferred_bank_holidays_in_window']
        if (holiday not in CANDIDATE_DAYS or dates['standard_lag'] != '3'
                or observed != dates['candidate_settlement_date']
                or observed == dates['xnys_only_settlement_date']):
            raise ValueError(f'Даты выписки не различают варианты T+3: {trade} {security}')
        return {'fund': receipts[name]['fund'], 'security': security, 'cusip_if_reported': cusip,
                'source_pdf': name, 'page': page, 'trade_date': trade, 'observed_date': observed,
                'observed_field': field, 'sold_shares': quantity, 'candidate_nonsettlement_day': holiday,
                'settlement_with_holiday': dates['candidate_settlement_date'],
                'settlement_if_all_trading_days_count': dates['xnys_only_settlement_date']}

    rows = []
    for name, page, id_page, issue, security, label, trade, settled, quantity in SETTLEMENT_ROWS:
        document = documents[name]
        body = normalized_lines(document, page)
        identity = normalized_lines(document, id_page)
        if not any(f'CUSIP#{issue}' in line for line in identity):
            raise ValueError(f'В выписке не найден идентификатор {issue}')
        row_prefix = f'{pdf_date(trade)}{pdf_date(settled)}SOLD{quantity}SHS{label}'
        if (not any(line.startswith('TRADESETTLMT') for line in body)
                or sum(line.startswith(row_prefix) for line in body) != 1):
            raise ValueError(f'Строка Trade Date / Settlement Date не подтверждена: {trade} {security}')
        rows.append(witness(name, page, security, issue, trade, settled, quantity, 'Settlement Date'))

    name, page = 'peyton_2014.pdf', 139
    body = normalized_lines(documents[name], page)
    if not any(line.startswith('DATEINCOMEPRINCIPAL') and 'CASHCASH' in line for line in body):
        raise ValueError('Не подтверждены подписи Date и Principal Cash')
    for security, label, trade, posted, quantity in CASH_ROWS:
        row_prefix = f'{pdf_date(posted)}SOLD{quantity}@'
        matches = [i for i, line in enumerate(body[:-2]) if line.startswith(row_prefix)
                   and body[i + 1] == label and body[i + 2].startswith(f'ON{pdf_date(trade)}')]
        if len(matches) != 1:
            raise ValueError(f'Денежная строка Date не подтверждена: {trade} {security}')
        rows.append(witness(name, page, security, '', trade, posted, quantity, 'Date / Principal Cash'))

    summary = {}
    for holiday in CANDIDATE_DAYS:
        fields = Counter(r['observed_field'] for r in rows if r['candidate_nonsettlement_day'] == holiday)
        summary[holiday] = dict(sorted(fields.items()))
    return {'sources': receipts, 'frozen_trade_dates_sha256': sha256(CALENDAR.read_bytes()).hexdigest(),
            'observations_by_date_and_field': summary,
            'direct_cns_or_dtc_notices_added': 0, 'account_proceeds_of_model_observed': 0,
            'rows': rows}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--raw', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = audit(args.raw)
    rendered = json.dumps(result, indent=2) + '\n'
    path = HERE / 'result.json'
    if args.check:
        if path.read_text() != rendered:
            raise SystemExit('Сверка дат расчета отличается')
    else:
        path.write_text(rendered)
    print(json.dumps(result['observations_by_date_and_field']))


if __name__ == '__main__':
    main()
