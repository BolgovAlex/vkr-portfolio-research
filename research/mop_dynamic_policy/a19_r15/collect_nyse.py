"""Проверить открытый NYSE Charts для 11 строк с наблюдаемым листингом N."""

import csv
import importlib.util
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlencode

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('a19_source_collect', HERE / 'collect_sources.py')
collect = importlib.util.module_from_spec(spec)
spec.loader.exec_module(collect)


def main():
    target = collect.PRIVATE / 'source_checks/nyse_2019_receipts.json'
    if target.exists():
        raise FileExistsError('снимок уже получен, повтор запроса не запускается')
    with (HERE / 'lag_2019.csv').open(encoding='utf-8', newline='') as stream:
        rows = [r for r in csv.DictReader(stream) if r['reported_listing_market'] == 'N']
    requests = []
    for r in rows:
        day, ticker = r['lag'], r['earlier_symbol']
        date = day[5:7] + '-' + day[8:10] + '-' + day[:4]
        name = 'nyse_' + day.replace('-', '') + '_' + ticker + '.json'
        url = 'https://www.nyse.com/api/auction-charts?' + urlencode({
            'symbol': ticker, 'tradeDate': date, 'auctionType': 'closing'})
        requests.append((name, url))
    if len(requests) != 11 or len(set(requests)) != 11:
        raise ValueError('изменился список строк с наблюдаемым N')
    with ThreadPoolExecutor(max_workers=4) as pool:
        records = list(pool.map(collect.fetch, requests))
    target.write_text(json.dumps(records, ensure_ascii=False, indent=2) + '\n')
    for r in records:
        print(r['name'], r.get('status', r.get('error')), r.get('sha256', ''))


if __name__ == '__main__':
    main()
