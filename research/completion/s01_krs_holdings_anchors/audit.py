"""Сверка оценок KRS с ценами основной площадки CTA по составу S02."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import re

from pypdf import PdfReader

from research.completion.s01_monthly_paths.audit import csv_text, frozen_rosters
from research.completion.s01_nasdaq_nocp.audit import read_nocp
from tools.data_foundation.sources_cta_summary import parse_summary


HERE = Path(__file__).resolve().parent
NUMBER = r'[\d,]+\.\d+'
OLD_ROW = re.compile(rf'^\s*([0-9A-Z]{{9}})\s{{2,}}.+?\s{{2,}}{NUMBER}\s{{2,}}({NUMBER})\s{{2,}}({NUMBER})\s{{2,}}')
NEW_ROW = re.compile(rf'^\s*([0-9A-Z]{{9}})\s{{2,}}({NUMBER})\s{{2,}}')


def source(path, expected):
    data = path.read_bytes()
    if len(data) != expected['bytes'] or sha256(data).hexdigest() != expected['sha256']:
        raise ValueError(f'Не совпал источник {path.name}')
    return data


def holdings(path, profile):
    source(path, profile['pdf'])
    report = PdfReader(path)
    if len(report.pages) != profile['pdf']['pages']:
        raise ValueError('Не совпало число страниц KRS')
    selected, marks = [], defaultdict(lambda: defaultdict(set))
    layout = profile.get('position_layout', 'legacy' if profile['portfolio'] == 'S&P 500 INDEX' else 'current')
    if layout not in ('legacy', 'current'):
        raise ValueError('Неизвестный формат строк отчета KRS')
    older = layout == 'legacy'
    date_text = date.fromisoformat(profile['holdings_as_of']).strftime('%-m/%-d/%Y')
    for i, page in enumerate(report.pages, 1):
        lines = page.extract_text(extraction_mode='layout').splitlines()
        if not any(profile['portfolio'] in line and date_text in line and profile['status'] in line
                   for line in lines[:12]):
            continue
        selected.append(i)
        for line in lines:
            match = (OLD_ROW if older else NEW_ROW).match(line)
            if not match or (older and match[2] != match[3]):
                continue
            key = 'CUSIP.' + match[1]
            value = Decimal(match[2].replace(',', ''))
            if value > 0:
                marks[key][value].add(i)
    if not selected or not marks:
        raise ValueError('Не найден раздел портфеля KRS')
    return marks, selected


def compare(day, roster, profile, pdf, cta):
    custody, pages = holdings(pdf, profile)
    aliases = profile.get('cta_aliases', {})
    if any(roster.get(issue) != record['s02_symbol'] for issue, record in aliases.items()):
        raise ValueError('Датированная пара тикеров не соответствует выпуску S02')
    mapped = {issue: aliases[issue]['cta_symbol'] if issue in aliases else symbol for issue, symbol in roster.items()}
    symbols = Counter(mapped.values())
    if any(symbols[record['cta_symbol']] != 1 for record in aliases.values()):
        raise ValueError('Биржевое обозначение соответствует нескольким выпускам')
    raw = source(cta, profile['cta'])
    rows, _, _, _ = parse_summary(raw, sorted(symbol for symbol in symbols if symbols[symbol] == 1), date.fromisoformat(day))
    market = {row['source_symbol']: row for row in rows if row['cta_primary_close_usd'] is not None}
    statuses = Counter()
    output = []
    for issue, symbol in sorted(roster.items()):
        observations = custody.get(issue, {})
        cta_symbol = mapped[issue]
        market_row = market.get(cta_symbol)
        cta_mark = Decimal(str(market_row['cta_primary_close_usd'])) if market_row else None
        custody_mark = next(iter(observations)) if len(observations) == 1 else None
        if issue in aliases and (not market_row or market_row['cta_primary_listing_market'] != 'NYSE'
                                or custody_mark is None or cta_mark != custody_mark):
            raise ValueError(f'Датированный класс NYSE не подтвержден по {issue}')
        if len(observations) > 1:
            status = 'conflicting_krs_prices'
        elif custody_mark is None and cta_mark is None:
            status = 'missing_both'
        elif custody_mark is None:
            status = 'cta_only'
        elif cta_mark is None:
            status = 'krs_only'
        else:
            status = 'exact_price_match' if cta_mark == custody_mark else 'different_prices'
        statuses[status] += 1
        output.append({'signal_date': day, 'security_id': issue, 'ticker_s02': symbol, 'status': status,
                       'krs_price_usd': str(custody_mark) if custody_mark is not None else '',
                       'krs_pages': '|'.join(map(str, sorted(set().union(*observations.values())))),
                       'ticker_cta': cta_symbol,
                       'cta_primary_price_usd': str(cta_mark) if cta_mark is not None else '',
                       'cta_venue': market_row['cta_primary_listing_market'] if market_row else '',
                       'cta_source_line': market_row['cta_primary_source_line'] if market_row else '',
                       'nasdaq_price_usd': '', 'nasdaq_check': ''})
    return output, {'roster_size': len(roster), 'krs_portfolio_pages': pages,
                    'krs_parsed_positive_cusips': len(custody),
                    'krs_parsed_conflicting_cusips': sum(len(v) > 1 for v in custody.values()),
                    'ambiguous_roster_tickers': sorted(symbol for symbol, count in symbols.items() if count > 1),
                    'status_counts': dict(sorted(statuses.items()))}


def compare_nasdaq(raw, rows):
    reports = json.loads((HERE / 'nasdaq_sources.json').read_text())
    candidates = [row for row in rows if row['signal_date'] == '2025-12-31' and row['status'] == 'krs_only']
    controls = [row for row in rows if row['signal_date'] == '2025-12-31' and row['status'] == 'exact_price_match'
                and row['ticker_s02'] != row['ticker_cta']]
    requested = candidates + controls
    if set(reports) != {row['ticker_s02'] for row in requested} or len(reports) != len(requested):
        raise ValueError('Запросы Nasdaq относятся к другому набору выпусков без цены CTA')
    for row in requested:
        symbol = row['ticker_s02']
        record = reports[symbol]
        if 'sha256' not in record:
            row['nasdaq_check'] = 'no_response_saved'
            continue
        prices, receipt = read_nocp(raw / 'nasdaq', symbol)
        if receipt['sha256'] != record['sha256'] or receipt['bytes'] != record['bytes']:
            raise ValueError(f'Не совпал сохраненный ответ Nasdaq по {symbol}')
        if row['ticker_s02'] != row['ticker_cta']:
            row['nasdaq_check'] = 'cta_alias_verified'
            continue
        value = prices.get(row['signal_date'])
        if value is None:
            row['nasdaq_check'] = 'no_date_price_in_response'
            continue
        row['nasdaq_price_usd'] = str(value)
        row['nasdaq_check'] = 'exact_price_match' if value == Decimal(row['krs_price_usd']) else 'different_prices'
    return {'krs_only': dict(sorted(Counter(row['nasdaq_check'] for row in candidates).items())),
            'cta_alias_controls': len(controls), 'responses_requested': len(requested)}


def audit(raw):
    inputs = json.loads((HERE / 'sources.json').read_text())
    _, months, rosters = frozen_rosters(HERE.parents[2])
    if sum(int(month['strict_execution_cash_paths']) > 0 for month in months.values()) != 0:
        raise ValueError('Изменилась базовая редакция строгого допуска')
    rows, parts = [], {}
    for day, profile in inputs.items():
        pdf = raw / profile['pdf']['name']
        cta = raw / profile['cta']['name']
        records, parts[day] = compare(day, rosters[day], profile, pdf, cta)
        rows.extend(records)
    parts['2025-12-31']['nocp_in_krs_only'] = compare_nasdaq(raw, rows)
    return {'by_signal': parts, 'strict_admitted': 0, 'strict_months': len(months), 'model_postings_added': 0}, rows


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--raw', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result, by_issue = audit(args.raw)
    outputs = {'result.json': json.dumps(result, indent=2, ensure_ascii=False) + '\n',
               'by_issue.csv': csv_text(by_issue)}
    for name, rendered in outputs.items():
        path = HERE / name
        data = rendered.encode()
        if args.check:
            if path.read_bytes() != data:
                raise SystemExit(f'Изменился результат {path.name}')
        else:
            path.write_bytes(data)
    print(json.dumps(result, ensure_ascii=False))
