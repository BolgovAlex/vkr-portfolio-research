"""Сохранить найденный архив инструкции Nasdaq о T+1."""

import importlib.util
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('a19_source_collect', HERE / 'collect_sources.py')
collect = importlib.util.module_from_spec(spec)
spec.loader.exec_module(collect)
URLS = {
    'tplus1_cdx_2013.json': 'https://web.archive.org/cdx/search/cdx?url=nasdaqtrader.com%2Fcontent%2FProductsServices%2FTrading%2FCrosses%2Ffact_sheet.pdf&output=json&filter=statuscode%3A200&fl=timestamp%2Coriginal%2Cstatuscode%2Cdigest%2Cmimetype%2Clength&filter=timestamp%3A2013.*&collapse=digest',
    'tplus1_wayback_2013.pdf': 'https://web.archive.org/web/20130117153857id_/http://nasdaqtrader.com/content/ProductsServices/Trading/Crosses/fact_sheet.pdf',
}


def main():
    target = collect.PRIVATE / 'source_checks/tplus1_receipts.json'
    if target.exists():
        raise FileExistsError('снимок уже получен, повтор запроса не запускается')
    with ThreadPoolExecutor(max_workers=2) as pool:
        records = list(pool.map(collect.fetch, URLS.items()))
    target.write_text(json.dumps(records, ensure_ascii=False, indent=2) + '\n')
    for r in records:
        print(r['name'], r.get('status', r.get('error')), r.get('sha256', ''))


if __name__ == '__main__':
    main()
