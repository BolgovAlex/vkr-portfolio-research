"""Capture structured fields and content hashes from the two FDX source registers."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from hashlib import sha256
import json
import re
import subprocess

from bs4 import BeautifulSoup
import requests

from tools.stage_close.s04_causal.build import OUT


DIVIDENDS = 'https://investors.fedex.com/stock-information/dividends/default.aspx'
BVL_DATES = (
    '20201201', '20210305', '20210624', '20210625', '20210630', '20210701',
    '20210712', '20210730', '20210802', '20210831', '20210901', '20210902',
    '20210903', '20211001',
)


def datestr(day, pattern):
    return datetime.strptime(day, pattern).date().isoformat()


def retrieve(url):
    result = requests.get(url, timeout=25)
    result.raise_for_status()
    return result.content


def bulletin(day):
    url = f'https://documents.bvl.com.pe/pubdif/boldia/{day}.pdf'
    data = retrieve(url)
    assert data.startswith(b'%PDF')
    text = subprocess.run(['pdftotext', '-enc', 'UTF-8', '-layout', '-', '-'],
                          input=data, capture_output=True, check=True).stdout.decode('utf-8')
    rows = []
    for number, page in enumerate(text.split('\f'), start=1):
        for line in page.splitlines():
            quote = re.search(r'\bFDX\s+Acciones comunes.*?NYSE\s+(?:\.+\s+)?'
                              r'([\d.]+)\s+(\d\d/\d\d/\d{2,4})\s+'
                              r'([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)', line, re.I)
            if quote:
                previous_close, _, open_price, close, high, low = quote.groups()
                rows.append({'page': number, 'previous_close': previous_close, 'open': open_price,
                             'close': close, 'high': high, 'low': low})
    assert len(rows) == 1, (day, rows)
    return {'session': datestr(day, '%Y%m%d'), 'url': url, 'sha256': sha256(data).hexdigest(),
            'scope': 'Negociacion en bolsas extranjeras, fila FDX / NYSE', **rows[0]}


def dividend_table():
    data = retrieve(DIVIDENDS)
    events = []
    for row in BeautifulSoup(data, 'html.parser').select('tr'):
        fields = [cell.get_text(strip=True) for cell in row.select('td')]
        if len(fields) != 6 or fields[-1] != 'U.S. Currency':
            continue
        declaration, ex, record, payable, amount, _ = fields
        if '-' not in ex or not re.fullmatch(r'\d\d-\d\d-\d\d', ex):
            continue
        if not '2007-01-01' <= datestr(ex, '%m-%d-%y') <= '2021-12-31':
            continue
        events.append({
            'declared': datestr(declaration, '%m-%d-%y'), 'ex_date': datestr(ex, '%m-%d-%y'),
            'record': datestr(record, '%m-%d-%y'), 'payable': datestr(payable, '%m-%d-%y'),
            'usd_per_share': amount.lstrip('$'),
        })
    return {'url': DIVIDENDS, 'sha256': sha256(data).hexdigest(),
            'scope': 'Historical Dividends, US Dollar rows by ex-date 2007-2021',
            'events': sorted(events, key=lambda row: row['ex_date'])}


def main():
    with ThreadPoolExecutor(8) as pool:
        bulletins = list(pool.map(bulletin, BVL_DATES))
    source = {'bulletins': bulletins, 'dividends': dividend_table()}
    (OUT / 'fdx_primary_sources.json').write_text(json.dumps(source, indent=2) + '\n', encoding='utf-8')
    print(len(bulletins), len(source['dividends']['events']))


if __name__ == '__main__':
    main()
