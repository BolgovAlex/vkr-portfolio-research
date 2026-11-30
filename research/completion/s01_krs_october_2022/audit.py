"""Сверка корпоративных проводок DRE и TWTR в отчете KRS."""

from argparse import ArgumentParser
from collections import defaultdict
import csv
from decimal import Decimal, ROUND_HALF_UP
from fractions import Fraction
from hashlib import sha256
import json
from math import ceil
from pathlib import Path
import re

from pypdf import PdfReader

from research.algorithm_growth.round6.krs_custody.run import DATE, LEAD, TAIL
from research.completion.s01_krs_custody.audit import iso


HERE = Path(__file__).resolve().parent
ORIGINAL = ('https://www.kyret.ky.gov/Investments/Internal%20Transactions%20Reports/'
            '2022%20December%20Internal%20Asset%20Transaction%20Report.pdf')
ARCHIVE = 'https://web.archive.org/web/20230608175806id_/' + ORIGINAL
DIGEST = 'a0c9b79b824ea8d7c4e6466d6adac4759ef03a88c9cdf7dfd7a171b969bdbac8'
DRE, PLD, TWTR = '264411505', '74340W103', '90184L102'
HEAD = re.compile(LEAD.pattern.replace('CD|SW|SS', 'CD|MW|MM|S'))
DATE_COLUMNS = re.compile(r'(Reported)\s{2,}(Trade Date)\s{2,}(Contract Settle)')
EVENTS = {
    (DRE, 'MW'): ('2022-10-03', 'DUKE REALTY CORP MERGER EFFECTIVE'),
    (PLD, 'MM'): ('2022-10-03', 'PROLOGIS INC MERGER EFFECTIVE'),
    (DRE, 'CD'): ('2022-10-07', 'Cash in Lieu of Fractional Sha DUKE REALTY'),
    (TWTR, 'S'): ('2022-10-31', 'TWITTER INC C/DECL//'),
}


def rows_by_account(report):
    accounts = defaultdict(lambda: defaultdict(list))
    for page, sheet in enumerate(report.pages, 1):
        lines = sheet.extract_text(extraction_mode='layout').splitlines()
        columns = next((match for line in lines if (match := DATE_COLUMNS.search(line))), None)
        for line in lines:
            head = HEAD.fullmatch(line)
            if head is None:
                continue
            account, code, issue, body = head.groups()
            if (issue, code) not in EVENTS:
                continue
            tail = TAIL.fullmatch(body)
            if tail is None:
                raise ValueError(f'Не прочитана строка {issue} на стр. {page}')
            trade = iso(tail['trade_date'])
            event_date, description = EVENTS[(issue, code)]
            if trade != event_date or not tail['description'].startswith(description):
                continue
            dates = [iso(tail[field]) or None for field in ('reported_date', 'trade_date', 'contract_settle_date')]
            if not columns:
                raise ValueError(f'На стр. {page} не прочитаны заголовки дат')
            printed = [(match.start(), iso(match[0])) for match in re.finditer(DATE, line)]
            aligned = [next((value for offset, value in printed if abs(offset - columns.start(i)) <= 2), None)
                       for i in (1, 2, 3)]
            if dates != aligned:
                raise ValueError(f'Даты {issue} не совпали с колонками на стр. {page}')
            shares, price, cash = (Decimal(tail[field].replace(',', '')) for field in
                                   ('shares', 'base_price', 'base_amount'))
            accounts[account][code].append((page, dates, shares, price, cash))
    return accounts


def reconcile(account_index, rows, ratio, twitter_price, occ_price):
    if any(len(rows[code]) != 1 for code in ('MW', 'CD', 'S')) or not rows['MM']:
        raise ValueError('Нет полного набора строк для счета')
    dre_page, dre_dates, dre, _, _ = rows['MW'][0]
    cash_page, cash_dates, cash_shares, _, cash = rows['CD'][0]
    twtr_page, twtr_dates, twtr, unit_price, proceeds = rows['S'][0]
    pld = sum(row[2] for row in rows['MM'])
    fraction = pld % 1
    if (dre >= 0 or pld != -dre * ratio or not fraction or cash_shares != 0 or cash <= 0
            or twtr >= 0 or unit_price != twitter_price or -twtr * unit_price != proceeds):
        raise ValueError('Коэффициент обмена или денежные суммы не согласуются')
    if (dre_dates != ['2022-10-03'] * 3 or any(row[1] != dre_dates for row in rows['MM'])
            or cash_dates != ['2022-10-07', '2022-10-07', None] or twtr_dates != ['2022-10-31'] * 3):
        raise ValueError('Не совпадают выписанные даты проводок')
    half_cent = Decimal('0.005')
    bounds = (Fraction(cash - half_cent) / Fraction(fraction), Fraction(cash + half_cent) / Fraction(fraction))
    rounded = (fraction * occ_price).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    if rounded != cash:
        raise ValueError('Сумма не согласуется с контрольной ставкой OCC')
    return {'account_index': account_index, 'dre_exit_page': dre_page, 'dre_shares_withdrawn': int(-dre),
            'pld_merger_pages': sorted({row[0] for row in rows['MM']}), 'pld_merger_lines': len(rows['MM']),
            'pld_quantity_in_merger_rows': str(pld), 'pld_residual_fraction': str(fraction),
            'dre_cash_page': cash_page, 'dre_reported_cash_usd': str(cash),
            'twtr_page': twtr_page, 'twtr_shares_withdrawn': int(-twtr), 'twtr_reported_cash_usd': str(proceeds)}, bounds


def audit(source):
    body = source.read_bytes()
    if sha256(body).hexdigest() != DIGEST:
        raise ValueError('Не совпадает SHA-256 отчета KRS')
    report = PdfReader(source)
    accounts = rows_by_account(report)
    if len(report.pages) != 132 or len(accounts) != 4:
        raise ValueError('Изменился объем отчета или число найденных счетов')
    terms_path = HERE.parent / 's01_reserved_recovery/corporate_rights.json'
    terms = json.loads(terms_path.read_text())['missed_structural_events']
    dre, twtr = terms[f'CUSIP.{DRE}'], terms[f'CUSIP.{TWTR}']
    ratio = Decimal(dre['new_shares_per_old_share'])
    occ_price = Decimal(dre['occ_option_fractional_share_price_usd'])
    twitter_price = Decimal(twtr['gross_cash_per_old_share_usd'])
    records, bounds = zip(*(reconcile(i, rows, ratio, twitter_price, occ_price)
                            for i, rows in enumerate(accounts.values(), 1)))
    low = max(bound[0] for bound in bounds)
    high = min(bound[1] for bound in bounds)
    occ_cents = int(occ_price * 100)
    if not low <= Fraction(occ_price) < high or ceil(low * 100) != occ_cents or ceil(high * 100) - 1 != occ_cents:
        raise ValueError('Для остатков не получена единственная ставка с шагом один цент')

    strict = HERE.parent / 'm06_reserved_release_review/by_month.csv'
    with strict.open(newline='') as stream:
        months = list(csv.DictReader(stream))
    admitted = sum(int(row['strict_execution_cash_paths']) > 0 for row in months)
    if (admitted, len(months)) != (0, 48):
        raise ValueError('Изменилась базовая редакция строгого допуска')

    return {'source': {'original_url': ORIGINAL, 'archive_url': ARCHIVE, 'sha256': DIGEST,
                       'bytes': len(body), 'pages': len(report.pages)},
            'terms_sha256': sha256(terms_path.read_bytes()).hexdigest(), 'accounts': records,
            'DRE': {'merger_date': '2022-10-03', 'pld_per_dre': str(ratio), 'cash_reported_date': '2022-10-07',
                    'cash_trade_date': '2022-10-07', 'cash_contract_settle_date': None,
                    'inferred_cash_rate_with_rounding': {'lower_inclusive': str(low), 'upper_exclusive': str(high),
                                                         'only_cent_quoted_price': str(occ_price)},
                    'occ_option_memo': dre['occ_cash_in_lieu_memo']},
            'TWTR': {'merger_date': twtr['event_date'], 'reported_date': '2022-10-31', 'trade_date': '2022-10-31',
                     'contract_settle_date': '2022-10-31', 'per_share_usd': str(twitter_price)},
            'intraday_account_cash_availability_confirmed': False, 'model_postings_added': 0,
            'strict_s01': {'admitted': admitted, 'total': len(months),
                           'sha256': sha256(strict.read_bytes()).hexdigest()}}


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--raw', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = json.dumps(audit(args.raw), indent=2, ensure_ascii=False) + '\n'
    target = HERE / 'result.json'
    if args.check:
        if target.read_text() != result:
            raise SystemExit('Квитанция изменилась')
    else:
        target.write_text(result)
    print('Четыре счета KRS: сошлись коэффициент DRE и сумма TWTR, строгий допуск S01 0 из 48')
