"""Check the public Nasdaq ITCH filename for each frozen monthly boundary."""

from argparse import ArgumentParser
import csv
from datetime import date
from pathlib import Path
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener


HERE = Path(__file__).resolve().parent
CALENDAR = HERE.parent / 's01_nyse_auction_charts/by_boundary.csv'
HOST = 'https://emi.nasdaq.com/ITCH/Nasdaq%20ITCH/'
CONTROL = '2025-12-09'
FIELDS = ('session', 'purpose', 'url', 'status', 'content_length')


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


HEAD = build_opener(NoRedirect())


def planned():
    with CALENDAR.open(newline='') as source:
        boundaries = [row['session'] for row in csv.DictReader(source) if row['probe'] != 'positive_recent_control']
    if len(boundaries) != 49 or len(set(boundaries)) != 49 or max(boundaries) != '2026-02-02':
        raise ValueError('Изменился календарь S01')
    for day in (CONTROL, *sorted(boundaries)):
        day_code = date.fromisoformat(day).strftime('%m%d%y')
        purpose = 'positive_control' if day == CONTROL else 's01_boundary'
        yield {'session': day, 'purpose': purpose, 'url': f'{HOST}S{day_code}-v50.txt.gz'}


def request_head(url):
    request = Request(url, method='HEAD', headers={'User-Agent': 'VKR Portfolio Research archive validation'})
    try:
        with HEAD.open(request, timeout=12) as response:
            return str(response.status), response.headers.get('Content-Length', '')
    except HTTPError as error:
        error.close()
        return str(error.code), ''
    except (TimeoutError, URLError):
        return 'transport_error', ''


def collect(output):
    with output.open('x', newline='') as file:
        writer = csv.DictWriter(file, fieldnames=FIELDS, lineterminator='\n')
        writer.writeheader()
        for i, row in enumerate(planned()):
            if i:
                sleep(1)
            status, size = request_head(row['url'])
            writer.writerow({**row, 'status': status, 'content_length': size})
            file.flush()


def check(snapshot):
    with snapshot.open(newline='') as file:
        rows = list(csv.DictReader(file))
    assert len(rows) == 50
    for persisted, expected in zip(rows, planned(), strict=True):
        assert all(persisted[key] == value for key, value in expected.items()), persisted
    control, *boundaries = rows
    assert (control['status'], control['content_length']) == ('200', '7929915419')
    assert all(row['status'] == '404' and not row['content_length'] for row in boundaries)


def main():
    options = ArgumentParser(description=__doc__)
    options.add_argument('--fetch-to', type=Path)
    args = options.parse_args()
    if args.fetch_to:
        collect(args.fetch_to)
    else:
        check(HERE / 'checks.csv')
        print('49 boundary URLs returned 404; positive control returned 200')


if __name__ == '__main__':
    main()
