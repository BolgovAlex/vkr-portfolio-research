"""Сверить пропуски статусов S09 с открытыми уведомлениями BZX."""

from argparse import ArgumentParser
from collections import defaultdict
import csv
from datetime import date
import json
from pathlib import Path

from . import broad_bridge as bridge, late_crossstats


HERE = Path(__file__).resolve().parent
URL = 'https://www-api.cboe.com/us/equities/market_statistics/halts/downloads/'
YEARS = range(2017, 2022)
FIELDS = ['Symbol', 'Company Name', 'Market', 'Halt Date', 'Halt Time', 'Reason',
          'Resume Date', 'Quote Time', 'Resume Time']


def frozen_gaps():
    hsic = bridge.hsic
    protocol, settings = hsic.coverage_inputs()
    settings['split_terms'] += (hsic.TERMS,)
    snapshot = hsic.COVERAGE.run(hsic.ROOT, protocol, **settings)
    gaps = set(map(tuple, snapshot['missing_off_roster_trade_states']))
    symbols = bridge.last_known_symbols(gaps)
    symbols.update(late_crossstats.dated_successors(gaps, symbols))
    if len(gaps) != 668 or {(day, row['security_id']) for (day, _), row in symbols.items()} != gaps:
        raise ValueError('Изменились закрепленные пропуски торгового статуса')
    return symbols


def read_halts(raw):
    receipts = json.loads((HERE / 'cboe_bzx_sources.json').read_bytes())
    names = [f'BatsHalts{year}.csv' for year in YEARS]
    if [row['file'] for row in receipts] != names:
        raise ValueError('Изменился перечень годовых файлов BZX')
    archives, rows = [], []
    for receipt, year in zip(receipts, YEARS, strict=True):
        name = receipt['file']
        path = raw / name
        if (receipt['status'], receipt['url'], receipt['bytes'], receipt['sha256']) != (
                200, URL + name, path.stat().st_size, bridge.run.digest(path)):
            raise ValueError(f'Отличается исходный файл BZX {name}')
        with path.open(newline='') as stream:
            reader = csv.DictReader(stream)
            if reader.fieldnames != FIELDS:
                raise ValueError(f'Отличаются поля BZX {name}')
            reports = [(index, row) for index, row in enumerate(reader, 2)]
        halt_dates = []
        seen = set()
        for index, row in reports:
            start, end = [date.fromisoformat(row[key]) for key in ('Halt Date', 'Resume Date')]
            key = tuple(row.values())
            if row['Market'] != 'BZX' or start.year != year or start > end or key in seen:
                raise ValueError(f'Неоднозначная запись BZX {name}:{index}')
            seen.add(key)
            halt_dates.append(start)
            rows.append((name, index, start, end, row))
        archives.append({'file': name, 'rows': len(reports), 'first_halt': min(halt_dates).isoformat(),
                         'last_halt': max(halt_dates).isoformat()})
    return archives, rows


def audit(raw):
    symbols = frozen_gaps()
    session_count = {date.fromisoformat(day): 0 for day, _ in symbols}
    by_ticker = defaultdict(list)
    for (day, ticker), row in sorted(symbols.items()):
        by_ticker[ticker].append((date.fromisoformat(day), row['security_id']))
    archives, notices = read_halts(raw)
    overlaps = []
    for name, line, start, end, notice in notices:
        for day in session_count:
            session_count[day] += start <= day <= end
        for day, issue in by_ticker[notice['Symbol']]:
            if start <= day <= end:
                overlaps.append({'day': day.isoformat(), 'security_id': issue, 'file': name, 'line': line, **notice})
    return {'strict_missing_statuses': len(symbols), 'checked_sessions': len(session_count), 'archive_rows': len(notices),
            'archives': archives, 'sessions_with_any_bzx_notification': sum(count > 0 for count in session_count.values()),
            'notifications_covering_checked_sessions': sum(session_count.values()),
            'ticker_date_matches': overlaps, 'strict_statuses_added': 0, 'order_outcomes_added': 0}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--raw', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    report = audit(args.raw)
    data = json.dumps(report, indent=2) + '\n'
    destination = HERE / 'cboe_bzx.json'
    if args.check:
        if destination.read_text() != data:
            raise ValueError('Не совпал итог сверки BZX')
    else:
        destination.write_text(data)
    print(json.dumps(report))


if __name__ == '__main__':
    main()
