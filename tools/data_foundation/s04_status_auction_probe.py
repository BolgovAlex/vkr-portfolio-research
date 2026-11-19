"""Check public auction charts and an exceptional Tape C publication."""

import json
import tempfile
from datetime import date
from pathlib import Path
from urllib.parse import urlencode

from tools.data_foundation.s04_status_coverage import OUT, fetch, inputs


def tape_c_exception(cache, sessions):
    import xlrd

    day = date(2012, 4, 5)
    url = 'https://www.nasdaqtrader.com/content/newsalerts/2012/uva/uva2012-1.xls'
    raw, receipt = fetch(cache, 'utp_exception_20120405', url, offline=False)
    assert receipt['http_status'] == 200 and day not in sessions
    workbook = xlrd.open_workbook(file_contents=raw)
    counts, sample = {}, {}
    for sheet in workbook.sheets():
        fields = sheet.row_values(1)
        assert fields[8] == 'Issue Symbol' and fields[11] == 'Consolidated Closing Price'
        rows = [sheet.row_values(i) for i in range(2, sheet.nrows)]
        assert all(row[:2] == ['A', 'Z'] and
                   xlrd.xldate_as_datetime(row[6], workbook.datemode).date() == day for row in rows)
        counts[sheet.name] = len(rows)
        for row in rows:
            if row[8] in {'AAPL', 'MSFT'}:
                sample[row[8]] = dict(zip(fields[8:17], row[8:17]))
    detail = {'receipt': receipt, 'session': str(day), 'is_s04_execution_session': False,
              'rows_by_sheet': counts, 'total_rows': sum(counts.values()), 'selection': sample}
    (OUT / 'utp_exception_probe.json').write_text(json.dumps(detail, indent=2), encoding='utf-8')


def main():
    cache = Path(tempfile.gettempdir()) / 'vkr-s04-status'
    cache.mkdir(parents=True, exist_ok=True)
    OUT.mkdir(parents=True, exist_ok=True)
    sessions = set(inputs()['day'])
    results = []
    for day in map(date.fromisoformat, ('2010-08-02', '2014-01-02', '2020-12-01', '2021-12-01')):
        assert day in sessions
        for auction_type in ('opening', 'closing'):
            query = {'symbol': 'IBM', 'tradeDate': day.strftime('%m-%d-%Y'), 'auctionType': auction_type}
            url = 'https://www.nyse.com/api/auction-charts?' + urlencode(query)
            raw, receipt = fetch(cache, f'nyse_auction_IBM_{day}_{auction_type}', url, offline=False)
            count = len(json.loads(raw)) if receipt['http_status'] == 200 else None
            results.append(receipt | {'session': str(day), 'response_rows': count})
    (OUT / 'nyse_auction_probe.json').write_text(json.dumps(results, indent=2), encoding='utf-8')
    tape_c_exception(cache, sessions)


if __name__ == '__main__':
    main()
