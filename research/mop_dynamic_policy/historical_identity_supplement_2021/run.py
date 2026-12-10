"""Add same-date N-PORT identifiers to the published historical-identity audit."""

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
import csv
from datetime import date
import hashlib
import json
from pathlib import Path
from urllib.request import Request, urlopen
from xml.etree import ElementTree

from lxml import html

from tools.stage_close.s03 import file_info, load_json


HERE = Path(__file__).resolve().parent
RANKS = HERE.parent / 'transfer_ranks_2021/result.json'
FILINGS = HERE / 'filings.csv'
USER_AGENT = 'VKR research academic analysis info@openai.com'
FIRST_SIGNAL = date(2020, 12, 31)


def sec_urls(row):
    folder = f"https://www.sec.gov/Archives/edgar/data/{row['cik']}/{row['accession'].replace('-', '')}"
    return f'{folder}/primary_doc.xml', f"{folder}/{row['accession']}-index.htm"


def get_public_document(url):
    with urlopen(Request(url, headers={'User-Agent': USER_AGENT}), timeout=15) as response:
        return response.read()


def verify_primary(row):
    content_url, index_url = sec_urls(row)
    payload = get_public_document(content_url)
    if hashlib.sha256(payload).hexdigest() != row['sha256']:
        raise ValueError(f"Исходная квитанция XML изменилась: {row['accession']}")
    xml = ElementTree.fromstring(payload)
    report_date = xml.findtext('.//{*}repPdDate')
    matched = [item for item in xml.findall('.//{*}invstOrSec')
               if item.findtext('./{*}cusip') == row['cusip'] and item.findtext('./{*}assetCat') == 'EC'
               and any(ticker.get('value') == row['symbol'] for ticker in item.findall('./{*}identifiers/{*}ticker'))]
    page = html.fromstring(get_public_document(index_url))
    dates = {}
    for field in ('Filing Date', 'Period of Report'):
        values = page.xpath(f"//div[@class='infoHead' and normalize-space()='{field}']/following-sibling::div[1]")
        if len(values) != 1:
            raise ValueError(f"Не найдена дата {field} в {row['accession']}")
        dates[field] = values[0].text_content().strip()
    if (len(matched) != 1 or report_date != row['report_date'] or dates['Period of Report'] != report_date
            or dates['Filing Date'] != row['filing_date']):
        raise ValueError(f"Реквизиты первичного документа расходятся: {row['accession']}")


def read_filings():
    with FILINGS.open(encoding='utf-8', newline='') as stream:
        rows = list(csv.DictReader(stream))
    for row in rows:
        report, filing = (date.fromisoformat(row[name]) for name in ('report_date', 'filing_date'))
        if not report <= filing < FIRST_SIGNAL:
            raise ValueError(f"Нарушена хронология {row['accession']}")
    return rows


def calculate(rows):
    ranks = load_json(RANKS)
    old = ranks['historical_identity']
    by_boundary = {(item['session'], item['ticker'], item['requested_id']): item for item in old['exception_keys']}
    by_report = {(row['report_date'], row['symbol'], f"CUSIP.{row['cusip']}"): row for row in rows}
    if len(by_report) != len(rows) or len(by_boundary) != len(old['exception_keys']):
        raise ValueError('Повтор идентификатора дополнения или исходного справочника')
    changes, per_signal = Counter(), {}
    seen = Counter()
    totals = Counter()
    for signal, support in ranks['signals'].items():
        counts = Counter()
        for _, previous, following in support['complete_intervals']:
            missing_before, missing_after = [], []
            for day in (previous, following):
                for ticker, issue in zip(support['tickers'], support['ids'], strict=True):
                    gap = by_boundary.get((day, ticker, issue))
                    status = gap['status'] if gap is not None else 'exact'
                    seen[status] += 1
                    if gap is None:
                        continue
                    missing_before.append(gap)
                    report = gap['s02_signal_date'], ticker, issue
                    if status == 'ticker_missing' and report in by_report:
                        changes[report] += 1
                    else:
                        missing_after.append(gap)
            counts['complete_intervals'] += 1
            counts['identity_full_before'] += int(not missing_before)
            counts['identity_full_after'] += int(not missing_after)
        per_signal[signal] = dict(counts)
        totals.update(counts)
    if seen != Counter(old['totals']) or set(changes) != set(by_report):
        raise ValueError('Проверка границ не совпала с зафиксированными исключениями')
    improved = sum(changes.values())
    return {
        'inputs': [file_info(path) for path in (RANKS, FILINGS, HERE / 'PROTOCOL.md', Path(__file__))],
        'before': old['totals'],
        'after': old['totals'] | {
            'exact': old['totals']['exact'] + improved,
            'ticker_missing': old['totals']['ticker_missing'] - improved,
        },
        'intervals': dict(totals), 'by_signal': per_signal,
        'supported_boundaries': [
            {**row, 'source_urls': sec_urls(row),
             'repeat_checks_closed': changes[row['report_date'], row['symbol'], f"CUSIP.{row['cusip']}"]}
            for row in rows
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--verify-edgar', action='store_true')
    args = parser.parse_args()
    rows = read_filings()
    if args.verify_edgar:
        with ThreadPoolExecutor(max_workers=3) as pool:
            list(pool.map(verify_primary, rows))
    content = json.dumps(calculate(rows), ensure_ascii=False, indent=2) + '\n'
    if not args.check:
        print(content, end='')
    elif content != (HERE / 'result.json').read_text(encoding='utf-8'):
        parser.exit(1, 'Сверка идентичности не совпала с квитанцией\n')
    else:
        print('Датированная сверка идентичности совпала')


if __name__ == '__main__':
    main()
