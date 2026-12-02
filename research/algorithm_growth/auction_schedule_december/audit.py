"""Сверить опубликованные итоги на декабрьской дате протокола М05."""

from argparse import ArgumentParser
import csv
from datetime import datetime
from email.utils import parsedate_to_datetime
from io import StringIO
import json
from pathlib import Path

from research.algorithm_growth.auction_schedule_evidence import audit as previous


HERE = Path(__file__).resolve().parent
DAY = '2026-12-01'
SIGNAL = '2026-11-30'
CROSS = 'CrossStats20261201.txt'
CTA = 'CTA.Summary.EODSUM.20261201.csv'


def audit(raw):
    manifest = json.loads((HERE / 'sources.json').read_bytes())
    old_sources = json.loads((previous.HERE / 'sources.json').read_bytes())
    old_result = previous.HERE / 'result.json'
    previous.verify_file(old_result, manifest['previous_result'])
    for key in (previous.PROTOCOL, previous.PLAN):
        previous.verify_file(raw / key, old_sources['files'][key])
    holdout = json.loads((raw / previous.PROTOCOL).read_bytes())
    cohort = json.loads((raw / previous.PLAN).read_bytes())
    past = json.loads(old_result.read_bytes())
    scheduled = [day for day in holdout['scheduled_exec'] if day <= DAY]
    if (len(cohort), len(set(cohort.values())), len(scheduled), scheduled[-1], holdout['terminal'],
            holdout['target_ceiling_percent']) != (447, 447, 12, DAY, '2027-01-04', 20):
        raise ValueError('Изменились состав или декабрьская дата протокола')
    if [row['session'] for row in past['nasdaq_source_totals'] if row['session'] <= scheduled[-2]] != scheduled[:-1]:
        raise ValueError('Предыдущие сведения Nasdaq не покрывают ранние даты протокола')

    report = manifest['crossstats']
    server = parsedate_to_datetime(report['response_date'])
    published = parsedate_to_datetime(report['last_modified'])
    cta = manifest['files'][CTA]
    if (report['file'], report['date'], report['url'], report['http']) != (
            CROSS, DAY, 'https://www.nasdaqtrader.com/files/crosses/' + CROSS, 200):
        raise ValueError('Изменилась квитанция Nasdaq')
    if (not DAY <= published.date().isoformat() <= server.date().isoformat() or server.date().isoformat() <= DAY
            or cta['url'] != 'https://ftp.nyse.com/cts_summary_files/' + CTA
            or cta['http_status'] != 200 or datetime.fromisoformat(cta['archived_at_utc']).date().isoformat() <= DAY):
        raise ValueError('Изменились даты и источник ответов Nasdaq и CTA')
    cross, totals = previous.reports_from_raw(raw, [report])
    nasdaq_cohort, = previous.nasdaq_coverage({DAY: (SIGNAL, cohort)}, [DAY], cross)
    market, rows, _ = previous.observations(raw, manifest, DAY, cohort, cross[DAY], holdout, SIGNAL)
    if market['nasdaq_positive'] != nasdaq_cohort['ticker_positive']:
        raise ValueError('Различается число положительных строк CrossStats')
    if market['nyse_price_equals_cta'] + market['nyse_price_differs_from_cta'] != market['nyse_access'].get('positive', 0):
        raise ValueError('Пропущено сравнение цены из графика NYSE')
    return {'as_of_session': DAY, 'annual_window_terminal': holdout['terminal'],
            'locked_ceiling_pct': holdout['target_ceiling_percent'], 'scheduled_sessions_with_nasdaq_reports': len(scheduled),
            'scheduled_sessions_in_protocol': len(holdout['scheduled_exec']), 'nyse_and_cta': market,
            'nasdaq_source_totals': totals[0], 'nasdaq_cohort': nasdaq_cohort,
            'new_actual_order_outcomes': 0, 'annual_risk_evaluated': False}, rows


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--raw', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result, rows = audit(args.raw)
    table = StringIO(newline='')
    writer = csv.DictWriter(table, fieldnames=list(rows[0]), lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    files = {'result.json': json.dumps(result, indent=2, ensure_ascii=False) + '\n', 'by_issue.csv': table.getvalue()}
    for name, value in files.items():
        path = HERE / name
        data = value.encode()
        if args.check:
            if path.read_bytes() != data:
                raise ValueError(f'Отличается расчет {name}')
        else:
            path.write_bytes(data)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
