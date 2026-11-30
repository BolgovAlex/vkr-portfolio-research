"""Сверка права VFC и двух записей одного внешнего держателя."""

from argparse import ArgumentParser
import csv
from datetime import date, datetime
from fractions import Fraction
from hashlib import sha256
from html import unescape
import json
from pathlib import Path
import re

from pypdf import PdfReader


HERE = Path(__file__).resolve().parent
SOURCES = {
    'house_10035110.pdf': ('https://disclosures-clerk.house.gov/public_disc/financial-pdfs/2019/10035110.pdf',
                           '282473ae0cf48f2590024c3e0621fe679f4add8696e66171d33499fc22b8e314'),
    'distribution_8k.htm': ('https://www.sec.gov/Archives/edgar/data/1760965/000119312519155386/d749655d8k.htm',
                            '79c54fea6225c3eb709ed9bf712668906f2c46e5a36209aff9a07dcf7f2272f4'),
    'distribution_agreement.htm': ('https://www.sec.gov/Archives/edgar/data/1760965/000119312519155386/d749655dex21.htm',
                                   'c519234574d4273b50b9f9e42cf7f04e02710903036f92366301963463b80195'),
    'invesco_497.txt': ('https://www.sec.gov/Archives/edgar/data/1758105/000152862119001138/vk497stkr.txt',
                        '9044edcca756a31c66e8cd045222e0b9a8952152adc41e240ad4a026c64e48cc'),
    'occ_44996.pdf': ('https://www.miaxglobal.com/sites/default/files/alert-files/VFC_Distribution_44996.pdf',
                      '9ac29980d9f775369b3cc4d06f4f25f15330eabc803090965952499d606f3a0e'),
}


def normalized(text):
    return ' '.join(text.casefold().split())


def disclosure(path):
    page = 17
    report = PdfReader(path)
    cover = normalized(report.pages[0].extract_text(extraction_mode='layout'))
    filing_date = re.search(r'filing date: (\d\d/\d\d/\d{4})', cover)
    text = normalized(report.pages[page - 1].extract_text(extraction_mode='layout'))
    share = re.search(r'v\.f\. corporation \(vfc\) \[st\] jt (\d\d/\d\d/\d{4}) e '
                      r'\$1,001 - \$15,000 description: distribution spinoff \(vfc to ktb, (\d+) shares\)', text)
    cash = re.search(r'v\.f\. corporation \(vfc\) \[st\] jt (\d\d/\d\d/\d{4}) e '
                     r'\$(\d+\.\d\d) description: in lieu of frx share spinoff '
                     r'\(vfc to ktb, received \$\2 cash\)', text)
    if filing_date is None or share is None or cash is None:
        raise ValueError('Не найдены обе связанные записи раскрытия House Clerk')
    share_date = datetime.strptime(share[1], '%m/%d/%Y').date()
    cash_date = datetime.strptime(cash[1], '%m/%d/%Y').date()
    return {'page': page, 'filing_id': 10035110,
            'filing_date': datetime.strptime(filing_date[1], '%m/%d/%Y').date().isoformat(),
            'shares_transaction_date': share_date.isoformat(),
            'whole_child_shares': int(share[2]), 'cash_transaction_date': cash_date.isoformat(),
            'fractional_cash_usd': cash[2], 'calendar_days_between_records': (cash_date - share_date).days,
            'fractional_quantity': None, 'intraday_cash_available_at': None}


def audit(raw):
    receipts = {}
    for name, (url, expected) in SOURCES.items():
        data = (raw / name).read_bytes()
        if sha256(data).hexdigest() != expected:
            raise ValueError(f'Изменились байты источника {name}')
        receipts[name] = {'url': url, 'bytes': len(data), 'sha256': expected}

    filing = normalized(unescape(re.sub(r'<[^>]+>', ' ', (raw / 'distribution_8k.htm').read_text())))
    agreement = normalized(unescape(re.sub(r'<[^>]+>', ' ', (raw / 'distribution_agreement.htm').read_text())))
    supplement = normalized((raw / 'invesco_497.txt').read_text())
    memo = normalized(PdfReader(raw / 'occ_44996.pdf').pages[0].extract_text())
    required = (
        (filing, ('may 22, 2019', 'record date of may 10, 2019', 'for every seven shares of vf common stock',
                  'pro rata portion of the net cash proceeds from sales of all fractional shares')),
        (agreement, ('aggregate number of shares held by each holder',
                     'aggregate the fractional shares into whole shares', 'brokerage fees and commissions')),
        (supplement, ('the portfolio now holds', 'shares of both vfc and ktb',
                      'the portfolio will receive cash in lieu')),
        (memo, ('#44996', '918204108', '50050n103', '14 (new) kontoor brands', '0.285714 fractional ktb')),
    )
    if any(not all(term in value for term in terms) for value, terms in required):
        raise ValueError('Условия в первичных источниках отличаются от подтвержденных')

    holder = disclosure(raw / 'house_10035110.pdf')
    issue = 'CUSIP.918204108'
    ex_date = '2019-05-23'
    rights = HERE.parent / 'remaining_rights/remaining_rights.csv'
    with rights.open(newline='') as stream:
        matches = [row for row in csv.DictReader(stream) if (row['date'], row['security_id']) == (ex_date, issue)]
    if len(matches) != 1 or matches[0]['possible_hold_unresolved_right'] != 'true':
        raise ValueError('Изменилось состояние VFC в реестре возможных удержаний')

    distribution_date = '2019-05-22'
    fraction = 100 * Fraction(1, 7) - 14
    coverage = json.loads((HERE.parent / 'fractional_right_terms/result.json').read_text())['existing_coverage']
    return {'sources': receipts,
            'distribution': {'parent': issue, 'child': 'CUSIP.50050N103', 'ratio': '1/7',
                             'record_date': '2019-05-10', 'distribution_date': distribution_date, 'ex_date': ex_date},
            'house_holder_records': holder,
            'days_from_distribution_to_reported_cash': (date.fromisoformat(holder['cash_transaction_date'])
                                                         - date.fromisoformat(distribution_date)).days,
            'invesco_report_on_2019_05_23': {'both_issues_held': True, 'fractional_cash_anticipated': True},
            'occ_adjusted_option_deliverable': {'parent_shares': 100, 'whole_child_shares': 14,
                                                'child_fraction': str(fraction), 'fractional_cash_usd_in_memo': None},
            'model_postings_added': 0, 'existing_coverage': coverage}


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--raw', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = json.dumps(audit(args.raw), indent=2, ensure_ascii=False) + '\n'
    artifact = HERE / 'result.json'
    if args.check:
        if artifact.read_text() != result:
            raise SystemExit('Квитанция изменилась')
    else:
        artifact.write_text(result)
    print('VFC → KTB: две записи держателя, строгих окон S09 не добавлено')
