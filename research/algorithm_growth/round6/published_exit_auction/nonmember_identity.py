"""Read dated ticker and CUSIP evidence without requiring index membership."""

from bisect import bisect_left
from decimal import Decimal
import html
import json
from pathlib import Path
import re
import xml.etree.ElementTree as ET

from research.algorithm_growth.round6.published_exit_auction import run


SOURCES = Path(__file__).with_name('nonmember_sources.json')
EARLY_SOURCES = Path(__file__).with_name('early_proxy_sources.json')

PROXY_CHECKS = {
    'FSLR-npx-2017.html': r'First Solar, Inc\. FSLR 336433107 05/17/2017',
    'FSLR-npx-2018.txt': r'Security: 336433107 Meeting Type: Annual Meeting Date: 16-May-2018 Ticker: FSLR',
    'FSLR-13g-2017.txt': (
        r'FIRST SOLAR, INC -* \(Name of Issuer\) Common Stock -* \(Title of Class of Securities\) '
        r'336433107 -* \(CUSIP Number\) December 31, 2017'
    ),
    'URBN-npx-2017.html': r'Urban Outfitters, Inc\. Ticker Symbol: URBN CUSIP: 917047102 Record Date: 3/17/2017',
    'URBN-npx-2018.html': (
        r'Urban Outfitters, Inc\. Meeting Date: 06/05/2018 Country: USA Primary Security ID: 917047102 '
        r'Record Date: 04/06/2018 Meeting Type: Annual Ticker: URBN'
    ),
    'URBN-13g-2017.html': (
        r'Name of issuer: Urban Outfitters Inc Title of Class of Securities: Common Stock CUSIP Number: 917047102 '
        r'Date of Event Which Requires Filing of this Statement: December 31, 2017'
    ),
}


def read_early_ranges(raw, xel_range):
    receipts = json.loads(EARLY_SOURCES.read_text())
    if len(receipts) != len(PROXY_CHECKS) or {r['file'] for r in receipts} != PROXY_CHECKS.keys():
        raise ValueError('Early proxy and common-share source list differs')
    for receipt in receipts:
        path = raw / receipt['file']
        if run.digest(path) != receipt['sha256'] or path.stat().st_size != receipt['bytes']:
            raise ValueError(f'Early identifier source differs: {path.name}')
        plain = path.read_bytes().decode('utf-8', errors='replace')
        if path.suffix == '.html':
            plain = html.unescape(re.sub(r'<[^>]*>', ' ', plain))
        if not re.search(PROXY_CHECKS[path.name], ' '.join(plain.split()), flags=re.IGNORECASE):
            raise ValueError(f'Early symbol, CUSIP or date differs: {path.name}')
    return {
        ('FSLR', 'CUSIP.336433107'): ('2017-05-17', '2018-05-16', 'sec_proxy_and_13g'),
        ('URBN', 'CUSIP.917047102'): ('2017-03-17', '2018-04-06', 'sec_proxy_and_13g'),
        ('XEL', 'CUSIP.98389B100'): (*xel_range, 'nasdaq_listing_and_sec_proxy'),
    }


def read_sources(raw):
    files = json.loads(SOURCES.read_text())
    portfolios = {}
    for receipt in files['nport']:
        path = raw / receipt['file']
        day = receipt['date']
        if run.digest(path) != receipt['sha256'] or path.stat().st_size != receipt['bytes']:
            raise ValueError(f'MDY file differs on {day}')
        report = ET.parse(path).getroot()
        if (report.findtext('.//{*}repPdDate') != day or report.findtext('.//{*}regCik') != '0000936958'
                or report.findtext('.//{*}submissionType') != 'NPORT-P' or day in portfolios):
            raise ValueError(f'MDY report identity differs on {day}')
        holdings = set()
        for row in report.findall('.//{*}invstOrSec'):
            ticker = row.find('{*}identifiers/{*}ticker')
            issue = row.findtext('{*}cusip')
            if (ticker is not None and issue and row.findtext('{*}assetCat') == 'EC'
                    and row.findtext('{*}units') == 'NS' and Decimal(row.findtext('{*}balance')) > 0):
                holdings.add((ticker.attrib['value'], 'CUSIP.' + issue))
        portfolios[day] = holdings

    exchange, vote = files['xel']
    contents = []
    for receipt in (exchange, vote):
        path = raw / receipt['file']
        if run.digest(path) != receipt['sha256'] or path.stat().st_size != receipt['bytes']:
            raise ValueError(f"XEL source differs on {receipt['date']}")
        contents.append(path.read_text(encoding='utf-8'))
    notice, proxy = contents
    notice = notice.replace('<br />', '')
    exchange_row = re.compile(r'98389B100\s*</td>\s*<td[^>]*>\s*XEL\s*</td>\s*<td[^>]*>\s*XEL')
    proxy_row = r'Ticker:\s+XEL\s+Security ID:\s+98389B100\s+Meeting Date:[^\n]*\nRecord Date:\s+MAR 25, 2020'
    if not ('Tuesday, January 2, 2018' in notice and exchange_row.search(notice) and re.search(proxy_row, proxy)):
        raise ValueError('XEL ticker, CUSIP or dates differ')
    return portfolios, (exchange['date'], vote['date'])


def match(selected, wrds, portfolios, xel_range):
    by_date = sorted(portfolios)
    wrds_symbols = {(row['date'], row['symbol']) for row in wrds.values()}
    matched = {}
    for (day, symbol), prior in sorted(selected.items()):
        if (day, symbol) in wrds_symbols:
            continue
        issue = prior['security_id']
        cursor = bisect_left(by_date, day)
        if (symbol, issue) == ('XEL', 'CUSIP.98389B100') and xel_range[0] <= day < xel_range[1]:
            before, after = xel_range
            source = 'nasdaq_listing_and_sec_proxy'
        elif 0 < cursor < len(by_date) and by_date[cursor] != day:
            before, after = by_date[cursor - 1:cursor + 1]
            if (symbol, issue) not in portfolios[before] or (symbol, issue) not in portfolios[after]:
                continue
            source = 'mdy_sec_nport'
        else:
            continue
        matched[day, symbol] = {'date': day, 'symbol': symbol, 'security_id': issue,
                                'listed_identity_source': source, 'listed_identity_before': before,
                                'listed_identity_after': after}
    return matched
