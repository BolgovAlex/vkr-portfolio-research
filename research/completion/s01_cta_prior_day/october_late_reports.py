"""Проверка отчетов CTA со второго по пятый следующий торговый день."""

from argparse import ArgumentParser
import json
from pathlib import Path

import exchange_calendars as xcals

from research.completion.s01_cta_prior_day.audit import audit


HERE = Path(__file__).resolve().parent
BOUNDARIES = ('2023-10-02', '2023-11-01')


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--raw', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    calendar = xcals.get_calendar('XNYS')
    boundary_reports = [(day, calendar.session_offset(day, lag).date().isoformat())
                        for day in BOUNDARIES for lag in range(2, 6)]
    receipts, details, totals = audit(args.raw, boundary_reports)
    payload = json.dumps({'totals': totals, 'reports': receipts, 'matches_csv': details},
                         indent=2, ensure_ascii=False) + '\n'
    if args.check:
        assert (HERE / 'october_late_reports.json').read_text() == payload
    print(payload, end='')


if __name__ == '__main__':
    main()
