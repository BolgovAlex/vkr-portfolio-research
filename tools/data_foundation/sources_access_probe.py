"""Check public U.S. market data access without accounts or API keys."""

from concurrent.futures import ThreadPoolExecutor
import csv
from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
import zlib
import zipfile


ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'research/data_foundation/sources'
NASDAQ_INDEX = 'https://emi.nasdaq.com/ITCH/Nasdaq%20ITCH/'
NASDAQ_FILE = '12302019.NASDAQ_ITCH50.gz'
NAS_PREFIX_BYTES = 2 * 1024 * 1024
CONTROL_SYMBOLS = {'AAPL', 'FDX', 'TMO', 'UNH'}
CBOE_SAMPLE = 'https://datashop.cboe.com/download/sample/211'
CHECKS = {
    'alpaca_20201201_sip': 'https://data.alpaca.markets/v2/stocks/trades?symbols=FDX&feed=sip&start=2020-12-01T14%3A30%3A00Z&end=2020-12-01T14%3A31%3A00Z&limit=1',
    'massive_20201201_raw_aapl': 'https://api.massive.com/v2/aggs/ticker/AAPL/range/1/day/2020-12-01/2020-12-01?adjusted=false',
    'iex_hist_download_page': 'https://iextrading.com/trading/market-data/index.html',
    'iex_hist_download_index': 'https://iextrading.com/api/1.0/hist',
    'nyse_daily_taq_examples_index': 'https://ftp.nyse.com/Historical%20Data%20Samples/DAILY%20TAQ/',
    'nyse_taq_trial_terms': 'https://www.nyse.com/publicdocs/nyse/data/NYSE_PDP_Complimentary_Historical_TAQ.pdf',
    'cta_symbol_archive_index': 'https://ftp.nyse.com/cta_symbol_files/',
    'sec_delisting_instructions': 'https://www.sec.gov/rules-regulations/exchange-delistings',
    'sec_cce_2010_merger_and_suspension': 'https://www.sec.gov/Archives/edgar/data/804055/000119312510258941/dsc13e3a.htm',
    'quantconnect_algoseek_cloud_and_download': 'https://www.quantconnect.com/data/algoseek-us-equities',
    'nasdaq_itch_examples_index': NASDAQ_INDEX,
    'nasdaq_actual_20191230_partial_itch': NASDAQ_INDEX + NASDAQ_FILE,
    'nasdaq_20191230_publisher_md5': NASDAQ_INDEX + NASDAQ_FILE + '.md5sum',
}


def request(url, limit):
    headers = {'User-Agent': 'Independent academic data source audit', 'Range': f'bytes=0-{limit - 1}'}
    try:
        request = Request(url, headers=headers)
        try:
            response = urlopen(request, timeout=22)
        except HTTPError as error:
            response = error
        with response:
            body = response.read(limit)
            return body, {'url': url, 'response_url': response.url, 'status': response.status,
                          'received_bytes': len(body), 'sha256': hashlib.sha256(body).hexdigest(),
                          'content_range': response.headers.get('Content-Range'),
                          'content_length': response.headers.get('Content-Length'),
                          'last_modified': response.headers.get('Last-Modified'),
                          'etag': response.headers.get('ETag')}
    except (URLError, IOError) as error:
        return b'', {'url': url, 'error': str(error)}


def decoded_itch(body):
    records = zlib.decompressobj(wbits=31).decompress(body)
    messages = {}
    selected = []
    offset = 0
    first_ns = None
    while offset + 2 <= len(records):
        length = int.from_bytes(records[offset:offset + 2], 'big')
        if length < 11:
            raise ValueError(f'Invalid ITCH length {length} at {offset}')
        end = offset + 2 + length
        if end > len(records):
            break
        message = records[offset + 2:end]
        kind = chr(message[0])
        timestamp_ns = int.from_bytes(message[5:11], 'big')
        if first_ns is None:
            first_ns = timestamp_ns
        messages[kind] = messages.get(kind, 0) + 1
        if kind in ('R', 'H'):
            symbol = message[11:19].decode('ascii').strip()
            if symbol in CONTROL_SYMBOLS:
                selected.append({'kind': kind, 'symbol': symbol, 'locate': int.from_bytes(message[1:3], 'big'),
                                 'timestamp_ns': timestamp_ns, 'market_category_or_trading_state': chr(message[19]),
                                 'source_bytes_hex': message.hex(), 'offset_uncompressed': offset + 2})
        offset = end
    assert messages.get('S') and messages.get('R')
    return {'decompressed_bytes': len(records), 'complete_messages': sum(messages.values()),
            'message_counts': messages, 'first_timestamp_ns': first_ns, 'last_timestamp_ns': timestamp_ns,
            'selected_directory_and_trading_status': selected}


def cboe_sample():
    response = subprocess.run(['curl.exe', '--fail', '--silent', '--show-error', '--location',
                               '--max-time', '30', '--max-filesize', '65536', CBOE_SAMPLE],
                              capture_output=True, check=False)
    if response.returncode:
        return {'url': CBOE_SAMPLE, 'error': response.stderr.decode(errors='replace').strip()}
    body = response.stdout
    assert len(body) <= 65536
    summaries = {}
    with zipfile.ZipFile(io.BytesIO(body)) as archive:
        for filename in archive.namelist():
            rows = list(csv.DictReader(io.StringIO(archive.read(filename).decode('ascii'))))
            dates = {datetime.strptime(row['quote_datetime'], '%m/%d/%Y %H:%M').date()
                     if 'quote_datetime' in row else datetime.fromisoformat(row['quote_date']).date() for row in rows}
            assert dates and max(dates) <= datetime(2021, 12, 31).date()
            summaries[filename] = {'rows': len(rows), 'dates': sorted(map(str, dates)),
                                   'symbols': sorted({row['underlying_symbol'] for row in rows}),
                                   'primary_close_trade_condition_63': [row for row in rows
                                       if row.get('open_or_close') == 'C' and row.get('primary_exchange_ind') == 'Y'
                                       and row.get('trade_condition_id') == '63']}
    (OUT / 'cboe_equity_eod_sample.zip').write_bytes(body)
    return {'url': CBOE_SAMPLE, 'status': 'downloaded', 'received_bytes': len(body),
            'sha256': hashlib.sha256(body).hexdigest(), 'files': summaries}


def main():
    def check(item):
        label, url = item
        limit = NAS_PREFIX_BYTES if label == 'nasdaq_actual_20191230_partial_itch' else 262144
        body, receipt = request(url, limit)
        if label.endswith('index') and receipt.get('status') in (200, 206):
            linked = re.findall(rb'href=[\"\']([^\"\']+)[\"\']', body)
            sample_pattern = {
                'nasdaq_itch_examples_index': r'/(\d{8}\.NASDAQ_ITCH50\.gz|S\d{6}-v50\.txt\.gz)$',
                'nyse_daily_taq_examples_index': r'/(EQY_US_[A-Z_]+_20\d{6}\.gz)$',
                'cta_symbol_archive_index': r'/(CTA\.Symbol\.File\.20\d{6}\.csv)$',
            }
            if label in sample_pattern:
                matches = [name for path in linked for name in re.findall(sample_pattern[label], path.decode())]
                receipt['published_files_count'] = len(matches)
                receipt['published_files_examples'] = matches[:12]
        if label == 'nasdaq_actual_20191230_partial_itch' and receipt.get('status') in (200, 206):
            receipt['decoded'] = decoded_itch(body)
            (OUT / 'nasdaq_itch_20191230_first_2mib.gz.part').write_bytes(body)
        if label == 'nasdaq_20191230_publisher_md5' and receipt.get('status') in (200, 206):
            receipt['full_file_md5_information'] = body.decode('ascii').strip()
        if receipt.get('status', 0) >= 400:
            receipt['response_excerpt'] = body[:500].decode('utf-8', errors='replace').strip()
        if label == 'iex_hist_download_page':
            receipt['mentions_direct_download_unavailable'] = b'not currently available for direct download' in body
        if label == 'sec_cce_2010_merger_and_suspension':
            receipt['mentions_suspension_before_open'] = bool(re.search(
                b'suspended shares of CCE common stock from trading before the opening', body
            ))
        return label, receipt

    with ThreadPoolExecutor(max_workers=5) as pool:
        receipts = dict(pool.map(check, CHECKS.items()))
    receipts['cboe_equity_eod_sample'] = cboe_sample()
    result = {'checked_at_utc': datetime.now(timezone.utc).isoformat(), 'last_research_data_date': '2021-12-31',
              'authenticated_requests': False, 'code_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
              'checks': receipts}
    (OUT / 'market_access_probe.json').write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    for label, receipt in receipts.items():
        print(label, receipt.get('status', receipt.get('error')), receipt.get('received_bytes'))


if __name__ == '__main__':
    main()
