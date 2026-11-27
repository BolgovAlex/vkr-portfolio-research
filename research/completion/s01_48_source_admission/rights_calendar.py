"""Сверка календаря дивидендов с флагами событий на составах S01."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import gzip
from hashlib import sha256
import json
from pathlib import Path

import pandas as pd

from research.completion.s01_48_source_admission.audit import (
    COMPLETION, HERE, LATE_CANDIDATES, dated_assignments, groups_for_signals, schedules_from_calendar,
)
from research.completion.s01_oct23.rights_audit import CALENDAR_URL, calendar_date
from research.completion.s01_primary_price_panel import audit as panel
from tools.data_foundation import m02_reserved_quotes as quotes
from tools.data_foundation.m02_reserved_roster import archive_records


def load_calendar(folder, targets, frozen_receipts=None):
    published, receipts = {}, {}
    for day, symbols in sorted(targets.items()):
        path = folder / f'NASDAQ_DIVIDEND_{day}.json'
        if not path.exists() or (frozen_receipts is not None and day not in frozen_receipts):
            continue
        raw = path.read_bytes()
        document = json.loads(raw, parse_float=Decimal)
        calendar = document['data']['calendar']
        assert document['status']['rCode'] == 200
        assert datetime.strptime(calendar['asOf'], '%a, %b %d, %Y').date() == date.fromisoformat(day)
        rows = calendar['rows'] or []
        receipts[day] = {'file': path.name, 'bytes': len(raw), 'sha256': sha256(raw).hexdigest(), 'rows': len(rows)}
        published[day] = defaultdict(list)
        for row in rows:
            assert calendar_date(row['dividend_Ex_Date']) == day
            if row['symbol'] in symbols:
                published[day][row['symbol']].append(row)
    if frozen_receipts is not None and receipts != frozen_receipts:
        raise ValueError('Квитанции календаря дивидендов изменились')
    return published, receipts


def normalized_terms(rows, ex_day, file_read, symbol):
    if not file_read:
        return 'calendar_file_unavailable', {}, False
    if symbol is None:
        return 'symbol_not_resolved', {}, False
    if not rows:
        return 'not_listed', {}, False
    if len(rows) != 1:
        return 'multiple_rows', {}, False
    row = rows[0]
    fields = {'announcement_date': 'announcement_Date', 'record_date': 'record_Date',
              'payment_date': 'payment_Date', 'rate_reported': 'dividend_Rate'}
    terms = {name: (row.get(field) or '') for name, field in fields.items()}
    try:
        dates = {name: calendar_date(terms[name]) for name in ('record_date', 'payment_date')}
        if terms['announcement_date']:
            dates['announcement_date'] = calendar_date(terms['announcement_date'])
        rate = Decimal(str(terms['rate_reported']))
        if not rate.is_finite() or rate <= 0:
            raise ValueError('Неположительная сумма')
    except (InvalidOperation, ValueError, TypeError):
        return 'incomplete_or_unparsed', terms, False
    dates_in_order = (dates.get('announcement_date', ex_day) <= ex_day <= dates['record_date'] <= dates['payment_date'])
    return 'terms_observed', {**terms, **dates}, dates_in_order


def provider_flags(root, groups, schedules):
    key = ['signal_date', 'security_id']
    early = pd.read_parquet(root / COMPLETION / 'm02_reserved_quotes/signal_coverage.parquet',
                            columns=[*key, 'ticker', 'provider_ticker', 'provider_symbol_matches', 'archive_sha256'])
    early = early.loc[early.signal_date.lt('2024-01-01') & early.provider_symbol_matches]
    late = pd.read_parquet(root / LATE_CANDIDATES, columns=[*key, 'ticker', 'provider_ticker'])
    links = pd.concat([early.drop(columns='provider_symbol_matches'), late], ignore_index=True)
    assert not links.duplicated(key).any()
    records = archive_records()
    terminal = next(reversed(schedules.values()))[-1]
    archives, covered = {}, defaultdict(set)
    events = defaultdict(dict)
    for signal, security, ticker, provider, digest in links.itertuples(index=False, name=None):
        if security not in groups[signal]['pre_signal'] or ticker not in records:
            continue
        if ticker not in archives:
            archives[ticker] = quotes.read_archive(records[ticker], terminal)
        archive = archives[ticker]
        if archive.symbol != provider or (pd.notna(digest) and digest != archive.receipt['sha256']):
            raise ValueError(f'Архив не соответствует датированному источнику {signal} {security}')
        covered[signal].add(security)
        period = set(schedules[signal])
        for kind, days in archive.events.items():
            for day in period & days:
                events[signal].setdefault((security, day), set()).add(kind)
    return covered, events


def audit(root, raw, frozen_receipts=None):
    monthly = panel.monthly_paths
    _, months, rosters = monthly.frozen_rosters(root)
    schedules, _ = schedules_from_calendar(months)
    groups = groups_for_signals(root, months, rosters)
    targets, lookups, retired = dated_assignments(root, rosters, schedules)
    published, receipts = load_calendar(raw, targets, frozen_receipts)
    covered, provider = provider_flags(root, groups, schedules)
    by_month, evidence = [], []
    for signal, sessions in schedules.items():
        counts = Counter()
        for day in sessions:
            symbols = lookups[signal, day]
            for security in sorted(groups[signal]['pre_signal']):
                symbol, _ = symbols.get(security, (None, None))
                archive_flags = provider[signal].get((security, day), set())
                terms = published.get(day, {}).get(symbol, [])
                if not (archive_flags or terms):
                    continue
                end = retired.get(security, {}).get('first_session_with_successor')
                after_retirement = end is not None and day >= end
                flags = set() if after_retirement else archive_flags
                state, details, normal_order = normalized_terms(terms, day, day in published, symbol)
                if after_retirement:
                    state = 'original_ticker_flag_after_issue_retired'
                counts['unattributed_provider_flags_after_retirement'] += bool(archive_flags) and after_retirement
                counts['provider_event_rows'] += bool(flags)
                counts['provider_dividend_flags'] += 'dividends' in flags
                counts['calendar_dividend_rows'] += len(terms)
                counts['calendar_terms_observed'] += state == 'terms_observed'
                counts['calendar_terms_and_provider_dividend_flag'] += state == 'terms_observed' and 'dividends' in flags
                counts['calendar_rows_requiring_review'] += bool(terms) and not normal_order
                evidence.append({'signal': signal, 'ex_session': day, 'security_id': security, 'symbol': symbol,
                                 'at_entry': day == sessions[0], 'at_exit': day == sessions[-1],
                                 'provider_event_types': '|'.join(sorted(flags)),
                                 'unattributed_event_types_after_retirement': '|'.join(sorted(archive_flags - flags)),
                                 'calendar_file_read': day in published, 'calendar_terms_state': state,
                                 'calendar_row_count': len(terms), 'usual_date_order': normal_order if terms else None,
                                 **dict.fromkeys(('announcement_date', 'record_date', 'payment_date', 'rate_reported')), **details})
        columns = ('provider_event_rows', 'provider_dividend_flags', 'calendar_dividend_rows',
                   'calendar_terms_observed', 'calendar_terms_and_provider_dividend_flag', 'calendar_rows_requiring_review',
                   'unattributed_provider_flags_after_retirement')
        by_month.append({'signal': signal, 'sessions_total': len(sessions),
                         'calendar_files_read': sum(day in published for day in sessions),
                         'pre_signal_issues': len(groups[signal]['pre_signal']), 'issues_with_provider_archive': len(covered[signal]),
                         **{column: counts[column] for column in columns}})
    return by_month, evidence, {'source_url_prefix': CALENDAR_URL, 'receipts': receipts}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--calendar', type=Path, required=True)
    parser.add_argument('--out', type=Path, default=HERE)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    receipts_path = args.out / 'dividend_receipts.json'
    frozen = json.loads(receipts_path.read_text())['receipts'] if args.check else None
    months, events, receipt = audit(Path.cwd(), args.calendar, frozen)
    outputs = {'dividends_by_month.csv': panel.monthly_paths.csv_text(months).encode(),
               'dividend_events.csv.gz': gzip.compress(panel.monthly_paths.csv_text(events).encode(), mtime=0),
               'dividend_receipts.json': (json.dumps(receipt, ensure_ascii=False, indent=2) + '\n').encode()}
    for name, content in outputs.items():
        path = args.out / name
        if args.check:
            if path.read_bytes() != content:
                raise ValueError(f'Не воспроизведен файл {path}')
        else:
            path.write_bytes(content)
    print(f"Даты календаря: {len(receipt['receipts'])}, строки событий: {len(events)}")


if __name__ == '__main__':
    main()
