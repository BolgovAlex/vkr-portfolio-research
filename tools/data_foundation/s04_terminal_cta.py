"""Extract exchange daily summaries for selected 2019-2021 terminal events."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
from datetime import date
from tools.data_foundation.sources_cta_summary import OUT, ROOT, audit_day


OUTPUT = ROOT / 'research/stages/s04/close_acceptance/terminal'
TARGETS = {
    '2019-07-08': {'RHT'},
    '2019-07-09': {'RHT'},
    '2019-12-31': {'CHD'},
    '2021-01-06': {'TIF'},
    '2021-01-07': {'TIF'},
    '2021-05-13': {'TDY'},
    '2021-05-14': {'TDY'},
    '2021-05-28': {'TDY'},
}


def run(offline):
    snapshots = OUTPUT / 'cta'
    snapshots.mkdir(parents=True, exist_ok=True)
    with (OUT / 'cta_index_development.csv').open(newline='', encoding='utf-8') as source:
        index = {row['session']: (row['published_filename'], int(row['file_size_bytes']))
                 for row in csv.DictReader(source)}

    def fetch(item):
        session, symbols = item
        result = audit_day(date.fromisoformat(session), symbols, *index[session], snapshots, offline)
        receipt, observations = result
        return [dict(session=session, source_url=receipt['url'], **row) for row in observations]

    with ThreadPoolExecutor(max_workers=3) as pool:
        rows = [row for result in pool.map(fetch, TARGETS.items()) for row in result]
    with (OUTPUT / 'cta_prices.csv').open('w', newline='', encoding='utf-8') as target:
        writer = csv.DictWriter(target, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return rows


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--offline', action='store_true')
    args = parser.parse_args()
    for row in run(args.offline):
        print(row['session'], row['source_symbol'], row['cta_consolidated_close_usd'])
