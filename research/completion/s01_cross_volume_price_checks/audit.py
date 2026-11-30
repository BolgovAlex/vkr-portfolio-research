"""Сопоставление подтвержденного объема Nasdaq с отдельными ценовыми источниками."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
import csv
from decimal import Decimal
import gzip
from hashlib import sha256
import json
from pathlib import Path

import pandas as pd

from research.completion.s01_monthly_paths.audit import csv_text
from research.completion.s01_oct23.prices_audit import archive_marks
from research.completion.s01_oct23_fund_prices.audit import COMPARISON_LIMIT, fund_prices
from tools.data_foundation import m02_reserved_quotes as quotes


HERE = Path(__file__).resolve().parent
CROSS_LINKS = HERE.parent / 's01_nasdaq_cross_volume/boundary_links.csv.gz'
SIGNAL_COVERAGE = quotes.OUT / 'signal_coverage.parquet'
QUOTE_SIGNATURE = ('ticker', 'provider_ticker', 'archive_sha256')
MATCHED_FIELDS = ('symbol', 'nasdaq_closing_cross_shares', 'crossstats_listing_market', 'dated_transfer_venue')


def input_groups(manifest):
    links_bytes = CROSS_LINKS.read_bytes()
    if (sha256(links_bytes).hexdigest() != manifest['cross_links_sha256'] or
            sha256(SIGNAL_COVERAGE.read_bytes()).hexdigest() != manifest['signal_coverage_sha256']):
        raise ValueError('Изменился датированный вход CrossStats или S02')
    groups = defaultdict(list)
    for row in csv.DictReader(gzip.decompress(links_bytes).decode().splitlines()):
        groups[row['session'], row['security_id']].append(row)

    tickers = defaultdict(dict)
    for (day, issue), group in groups.items():
        if any(len({row[field] for row in group}) != 1 for field in MATCHED_FIELDS):
            raise ValueError(f'Несогласованные записи Nasdaq {day} для {issue}')
        if int(group[0]['nasdaq_closing_cross_shares']) <= 0:
            raise ValueError(f'Отсутствует положительный объем Nasdaq {day} для {issue}')
        tickers[day][issue] = group[0]['symbol']
    if len(tickers) != 49:
        raise ValueError('Объемы должны покрывать все 49 границ')
    return groups, tickers


def archive_control(groups, days):
    frozen = pd.read_parquet(SIGNAL_COVERAGE, columns=['signal_date', 'security_id', *QUOTE_SIGNATURE])
    frozen['signal_date'] = frozen.signal_date.astype(str)
    signatures = frozen.set_index(['signal_date', 'security_id'], verify_integrity=True).to_dict(orient='index')
    needed = pd.DataFrame([signatures[row['signal'], row['security_id']] for group in groups.values() for row in group])
    checked = archive_marks(days, needed.drop_duplicates(), by_signature=True)
    return signatures, checked


def link_prices(groups, prices, signatures, history):
    output = []
    for (day, issue), group in sorted(groups.items()):
        observed = group[0]
        iwb, itot = (prices[day, fund].get(issue) for fund in ('IWB', 'ITOT'))
        consensus = iwb if iwb is not None and iwb == itot else None
        independent = {Decimal(row['nasdaq_nocp_usd']) for row in group if row['nasdaq_nocp_usd']}
        if len(independent) > 1:
            raise ValueError(f'Несогласованные значения Nasdaq NOCP {day} для {issue}')
        official = next(iter(independent), None)
        dated_signatures = {tuple(signatures[row['signal'], issue][field] for field in QUOTE_SIGNATURE) for row in group}
        archived = {history.get(signature, {}).get(day) for signature in dated_signatures}
        archived.discard(None)
        nominal_values = {bar[2] for bar in archived}
        if len(nominal_values) > 1:
            raise ValueError(f'Несогласованные архивные цены {day} для {issue}')
        daily = next(iter(nominal_values), None)
        agreeing = abs(daily / consensus - 1) <= COMPARISON_LIMIT if daily is not None and consensus is not None else ''
        primary_nasdaq = (observed['crossstats_listing_market'] == 'Q'
                          or observed['dated_transfer_venue'] == 'NASDAQ')
        output.append({'session': day, 'security_id': issue, 'symbol': observed['symbol'],
                       'pre_signal_scope': any(row['pre_signal_scope'] == 'True' for row in group),
                       'primary_nasdaq_witness': primary_nasdaq, 'crossstats_line': observed['crossstats_line'],
                       'crossstats_listing_market': observed['crossstats_listing_market'],
                       'nasdaq_closing_cross_shares': int(observed['nasdaq_closing_cross_shares']),
                       'iwb_price_usd': str(iwb) if iwb is not None else '',
                       'itot_price_usd': str(itot) if itot is not None else '',
                       'funds_common_price_usd': str(consensus) if consensus is not None else '',
                       'no_cp_usd': str(official) if official is not None else '',
                       'funds_equal_to_no_cp': consensus == official if consensus is not None and official is not None else '',
                       'nominal_archive_usd': str(daily) if daily is not None else '',
                       'funds_within_5bp_of_archive': agreeing})
    return output


def summarize(rows):
    c = Counter()
    for row in rows:
        c['positive_volume'] += 1
        c['both_funds'] += bool(row['itot_price_usd'] and row['iwb_price_usd'])
        c['equal_fund_prices'] += bool(row['funds_common_price_usd'])
        c['official_no_cp'] += bool(row['no_cp_usd'])
        c['fund_price_equals_no_cp'] += row['funds_equal_to_no_cp'] is True
        c['fund_price_differs_from_no_cp'] += row['funds_equal_to_no_cp'] is False
        c['fund_price_within_5bp_of_archive'] += row['funds_within_5bp_of_archive'] is True
        c['fund_price_over_5bp_from_archive'] += row['funds_within_5bp_of_archive'] is False
    return dict(c)


def audit(raw):
    manifest = json.loads((HERE / 'sources.json').read_text())
    groups, symbols = input_groups(manifest)
    reports = manifest['fund_reports']
    if set(reports) != {f'{fund}_{day}.json' for day in symbols for fund in ('IWB', 'ITOT')}:
        raise ValueError('Нужны два сохраненных ответа фонда на каждой границе')
    prices = {}
    for day, dated in symbols.items():
        for fund in ('IWB', 'ITOT'):
            name = f'{fund}_{day}.json'
            prices[day, fund] = fund_prices(raw / name, reports[name], dated)
    signatures, history = archive_control(groups, sorted(symbols))
    rows = link_prices(groups, prices, signatures, history)
    ledger = HERE.parent / 'm06_reserved_release_review/by_month.csv'
    with ledger.open(newline='') as stream:
        monthly = list(csv.DictReader(stream))
    if len(monthly) != 48 or any(int(row['strict_execution_cash_paths']) > 0 for row in monthly):
        raise ValueError('Изменилась базовая редакция строгого допуска')
    return {'boundary_dates': len(symbols), 'dated_issues_with_positive_cross': summarize(rows),
            'pre_signal_dated_issues': summarize(row for row in rows if row['pre_signal_scope']),
            'primary_nasdaq_dated_issues': summarize(row for row in rows if row['primary_nasdaq_witness']),
            'fund_no_cp_differences': [row for row in rows if row['funds_equal_to_no_cp'] is False],
            'model_postings_added': 0, 'strict_admitted_months': 0, 'strict_months': len(monthly)}, rows


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--raw', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    output, rows = audit(args.raw)
    contents = {'result.json': json.dumps(output, indent=2, ensure_ascii=False) + '\n',
                'by_issue_date.csv': csv_text(rows)}
    for name, rendered in contents.items():
        path = HERE / name
        data = rendered.encode()
        if args.check:
            if path.read_bytes() != data:
                raise SystemExit(f'Изменился результат {name}')
        else:
            path.write_bytes(data)
    print(json.dumps(output, ensure_ascii=False))
