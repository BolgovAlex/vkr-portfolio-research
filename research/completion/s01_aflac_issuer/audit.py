"""Verify Aflac dividend amounts and issuer dates against the frozen S01 evidence."""

from argparse import ArgumentParser
from collections import Counter
import csv
from datetime import datetime
from decimal import Decimal
import gzip
from hashlib import sha256
from html.parser import HTMLParser
from io import StringIO
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
COLUMNS = ('ex_date', 'record_date', 'scheduled_pay_date', 'usd_per_share', 'previous_terms_source')
HEADINGS = ('Ex-Dividend Date', 'Record Date', 'Payable Date', 'Amount Per Share')


class IssuerHistory(HTMLParser):
    def __init__(self):
        super().__init__()
        self.records = []
        self.row = {}
        self.heading = None

    def handle_starttag(self, tag, attrs):
        if tag == 'tr':
            self.row = {}
        if tag == 'td':
            self.heading = dict(attrs).get('data-heading')

    def handle_data(self, data):
        if self.heading in HEADINGS:
            self.row[self.heading] = self.row.get(self.heading, '') + data

    def handle_endtag(self, tag):
        if tag == 'td':
            self.heading = None
        if tag == 'tr' and all(heading in self.row for heading in HEADINGS):
            ex_day, record, payment = (datetime.strptime(self.row[h].strip(), '%m/%d/%Y').date().isoformat()
                                       for h in HEADINGS[:3])
            amount = Decimal(self.row[HEADINGS[3]].strip().removeprefix('$'))
            self.records.append((ex_day, record, payment, amount))


def selected_input(path, issue, date_column, first_day, last_day):
    with gzip.open(path, 'rt') as stream:
        return [row for row in csv.DictReader(stream)
                if row['security_id'] == issue and first_day <= row[date_column] <= last_day]


def check_terms(terms, baseline, notices):
    by_date = {r['provider_ex_date']: r for r in baseline}
    if len(by_date) != len(baseline) or set(by_date) != {ex for ex, *_ in terms}:
        raise ValueError('Issuer dates and S01 amounts inventory differ')
    by_notice_date = Counter(notice['ex_session'] for notice in notices)
    if set(by_notice_date) != set(by_date) or any(
        notice['calendar_file_read'] != 'True' or notice['calendar_terms_state'] != 'not_listed'
        for notice in notices
    ):
        raise ValueError('Expected the S01 flags with a read but missing Nasdaq terms row')
    rows = []
    for ex_day, record, pay, amount in sorted(terms):
        row = by_date[ex_day]
        expected = (row['terms_source_ex_date'], row['record_date'], row['scheduled_pay_date'],
                    Decimal(row['source_amount_in_event_basis_usd']))
        if (ex_day, record, pay, amount) != expected or by_notice_date[ex_day] != int(row['observed_signal_rows']):
            raise ValueError(f'Cash terms conflict on {ex_day}')
        rows.append(dict(zip(COLUMNS, (ex_day, record, pay, str(amount), row['terms_source']))))
    return rows


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--raw', type=Path)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument('--check', action='store_true')
    modes.add_argument('--write', action='store_true')
    args = parser.parse_args()
    saved = HERE / 'issuer_terms.csv'
    config = json.loads((HERE / 'sources.json').read_text())
    first, last = config['first_ex_date'], config['last_ex_date']
    identity = config['security_id']
    if args.raw:
        raw = args.raw.read_bytes()
        if len(raw) != config['archive_html_bytes'] or sha256(raw).hexdigest() != config['archive_html_sha256']:
            raise ValueError('Unexpected Aflac HTML bytes')
        archive = IssuerHistory()
        archive.feed(raw.decode('utf-8'))
        terms = [record for record in archive.records if first <= record[0] <= last]
    else:
        if args.write:
            parser.error('--write requires --raw')
        with saved.open() as stream:
            terms = [(r['ex_date'], r['record_date'], r['scheduled_pay_date'], Decimal(r['usd_per_share']))
                     for r in csv.DictReader(stream)]
    if len({ex for ex, *_ in terms}) != len(terms):
        raise ValueError('Duplicate issuer date')
    baseline = selected_input(HERE.parent / 's01_dividend_basis/cash_terms.csv.gz', identity,
                              'provider_ex_date', first, last)
    notices = selected_input(HERE.parent / 's01_48_source_admission/dividend_events.csv.gz', identity,
                             'ex_session', first, last)
    rows = check_terms(terms, baseline, notices)
    changes = Counter(r['previous_terms_source'] for r in rows)
    if changes != {'issuer': 1, 'stockanalysis': 15}:
        raise ValueError('Unexpected scope of Aflac validation')
    out = StringIO()
    writer = csv.DictWriter(out, COLUMNS, lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    if args.check:
        if saved.read_text() != out.getvalue():
            raise SystemExit('Aflac extract changed')
    else:
        saved.write_text(out.getvalue())
    print('AFL: 16 issuer terms matched, 15 newly verified')


if __name__ == '__main__':
    main()
