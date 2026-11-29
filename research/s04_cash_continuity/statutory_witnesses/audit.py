"""Read selected equity dispositions from Farmers statutory statements."""

from argparse import ArgumentParser
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import re

from pypdf import PdfReader


HERE = Path(__file__).resolve().parent
REPORTS = {
    2020: {
        'file': 'Farmers-2020.pdf',
        'url': ('https://filecache.investorroom.com/mr5ir_farmers/132/'
                'FIE%202020%20-%20Investment%20Annual%20Statement%20Pages.pdf'),
        'bytes': 12506391,
        'sha256': '0de308b56e8c16328da9d51d0788690a90e6cde5265121f6d6de1626db3b2ad0',
    },
    2021: {
        'file': 'Farmers-2021.pdf',
        'url': ('https://filecache.investorroom.com/mr5ir_farmers/113/'
                'FIE%202021%20-%20Investment%20Annual%20Statement%20Pages.pdf'),
        'bytes': 10745226,
        'sha256': '3c7515e82ba8e92ef0a3e57434bb63ed0a10e3bb258e9f376d8b2732d17e2fc0',
    },
    2023: {
        'file': 'Farmers-2023.pdf',
        'url': 'https://filecache.investorroom.com/mr5ir_farmers/286/2023%20Inv%20Ann%20Stmt%20Pg%20-%20FIE.pdf',
        'bytes': 2920758,
        'sha256': '58b103abbc8864e44cfe941787fb1987aef69758039d849f33b45259ebaf8228',
    },
}
SECURITIES = (
    (2020, 'VTRS', '92556V-10-6', 'VIATRIS INC', 81, 51),
    (2020, 'VNT', '928881-10-1', 'VONTIER CORP', 81, 51),
    (2021, 'OGN', '68622V-10-6', 'ORGANON & CO', 72, None),
    (2021, 'RJF', '754730-10-9', 'RAYMOND JAMES FINANCIAL INC', 73, None),
    (2023, 'ATVI', '00507V-10-9', 'ACTIVISION BLIZZARD INC', 80, None),
    (2023, 'KLG', '92942W-10-7', 'WK KELLOGG CO', 90, None),
)
CUSIP = r'[A-Z0-9]{6}-[A-Z0-9]{2}-\d'
DATE = r'\d{2}/\d{2}/\d{4}'
DISPOSAL = re.compile(rf'(?P<day>{DATE})(?:\s+\.)? (?P<counterparty>[A-Za-z &/]+?) '
                      r'(?P<quantity>[\d,]+\.\d{3}) (?P<consideration>[\d,]+)\b')
ATVI_TERMS = 'https://www.sec.gov/Archives/edgar/data/718877/000110465923108985/tm2328253d1_8k.htm'
KRS = HERE.parents[1] / 'algorithm_growth/round6/krs_custody/result.json'
CENTS = Decimal('0.01')


def read_equity(page, part, cusip, name):
    raw = page.extract_text()
    if f'SCHEDULE D - {part}' not in raw or 'FARMERS INSURANCE EXCHANGE' not in raw:
        raise ValueError(f'Unexpected report section for {cusip}')
    plain = ' '.join(re.sub(r'\.{2,}', ' ', raw).split())
    entry = re.escape(f'{cusip} {name} EQUITY ')
    rows = re.findall(rf'{entry}(.+?)(?=\s{CUSIP}\s|$)', plain)
    if len(rows) != 1:
        raise ValueError(f'Expected a single report row for {cusip}')
    return rows[0]


def date_string(value):
    return datetime.strptime(value, '%m/%d/%Y').date().isoformat()


def custody_comparison(rows):
    body = KRS.read_bytes()
    report = json.loads(body)
    by_symbol = {row['symbol']: row for row in rows}
    ogn_rate, = set(report['implied_rates_if_account_records_match']['MRK'].values())
    rjf_amount, = set(row['base_amount'] for row in report['cash_in_lieu_by_parent']['RJF'])
    rjf_date, = set(row['trade_date'] for row in report['cash_in_lieu_by_parent']['RJF'])
    quantity = Decimal(by_symbol['RJF']['quantity_shares'])
    conditional = report['rjf_ledger']['odd_conditional']
    if quantity != Decimal(conditional['fraction_shares']) or rjf_amount != conditional['conditional_claim_usd']:
        raise ValueError('RJF example and independent KRS amount differ')
    return {
        'krs_result_sha256': sha256(body).hexdigest(),
        'ogn_implied_krs_dollars_per_share_if_records_match': ogn_rate,
        'ogn_implied_at_farmers_quantity_usd': str(
            (Decimal(ogn_rate) * Decimal(by_symbol['OGN']['quantity_shares'])).quantize(CENTS)),
        'rjf_krs_trade_date_as_reported': rjf_date,
        'rjf_krs_observed_amount_usd': rjf_amount,
        'rjf_farmers_reported_minus_krs_observed_usd': str(
            (Decimal(by_symbol['RJF']['consideration_usd_whole_dollars']) - Decimal(rjf_amount)).quantize(CENTS)),
    }


def audit(raw):
    readers = {}
    for year, receipt in REPORTS.items():
        path = raw / receipt['file']
        body = path.read_bytes()
        if len(body) != receipt['bytes'] or sha256(body).hexdigest() != receipt['sha256']:
            raise ValueError(f'Unexpected original report for {year}')
        readers[year] = PdfReader(path)
    rows = []
    for year, ticker, cusip, name, page, holdings_page in SECURITIES:
        pages = readers[year].pages
        match = DISPOSAL.match(read_equity(pages[page - 1], 'PART 4', cusip, name))
        if match is None:
            raise ValueError(f'Disposal date, buyer or amount differs for {cusip}')
        item = {
            'report_year': year, 'security_id': 'CUSIP.' + cusip.replace('-', ''), 'symbol': ticker,
            'disposition_pdf_page': page, 'disposal_date_as_reported': date_string(match['day']),
            'counterparty_as_reported': match['counterparty'],
            'quantity_shares': match['quantity'].replace(',', ''),
            'consideration_usd_whole_dollars': int(match['consideration'].replace(',', '')),
            'cash_availability_date': None,
        }
        if holdings_page is not None:
            line = read_equity(pages[holdings_page - 1], 'PART 2 - SECTION 2', cusip, name)
            quantity = re.match(r'[\d,]+\.\d{3}', line)
            acquired = re.findall(DATE, line)
            if quantity is None or len(acquired) != 1:
                raise ValueError(f'Year-end quantity or acquisition date differs for {cusip}')
            item['year_end_holding'] = {
                'physical_pdf_page': holdings_page,
                'quantity_shares': quantity[0].replace(',', ''),
                'date_acquired_as_reported': date_string(acquired[0]),
            }
        rows.append(item)
    activision, = (row for row in rows if row['symbol'] == 'ATVI')
    merger_rate = Decimal('95')
    implied = (merger_rate * Decimal(activision['quantity_shares'])).quantize(Decimal('1'))
    return {
        'sources': REPORTS, 'rows': rows,
        'atvi_100_percent_merger_comparison': {
            'issuer_terms': ATVI_TERMS, 'merger_rate_per_share_usd': str(merger_rate),
            'implied_consideration_usd': int(implied),
            'reported_minus_implied_usd': activision['consideration_usd_whole_dollars'] - int(implied),
        },
        'conditional_cross_account_comparison': custody_comparison(rows),
        'model_account_entries_added': 0,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--raw', type=Path, required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--write', action='store_true')
    args = parser.parse_args()
    result = audit(args.raw)
    payload = json.dumps(result, indent=2) + '\n'
    output = HERE / 'result.json'
    if args.check:
        if payload != output.read_text():
            raise SystemExit('The published statutory evidence differs')
    else:
        output.write_text(payload)
    print({'disposition_rows': len(result['rows']), 'model_account_entries_added': 0})


if __name__ == '__main__':
    main()
