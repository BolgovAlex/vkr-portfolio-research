"""Проверить дневное покрытие 478 символов и отдельно сверить отметки Nasdaq."""

from argparse import ArgumentParser
from collections import Counter
import csv
from decimal import Decimal
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from ..dec03_cta_reconciliation.audit import load_cta_module
from ..spy_close_comparison.audit import PARSER_SHA256, parse_summary


HERE = Path(__file__).resolve().parent
ANNUAL = HERE.parent
PREVIOUS, NEW = '2026-12-01', '2026-12-02'
DATES = (PREVIOUS, NEW)
BASE_REVISION = '3c378db02e0e713f584b832e86ef8ba72784310c'
BASE_SHA = 'f1654b228ce95a56804425b1a558de192dad6ffee363bb8e9163e2370469ffe8'
CTA_CODE_SHA = 'b7de21db466fb3a3595c26a1e38d7160f8dd3fc05c6365322b324705e8beaadb'
NEW_CTA_SHA = '7be87b898dff9829b0ded37607fd627f6a96c87d9e4e415938dc5963ac3040a3'
CTA_ZIP_SHA = '9719c5a43d45cf743feae9c2d224a6a4dc0f96114dce69a8de4f1a40686e0e07'
DAILY_HISTORICAL = ANNUAL / 'dec03_nocp_reconciliation/daily_historical_comparison.csv'
NASDAQ_TABLE_SHA = '979d2dd2f0f811399d5022ebf3abdb6376be03ff029c62f26d6afb9cd2723b53'
CTA_FIELDS = {
    'cta_primary_market': 'cta_primary_market',
    'cta_primary_close_usd': 'primary_close_usd',
    'cta_primary_volume': 'primary_shares',
    'cta_primary_source_line': 'primary_source_line',
    'cta_consolidated_close_usd': 'cta_consolidated_close_usd',
    'cta_consolidated_source_line': 'consolidated_source_line',
}


def verified_bytes(path, expected_sha):
    payload = path.read_bytes()
    if sha256(payload).hexdigest() != expected_sha:
        raise ValueError(f'Не совпал SHA-256 входа {path}')
    return payload


def load_baseline():
    base = json.loads(verified_bytes(ANNUAL / 'cta_result.json', BASE_SHA))
    symbols = set(base['target_symbols'])
    sessions = base['daily_source_observations']
    dates = [session['date'] for session in sessions]
    if (len(symbols), len(base['target_symbols']), base['target_symbol_count']) != (478, 478, 478):
        raise ValueError('Изменился знаменатель CTA')
    if (len(dates) != base['calendar_sessions'] or len(dates) != len(set(dates))
            or dates != sorted(dates) or dates[-1] != PREVIOUS or NEW in dates
            or base['as_of_session'] != PREVIOUS
            or base['completed_transitions'] != len(dates) - 1
            or any(session['status'] != 'verified' for session in sessions)
            or NEW_CTA_SHA in {session['body_sha256'] for session in sessions}):
        raise ValueError('Базовый календарь или новизна файла CTA не подтверждены')
    if (sum(session['primary'] for session in sessions) != base['primary_rows']
            or sum(base['primary_rows_by_market'].values()) != base['primary_rows']):
        raise ValueError('Счетчики первичных строк базового CTA расходятся')
    return base, symbols


def load_cta(archive_path, symbols, baseline_last_day):
    verified_bytes(ANNUAL / 'cta.py', CTA_CODE_SHA)
    verified_bytes(archive_path, CTA_ZIP_SHA)
    day_marks = load_cta_module(parse_summary).day_marks
    with TemporaryDirectory() as folder, ZipFile(archive_path) as archive:
        folder = Path(folder)
        name = baseline_last_day['file']
        for suffix in ('.gz', '.json'):
            member = name + suffix
            (folder / member).write_bytes(archive.read('source/' + member))
        prev_receipt, prev_rows = day_marks(folder, PREVIOUS, symbols)
    receipt, rows = day_marks(ANNUAL / 'dec03_cta_reconciliation/raw', NEW, symbols)
    if (prev_receipt != baseline_last_day or receipt['status'] != 'verified'
            or receipt['body_sha256'] != NEW_CTA_SHA):
        raise ValueError('Разбор CTA не совпал с принятыми дневными квитанциями')
    output = {}
    for day, daily_rows in ((PREVIOUS, prev_rows), (NEW, rows)):
        by_symbol = {row['symbol']: row for row in daily_rows}
        if (len(by_symbol) != len(daily_rows) or not by_symbol.keys() <= symbols
                or any(row['date'] != day for row in daily_rows)):
            raise ValueError(f'Нарушена уникальность или область ключа CTA за {day}')
        output[day] = by_symbol
    return {PREVIOUS: prev_receipt, NEW: receipt}, output


def load_nasdaq(symbols):
    payload = verified_bytes(DAILY_HISTORICAL, NASDAQ_TABLE_SHA)
    rows = list(csv.DictReader(StringIO(payload.decode('utf-8'), newline='')))
    regular = {
        row['symbol']: row for row in rows
        if row['tradable_scope'] == 'true' and row['observation_type'] == 'provisional_regular_close'
    }
    rights = [row for row in rows if row['observation_type'] == 'merger_cash_right']
    if len(rows) != 150 or len(regular) != 149 or len(rights) != 1 or not regular.keys() <= symbols:
        raise ValueError('Изменился состав 149 отметок Nasdaq и отдельного права TECH')
    tech = rights[0]
    if (tech['symbol'] != 'TECH' or tech['symbol'] not in symbols or tech['symbol'] in regular
            or tech['tradable_scope'] != 'false' or tech['cash_right_usd_per_share'] != '73.00'
            or tech['volume_2026_12_02'] != 'N/A'):
        raise ValueError('Изменилась классификация TECH')
    for row in regular.values():
        for day in DATES:
            price = Decimal(row[f"daily_historical_{day.replace('-', '_')}_usd"])
            if not price.is_finite() or price <= 0:
                raise ValueError(f"Нет положительной обычной цены Nasdaq за {day} для {row['symbol']}")
    return regular, tech


def summarize_day(receipt, marks, symbols, nasdaq_symbols, tech_symbol):
    primary = {symbol for symbol, row in marks.items() if row['primary_close_usd'] is not None}
    consolidated_only = marks.keys() - primary
    primary_by_market = Counter(marks[symbol]['cta_primary_market'] for symbol in primary)
    if (len(primary) != receipt['primary'] or len(consolidated_only) != receipt['consolidated_without_primary']
            or len(symbols - marks.keys()) != receipt['neither_positive']
            or any(not marks[symbol]['cta_primary_market'] or Decimal(marks[symbol]['primary_shares']) <= 0
                   for symbol in primary)):
        raise ValueError(f"Расходятся цены, объемы или счетчики CTA за {receipt['date']}")
    any_cta = marks.keys()
    regular_covered = any_cta | nasdaq_symbols
    with_tech = regular_covered | {tech_symbol}
    return {
        'cta': receipt,
        'cta_primary_by_market': dict(sorted(primary_by_market.items())),
        'cta_consolidated_only_symbols': sorted(consolidated_only),
        'nasdaq_daily_historical_regular': len(nasdaq_symbols),
        'cta_primary_and_nasdaq_regular_symbols': sorted(primary & nasdaq_symbols),
        'cta_any_and_nasdaq_regular_symbols': sorted(any_cta & nasdaq_symbols),
        'cta_any_only': len(any_cta - nasdaq_symbols),
        'nasdaq_regular_only': len(nasdaq_symbols - any_cta),
        'either_regular_coverage': len(regular_covered),
        'missing_regular_symbols': sorted(symbols - regular_covered),
        'tech_has_positive_cta': tech_symbol in any_cta,
        'coverage_including_separate_tech_row': len(with_tech),
        'missing_including_separate_tech_row': len(symbols - with_tech),
    }


def render_cohort(symbols, marks, regular, tech):
    rows = []
    for symbol in sorted(symbols):
        row = {'symbol': symbol}
        tech_mark = tech if symbol == tech['symbol'] else {}
        for day in DATES:
            label = day[5:].replace('-', '')
            cta = marks[day].get(symbol, {})
            row.update({f'{label}_{column}': cta.get(field) for column, field in CTA_FIELDS.items()})
            field = f"daily_historical_{day.replace('-', '_')}_usd"
            row[f'{label}_nasdaq_regular_usd'] = regular.get(symbol, {}).get(field)
            row[f'{label}_tech_daily_historical_diagnostic_usd'] = tech_mark.get(field)
        row['1202_tech_cash_right_usd_per_share'] = tech_mark.get('cash_right_usd_per_share')
        rows.append(row)
    stream = StringIO(newline='')
    writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode('utf-8')


def audit(archive_path):
    base, symbols = load_baseline()
    sources, marks = load_cta(archive_path, symbols, base['daily_source_observations'][-1])
    regular, tech = load_nasdaq(symbols)
    daily = {day: summarize_day(sources[day], marks[day], symbols, regular.keys(), tech['symbol'])
             for day in DATES}
    extended_market = Counter(base['primary_rows_by_market'])
    extended_market.update(daily[NEW]['cta_primary_by_market'])
    cohort_csv = render_cohort(symbols, marks, regular, tech)
    result = {
        'target_symbol_count': len(symbols),
        'source_sha256': {
            'baseline_cta_result': BASE_SHA, 'cta_day_marks_code': CTA_CODE_SHA,
            'pinned_cta_parser': PARSER_SHA256, 'cta_sources_zip': CTA_ZIP_SHA,
            'nasdaq_daily_historical_comparison_csv': NASDAQ_TABLE_SHA,
        },
        'baseline_cta_revision': BASE_REVISION,
        'daily_coverage': daily,
        'tech': {
            'symbol': tech['symbol'],
            'dec01_last_close_usd': tech['daily_historical_2026_12_01_usd'],
            'dec02_stale_daily_historical_usd': tech['daily_historical_2026_12_02_usd'],
            'dec02_cash_right_usd_per_share': tech['cash_right_usd_per_share'],
            'credit_time_known': False,
        },
        'cta_positive_symbols_only_dec01': sorted(marks[PREVIOUS].keys() - marks[NEW].keys()),
        'cta_positive_symbols_only_dec02': sorted(marks[NEW].keys() - marks[PREVIOUS].keys()),
        'cta_extension': {
            'baseline_as_of_session': PREVIOUS,
            'added_session': NEW,
            'baseline_sessions': base['calendar_sessions'],
            'sessions_including_opening_mark': base['calendar_sessions'] + 1,
            'completed_calendar_transitions': base['completed_transitions'] + 1,
            'target_transitions': base['target_transitions'],
            'baseline_primary_rows': base['primary_rows'],
            'added_primary_rows': sources[NEW]['primary'],
            'primary_rows': sum(extended_market.values()),
            'primary_rows_by_market': dict(sorted(extended_market.items())),
        },
        'cohort_csv_sha256': sha256(cohort_csv).hexdigest(),
    }
    return cohort_csv, (json.dumps(result, indent=2, ensure_ascii=False) + '\n').encode('utf-8')


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--sources-zip', type=Path, required=True, help='Сохраненный малый архив CTA и IBM')
    parser.add_argument('--check', action='store_true', help='Проверить сохраненные выходы побайтно')
    args = parser.parse_args()
    cohort_csv, result_json = audit(args.sources_zip)
    for name, content in (('cohort.csv', cohort_csv), ('result.json', result_json)):
        path = HERE / name
        if args.check:
            if path.read_bytes() != content:
                raise SystemExit(f'Расходится сохраненный файл {path}')
        else:
            path.write_bytes(content)
    print('Проверено 478 символов, 2 даты CTA и 149 обычных отметок Nasdaq с отдельной строкой TECH')


if __name__ == '__main__':
    main()
