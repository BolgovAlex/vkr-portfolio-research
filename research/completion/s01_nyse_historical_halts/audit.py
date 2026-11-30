"""Сопоставление публичных сообщений NYSE об остановках с датами S01."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
import csv
from datetime import date, datetime
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from urllib.parse import urlencode

import exchange_calendars as xcals

from research.completion.s01_48_source_admission import audit as source


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
BOUNDARIES = HERE.parent / 's01_boundary_evidence_gap/by_boundary.csv'
ARCHIVE_PROOF = ROOT / 'research/algorithm_growth/round6/published_exit_auction/late_crossstats.json'
API = 'https://www.nyse.com/api/trade-halts/historical/filter'
PAGE_SIZE = 50
PILOT = '2023-09-29'
KEY_FIELDS = ('formatedHaltDate', 'formatedHaltTime', 'symbol', 'issuerName', 'sourceExchange',
              'reason', 'formatedResumptionDate', 'formatedResumptionTime')
CSV_FIELDS = ['Halt Date', 'Halt Time', 'Symbol', 'Name', 'Exchange', 'Reason',
              'Resume Date', 'NYSE Resume Time']


def url(day, page):
    query = {'symbol': '', 'reason': '', 'sourceExchange': '', 'haltDateFrom': day, 'haltDateTo': day,
             'filterToken': '', 'max': PAGE_SIZE, 'offset': (page - 1) * PAGE_SIZE, 'pageNumber': page,
             'sortOrder': '', 'sortType': ''}
    return f'{API}?{urlencode(query)}'


def read_pages(raw, day):
    rows, receipts = [], {}
    total = None
    page = 1
    while total is None or (page - 1) * PAGE_SIZE < total:
        name = f'{day}-{page}.json'
        body = (raw / name).read_bytes()
        data = json.loads(body)
        if total is None:
            total = data['totalCount']
        batch = data['results']
        if total != data['totalCount'] or len(batch) != min(PAGE_SIZE, total - (page - 1) * PAGE_SIZE):
            raise ValueError(f'Не совпало число записей для {name}')
        for row in batch:
            if row['formatedHaltDate'] != day:
                raise ValueError(f'Иная дата остановки в ответе {name}')
            rows.append(row)
        receipts[name] = {'url': url(day, page), 'rows': len(batch), 'total_count': total,
                          'bytes': len(body), 'sha256': sha256(body).hexdigest()}
        page += 1
    return rows, receipts


def event_key(row):
    return tuple(row[field] or '' for field in KEY_FIELDS if field != 'issuerName')


def archive_rows(path, days, routes):
    body = path.read_bytes()
    proof = json.loads(ARCHIVE_PROOF.read_text())['nyse_halt_archive']
    if len(body) != proof['bytes'] or sha256(body).hexdigest() != proof['sha256']:
        raise ValueError('Архив NYSE должен совпадать со снимком S09')
    relevant_days = defaultdict(set)
    for day, symbol in routes:
        relevant_days[symbol].add(day)
    started, carry = defaultdict(list), defaultdict(list)
    date_bounds = set()
    with StringIO(body.decode('utf-8-sig'), newline='') as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != CSV_FIELDS:
            raise ValueError('Новый формат исторического CSV NYSE')
        for line, values in enumerate(reader, 2):
            row = dict(zip(KEY_FIELDS, (values[field] for field in CSV_FIELDS), strict=True))
            start, end = row['formatedHaltDate'], row['formatedResumptionDate']
            date_bounds.add(start)
            if start in days:
                started[start].append((line, row))
            if end and end != 'See Subsequent Halt' and row['formatedResumptionTime']:
                for day in relevant_days.get(row['symbol'], ()):
                    if start < day <= end:
                        carry[day].append((line, row))
    info = {'url': proof['url'], 'sha256': proof['sha256'], 'bytes': len(body), 'rows': line - 1,
            'first_halt_date': min(date_bounds), 'last_halt_date': max(date_bounds)}
    if info['rows'] != proof['records']:
        raise ValueError('Число строк исторического CSV NYSE не совпало со снимком')
    if not (min(days) >= info['first_halt_date'] and max(days) <= info['last_halt_date']):
        raise ValueError('Календарь S01 выходит за диапазон снимка NYSE')
    return started, carry, info


def timing(row, close):
    start = datetime.fromisoformat(f"{row['formatedHaltDate']}T{row['formatedHaltTime']}")
    end_date, end_time = row['formatedResumptionDate'], row['formatedResumptionTime']
    end = (datetime.fromisoformat(f'{end_date}T{end_time}')
           if end_date and end_date != 'See Subsequent Halt' and end_time else None)
    if start > close:
        return 'after_scheduled_close'
    if end is None:
        return 'resumption_not_published'
    if end < start:
        return 'inconsistent_resumption'
    if end <= close:
        return 'resumed_by_scheduled_close'
    return 'spans_scheduled_close'


def csv_text(rows):
    stream = StringIO(newline='')
    writer = csv.DictWriter(stream, fieldnames=rows[0], lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue()


def audit(raw_csv, raw_json):
    with BOUNDARIES.open(newline='') as stream:
        boundaries = {r['session'] for r in csv.DictReader(stream)}
    _, months, rosters = source.panel.monthly_paths.frozen_rosters(ROOT)
    schedules, _ = source.schedules_from_calendar(months)
    pilot = set(schedules[PILOT])
    days = boundaries | pilot
    if (len(boundaries), len(pilot), len(days)) != (49, 23, 70):
        raise ValueError('Иной календарь S01')
    groups = source.groups_for_signals(ROOT, months, rosters)
    _, assignments, _ = source.dated_assignments(ROOT, rosters, schedules)
    routes = defaultdict(list)
    for (signal, day), issues in assignments.items():
        if day in days:
            for issue, (symbol, venue) in issues.items():
                routes[day, symbol].append((signal, issue, venue))

    started, carry, archive = archive_rows(raw_csv, days, routes)
    json_days = {date.fromisoformat(p.name[:10]).isoformat() for p in raw_json.glob('*.json')}
    if not json_days or not json_days <= days:
        raise ValueError('Даты контрольных JSON должны входить в календарь S01')
    receipts = {}
    for day in sorted(json_days):
        records, pages = read_pages(raw_json, day)
        if Counter(map(event_key, records)) != Counter(event_key(r) for _, r in started.get(day, ())):
            raise ValueError(f'JSON NYSE не совпал с полным CSV за {day}')
        receipts.update(pages)
    calendar = xcals.get_calendar('XNYS')
    by_date, linked = [], []
    reasons, exchanges = Counter(), Counter()
    for day in sorted(days):
        same_day = started.get(day, [])
        rows = {event_key(row): (line, row) for line, row in reversed(same_day + carry.get(day, []))}
        close = calendar.session_close(day).tz_convert('America/New_York').replace(tzinfo=None)
        daily_timing = Counter()
        starting_links = len(linked)
        ambiguous = 0
        for line, row in rows.values():
            venue, symbol = row['sourceExchange'], row['symbol']
            is_carry = row['formatedHaltDate'] < day
            if not is_carry:
                exchanges[venue] += 1
                reasons[row['reason']] += 1
            candidates = [(signal, issue) for signal, issue, listed in routes[day, symbol]
                          if listed is None or listed.casefold() == venue.casefold()]
            if not candidates:
                continue
            if len({issue for _, issue in candidates}) != 1:
                ambiguous += 1
                continue
            relation = timing(row, close)
            daily_timing[relation] += 1
            issue = candidates[0][1]
            signals = sorted({signal for signal, _ in candidates})
            linked.append({
                'session': day, 'security_id': issue, 'symbol': symbol, 'source_exchange': venue,
                'reason': row['reason'], 'halt_date': row['formatedHaltDate'], 'halt_et': row['formatedHaltTime'],
                'resumption_date': row['formatedResumptionDate'], 'resumption_et': row['formatedResumptionTime'],
                'scheduled_close_et': close.strftime('%H:%M:%S'), 'relation_to_scheduled_close': relation,
                'frozen_signals': ';'.join(signals),
                'pre_signal_matches': sum(issue in groups[signal]['pre_signal'] for signal in signals),
                'boundary': day in boundaries, 'october_pilot': day in pilot,
                'carried_from_prior_date': is_carry, 'source_csv_row': line,
            })
        by_date.append({
            'session': day, 'boundary': day in boundaries, 'october_pilot': day in pilot,
            'scheduled_close_et': close.strftime('%H:%M:%S'),
            'archive_rows_started_today': len(same_day),
            'unique_archive_rows_started_today': len({event_key(r) for _, r in same_day}),
            'matched_notices': len(linked) - starting_links, 'ambiguous_symbol_notices': ambiguous,
            'matched_spans_scheduled_close': daily_timing['spans_scheduled_close'],
            'matched_after_scheduled_close': daily_timing['after_scheduled_close'],
            'matched_resumption_not_published': daily_timing['resumption_not_published'],
            'matched_inconsistent_resumption': daily_timing['inconsistent_resumption'],
        })

    def scope(key):
        dates = [r for r in by_date if r[key]]
        notices = [r for r in linked if r[key]]
        return {
            'dates': len(dates),
            'dates_with_new_archive_notices': sum(r['unique_archive_rows_started_today'] > 0 for r in dates),
            'raw_rows_started_on_dates': sum(r['archive_rows_started_today'] for r in dates),
            'unique_rows_started_on_dates': sum(r['unique_archive_rows_started_today'] for r in dates),
            'dates_with_roster_matches': sum(r['matched_notices'] > 0 for r in dates),
            'roster_matches': len(notices), 'pre_signal_matches': sum(r['pre_signal_matches'] > 0 for r in notices),
            'carried_from_prior_date': sum(r['carried_from_prior_date'] for r in notices),
            'matched_timing': dict(sorted(Counter(r['relation_to_scheduled_close'] for r in notices).items())),
        }

    strict = HERE.parent / 'm06_reserved_release_review/by_month.csv'
    result = {
        'frozen_boundary_sha256': sha256(BOUNDARIES.read_bytes()).hexdigest(),
        'strict_reference_sha256': sha256(strict.read_bytes()).hexdigest(),
        'total_distinct_dates': len(days), 'archive': archive,
        'live_json_control': {'dates': len(json_days), 'matching_rows': sum(r['rows'] for r in receipts.values()),
                              'receipts': receipts},
        'archive_reasons': dict(sorted(reasons.items())), 'archive_exchanges': dict(sorted(exchanges.items())),
        'boundaries': scope('boundary'), 'october_pilot': scope('october_pilot'),
    }
    linked.sort(key=lambda r: (r['session'], r['halt_date'], r['halt_et'], r['symbol'], r['source_csv_row']))
    return {'evidence.json': json.dumps(result, indent=2) + '\n',
            'by_date.csv': csv_text(by_date), 'roster_notices.csv': csv_text(linked)}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--raw-csv', required=True, type=Path)
    parser.add_argument('--raw-json', required=True, type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--check', action='store_true')
    args = parser.parse_args()
    for name, content in audit(args.raw_csv, args.raw_json).items():
        output = HERE / name
        if args.check:
            if output.read_text() != content:
                raise SystemExit(f'Не совпал повтор для {name}')
        else:
            output.write_text(content)


if __name__ == '__main__':
    main()
