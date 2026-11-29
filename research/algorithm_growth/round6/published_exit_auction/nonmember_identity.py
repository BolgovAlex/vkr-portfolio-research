"""Read dated ticker and CUSIP evidence without requiring index membership."""

from bisect import bisect_left
from decimal import Decimal
import json
from pathlib import Path
import re
import xml.etree.ElementTree as ET

from research.algorithm_growth.round6.published_exit_auction import run


SOURCES = Path(__file__).with_name('nonmember_sources.json')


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
