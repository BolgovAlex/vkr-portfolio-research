"""Проверка квартальных отчетов KRS и двух цепочек корпоративных записей."""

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
from research.completion.s01_krs_custody.audit import ACCOUNT, NEW_BASE, NEW_ID, NEW_REF, NEW_ROW, iso


HERE = Path(__file__).resolve().parent
MONTHS = ('March', 'June', 'September', 'December')
OLD_WRB = re.compile(LEAD.pattern.replace('CD|SW|SS', 'CD|CDC|SW|SS'))
ANSYS_ROW = re.compile(NEW_ROW.pattern.replace('CD|SW|SNT|S', 'CD|SW|SD'))
ANSYS_EVENTS = {('CD', '03662Q105', 'CASH FROM MERGER'): 'cash',
                ('SW', '03662Q105', 'DELIVER SHARES FOR 871607107'): 'delivery',
                ('SD', '871607107', 'RECEIVE SHARES FOR 03662Q105'): 'receipt',
                ('SW', '871607107', 'RECEIVE SHARES FOR 03662Q105 F'): 'fraction_adjustment',
                ('CD', '03662Q105', 'Cash in Lieu of Fractional Sha'): 'fraction_cash'}


def read_reports(raw):
    manifest = json.loads((HERE / 'sources.json').read_text())
    expected = {f'{year}-{month}.pdf' for year in range(2022, 2026) for month in MONTHS} | {'2026-March.pdf'}
    if set(manifest) != expected:
        raise ValueError('Ожидаются 16 кварталов 2022–2025 и первый квартал 2026')
    checked = {}
    for name, meta in manifest.items():
        path = raw / name
        data = path.read_bytes()
        if (not data.startswith(b'%PDF-') or sha256(data).hexdigest() != meta['sha256']
                or len(data) != meta['bytes']):
            raise ValueError(f'Изменились байты {name}')
        pdf = PdfReader(path)
        year, month = path.stem.split('-')
        cover = pdf.pages[0].extract_text().casefold()
        if len(pdf.pages) != meta['pages'] or month.casefold() not in cover or year not in cover:
            raise ValueError(f'Не совпал квартал или число страниц {name}')
        checked[name] = pdf
    return manifest, checked


def wrb_correction(report):
    accounts = defaultdict(list)
    for page_number, page in enumerate(report.pages, 1):
        for line in page.extract_text(extraction_mode='layout').splitlines():
            lead = OLD_WRB.fullmatch(line)
            if lead is None or lead['security_id'] != '084423102':
                continue
            tail = TAIL.fullmatch(lead['body'])
            if tail is None:
                raise ValueError(f'Не прочитана строка WRB на стр. {page_number}')
            description = ' '.join(tail['description'].split())
            if description.startswith(('Cash in Lieu of Fractional Sha W R BERKLEY',
                                       'STOCK SPLIT 150% EX 11JUL', 'W R BERKLEY CORP STOCK SPLIT 150%')):
                accounts[lead['account']].append({'page': page_number, 'code': lead['code'],
                    'reported_date': iso(tail['reported_date']), 'trade_date': iso(tail['trade_date']),
                    'contract_settle_date': iso(tail['contract_settle_date']) or None,
                    'shares': tail['shares'], 'cash_usd': tail['base_amount']})

    results = []
    for rows in accounts.values():
        split = [row for row in rows if row['code'] == 'SS']
        ordered = sorted((row for row in rows if row['code'] != 'SS'),
                         key=lambda row: (row['trade_date'], row['code'] != 'CDC'))
        if [r['code'] for r in ordered] != ['SW', 'CD', 'CDC', 'CD']:
            raise ValueError('Не совпала цепочка дробной записи и отмены WRB')
        fractional, initial, reversal, replacement = ordered
        if fractional['shares'] != '-0.500':
            raise ValueError('Не совпал размер списанной дроби WRB')
        printed_split = sum(Decimal(row['shares'].replace(',', '')) for row in split)
        if (not split or printed_split % 1 != Decimal('0.500')
                or any(row['trade_date'] != '2024-07-11' for row in split)):
            raise ValueError('Строки распределения WRB не дают ту же дробь')
        if ([r['trade_date'] for r in ordered] != ['2024-07-11', '2024-07-17', '2024-07-25', '2024-07-25']
                or reversal['reported_date'] != initial['reported_date']
                or any(r['contract_settle_date'] for r in ordered[1:])):
            raise ValueError('Не совпали даты записей WRB')
        paid, reversed_cash, final = (Decimal(r['cash_usd']) for r in ordered[1:])
        if paid <= 0 or paid + reversed_cash != 0 or final <= 0:
            raise ValueError('Отмена WRB не обнулила первую запись')
        results.append({'split_rows': len(split), 'split_pages': sorted({row['page'] for row in split}),
                        'printed_split_shares': str(printed_split), 'entries': ordered,
                        'net_of_reversal_usd': str(paid + reversed_cash + final),
                        'sum_of_positive_entries_usd': str(paid + final),
                        'overstatement_if_reversal_omitted_usd': str(paid)})
    if len(results) != 2:
        raise ValueError('Ожидались две отдельные цепочки WRB')
    return results


def anss_exchange(report):
    accounts = defaultdict(lambda: defaultdict(list))
    for page_number, page in enumerate(report.pages, 1):
        lines = page.extract_text(extraction_mode='layout').splitlines()
        account = next((m[1] for line in lines[:12] if (m := ACCOUNT.match(line))), None)
        for i, line in enumerate(lines[:-2]):
            row = ANSYS_ROW.match(line)
            if row is None:
                continue
            code, quantity, desc, trade, price, local_cash = row.groups()
            issue = NEW_ID.match(lines[i + 1])
            event = ANSYS_EVENTS.get((code, issue[1], ' '.join(desc.split()))) if issue else None
            if not event or trade != ('7/25/2025' if event == 'fraction_cash' else '7/18/2025'):
                continue
            settle = re.search(DATE, lines[i + 1])
            reported = re.search(DATE, lines[i + 2])
            base = NEW_BASE.search(lines[i + 1])
            if not account or not reported or not NEW_REF.match(lines[i + 2]) or not base:
                raise ValueError(f'Не прочитаны реквизиты ANSS на стр. {page_number}')
            if (price, local_cash) != base.groups():
                raise ValueError(f'Разошлись номинальные и базовые суммы ANSS на стр. {page_number}')
            if event == 'fraction_adjustment' and 'FRACADJ' not in lines[i + 1]:
                raise ValueError(f'Не подтверждено назначение списания дроби на стр. {page_number}')
            accounts[account][event].append((page_number, Decimal(quantity.replace(',', '')),
                 Decimal(local_cash.replace(',', '')), iso(reported[0]), iso(settle[0]) if settle else None))

    price = Decimal('199.91')
    ratio = Decimal('0.3399')
    cash_in_lieu_price = Decimal('571.20')
    results = []
    implied_bounds = []
    single = ('cash', 'delivery', 'fraction_cash', 'fraction_adjustment')
    for rows in accounts.values():
        if any(len(rows[kind]) != 1 for kind in single) or not rows['receipt']:
            raise ValueError('Нет полного комплекта денежных и акционных записей ANSS')
        cash_page, _, cash, cash_reported, cash_settle = rows['cash'][0]
        sent_page, sent, _, sent_reported, sent_settle = rows['delivery'][0]
        frac_page, adjustment, _, adjustment_reported, adjustment_settle = rows['fraction_adjustment'][0]
        frac_cash_page, _, frac_cash, frac_cash_reported, frac_cash_settle = rows['fraction_cash'][0]
        child = sum(row[1] for row in rows['receipt'])
        expected = -sent * ratio
        tolerance = Decimal('0.0005') * len(rows['receipt'])
        if sent >= 0 or cash != -sent * price or abs(child - expected) > tolerance:
            raise ValueError('Деньги или акции не сходятся с условиями слияния ANSS')
        if (cash_settle is not None or frac_cash_settle is not None or sent_settle != '2025-07-18'
                or adjustment_settle != sent_settle or any(row[4] != sent_settle for row in rows['receipt'])):
            raise ValueError('Не совпали даты расчета ANSS')
        true_fraction = expected % 1
        if (not true_fraction or adjustment >= 0 or child + adjustment != int(expected)
                or (true_fraction * cash_in_lieu_price).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP) != frac_cash):
            raise ValueError('Не совпали целые акции после списания или денежная компенсация дроби ANSS')
        half_cent = Decimal('0.005')
        implied_bounds.append((Fraction(frac_cash - half_cent) / Fraction(true_fraction),
                               Fraction(frac_cash + half_cent) / Fraction(true_fraction)))
        results.append({'cash_page': cash_page, 'parent_exchange_page': sent_page, 'parent_shares_delivered': int(-sent),
                        'cash_usd': str(cash), 'cash_reported_date': cash_reported,
                        'cash_contract_settle_date': None, 'parent_shares_reported_date': sent_reported,
                        'equity_contract_settle_date': sent_settle, 'child_expected': str(expected),
                        'child_sum_of_printed_rows': str(child), 'child_pages': sorted({r[0] for r in rows['receipt']}),
                        'child_rows': len(rows['receipt']), 'quantity_difference': str(child - expected),
                        'sum_rounding_tolerance': str(tolerance), 'child_fraction_from_exact_terms': str(true_fraction),
                        'fraction_adjustment_page': frac_page, 'shares_removed_in_fraction_adjustment': str(-adjustment),
                        'fraction_adjustment_reported_date': adjustment_reported, 'whole_snps_after_adjustment': int(expected),
                        'fraction_cash_page': frac_cash_page, 'fraction_cash_usd': str(frac_cash),
                        'fraction_cash_reported_date': frac_cash_reported, 'fraction_cash_contract_settle_date': None})
    if len(results) != 2:
        raise ValueError('Ожидались два отдельных счета ANSS')
    low, high = max(x[0] for x in implied_bounds), min(x[1] for x in implied_bounds)
    cent_prices = [f'{Decimal(cents) / 100:.2f}' for cents in range(ceil(low * 100), ceil(high * 100))]
    return {'merger_date': '2025-07-17', 'ledger_trade_date': '2025-07-18', 'cash_per_share_usd': str(price),
            'snps_per_anss_share': str(ratio), 'accounts': results,
            'fraction_cash_trade_date': '2025-07-25', 'occ_fraction_share_price_usd': str(cash_in_lieu_price),
            'compatible_fraction_share_prices': {'lower_inclusive': str(low), 'upper_exclusive': str(high),
                                                 'prices_to_cent_usd': cent_prices},
            'occ_fraction_source': 'https://infomemo.theocc.com/infomemos?number=56975',
            'terms_source': 'https://www.sec.gov/Archives/edgar/data/883241/000114036125026139/ef20051970_8k.htm'}


def audit(raw):
    manifest, reports = read_reports(raw)
    strict = HERE.parent / 'm06_reserved_release_review/by_month.csv'
    with strict.open(newline='') as stream:
        rows = list(csv.DictReader(stream))
    admitted = sum(int(row['strict_execution_cash_paths']) > 0 for row in rows)
    if (admitted, len(rows)) != (0, 48):
        raise ValueError('Изменилась базовая редакция строгого допуска')
    return {'quarterly_reports': len(reports), 'document_pages': sum(entry['pages'] for entry in manifest.values()),
            'original_bytes': sum(entry['bytes'] for entry in manifest.values()),
            'wrb': wrb_correction(reports['2024-September.pdf']), 'anss': anss_exchange(reports['2025-September.pdf']),
            'model_postings_added': 0, 'strict_s01': {'admitted': admitted, 'total': len(rows),
                                                    'sha256': sha256(strict.read_bytes()).hexdigest()}}


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--raw', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    rendered = json.dumps(audit(args.raw), indent=2, ensure_ascii=False) + '\n'
    target = HERE / 'result.json'
    if args.check:
        if target.read_text() != rendered:
            raise SystemExit('Квитанция изменилась')
    else:
        target.write_text(rendered)
    print('17 отчетов KRS, два счета WRB, два счета ANSS, строгий допуск S01 0 из 48')
