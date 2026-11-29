"""Поиск закрывающих сообщений в открытых журналах CTA за следующий день."""

from argparse import ArgumentParser
from collections import Counter
import csv
from datetime import date, datetime
import gzip
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path

import exchange_calendars as xcals

from research.completion.s01_48_source_admission import audit as source
from research.completion.s01_monthly_paths.audit import csv_text


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
URL = 'https://ftp.nyse.com/cts_summary_files/'
MARKERS = {'6', 'M', '9'}
TRADE_FIELDS = (('priorDay/Time', 'saleCondition'), ('origPriorDay', 'origSaleCondition'))
MESSAGE_TYPES = {'PriorDayTrade', 'PriorDayTradeCorr', 'PriorDayTradeCancel'}
DETAIL_FIELDS = ('boundary', 'report', 'message_type', 'participant', 'ticker', 'sequence',
                 'message_time', 'matched_conditions', 'trade_date_and_time', 'original_trade_date_and_time',
                 'trade_price', 'trade_volume', 'original_trade_price', 'original_trade_volume')


def report_dates():
    _, months, _ = source.panel.monthly_paths.frozen_rosters(ROOT)
    intervals, _ = source.schedules_from_calendar(months)
    edges = sorted({day for sessions in intervals.values() for day in (sessions[0], sessions[-1])})
    market = xcals.get_calendar('XNYS')
    return {day: market.next_session(day).date().isoformat() for day in edges}


def read_raw(raw, report):
    name = f"CTA.Summary.PRIORDAY.{report.replace('-', '')}.csv"
    contents = gzip.decompress((raw / f'{name}.gz').read_bytes())
    banner, header, *body, footer = contents.decode('ascii').splitlines()
    words = banner.split()
    assert datetime.strptime(' '.join((words[1], words[2], words[5])), '%b %d %Y').date().isoformat() == report
    lines = csv.DictReader([header, *body])
    rows = list(lines)
    assert footer == f'total {len(rows)}' and len(rows) == len(body), report
    assert MESSAGE_TYPES >= {row['Msg Cat/Type'] for row in rows}, report
    return name, contents, rows


def audit(raw, boundary_reports=None):
    if boundary_reports is None:
        boundary_reports = report_dates().items()
    receipts, found = [], []
    day_summary = Counter()
    for boundary, report in boundary_reports:
        name, contents, rows = read_raw(raw, report)
        stamp = date.fromisoformat(boundary).strftime('%m/%d/%Y')
        counts = Counter()
        for row in rows:
            conditions = [row.get(field) or '' for time, field in TRADE_FIELDS
                          if (row.get(time) or '').lstrip('_ ').split(' ', 1)[0] == stamp]
            if not conditions:
                continue
            counts['boundary'] += 1
            flags = set(''.join(conditions)) & MARKERS
            counts.update(flags)
            if flags:
                found.append({
                    'boundary': boundary, 'report': report, 'message_type': row['Msg Cat/Type'],
                    'participant': row['ParticipandID'], 'ticker': row['Symbol'], 'sequence': row['SeqNum'],
                    'message_time': row['TransTime'], 'matched_conditions': '|'.join(sorted(flags)),
                    'trade_date_and_time': row['priorDay/Time'], 'original_trade_date_and_time': row['origPriorDay'],
                    'trade_price': row['tradePrice'], 'trade_volume': row['tradeVolume'],
                    'original_trade_price': row['origTradePrice'], 'original_trade_volume': row['origTradeVolume'],
                })
        day_summary.update(counts)
        receipts.append({
            'boundary': boundary, 'report': report, 'source_url': URL + name,
            'bytes_uncompressed': len(contents), 'sha256_uncompressed': sha256(contents).hexdigest(),
            'report_rows': len(rows), 'rows_referencing_boundary': counts['boundary'],
            'condition_6_rows': counts['6'], 'condition_M_rows': counts['M'], 'condition_9_rows': counts['9'],
        })
    details = StringIO()
    writer = csv.DictWriter(details, fieldnames=DETAIL_FIELDS, lineterminator='\n')
    writer.writeheader()
    writer.writerows(found)
    summary = {
        'source': 'CTA CTS PRIORDAY',
        'boundary_reports': len(receipts), 'raw_rows': sum(r['report_rows'] for r in receipts),
        'rows_referencing_boundary': day_summary['boundary'], 'matched_rows_any_condition': len(found),
        'condition_6_rows': day_summary['6'], 'condition_M_rows': day_summary['M'],
        'condition_9_rows': day_summary['9'], 'portfolio_or_forecast_outcomes_read': False,
    }
    return receipts, details.getvalue(), summary


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--raw', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    reports, details, summary = audit(args.raw)
    outputs = {
        'by_report.csv': csv_text(reports),
        'matched_rows.csv': details,
        'evidence.json': json.dumps(summary, ensure_ascii=False, indent=2) + '\n',
    }
    for name, payload in outputs.items():
        path = HERE / name
        if args.check:
            if path.read_text() != payload:
                raise ValueError(f'Не воспроизведен файл {path}')
        else:
            path.write_text(payload)
    print(summary)


if __name__ == '__main__':
    main()
