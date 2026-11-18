"""Extract original EDGAR portfolio positions and proxy ticker observations."""

import re
from datetime import timedelta

import pandas as pd
from lxml import etree, html

from collect import ROOT, digest


def available_at(record):
    # Use the day after the official filing date even when receipt was earlier.
    end_of_et_filing_date = (pd.Timestamp(record['filing_date']) + timedelta(days=1)).tz_localize('America/New_York')
    return max(end_of_et_filing_date.tz_convert('UTC'), pd.Timestamp(record['accepted_at_utc']))


def verified_bytes(record):
    path = ROOT / record['file']
    if digest(path) != record['sha256']:
        raise ValueError(f'Unexpected source version: {path}')
    return path.read_bytes()


def cusip_valid(value):
    chars = '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ*@#'
    if value == '000000000' or not re.fullmatch(r'[0-9A-Z*@#]{8}[0-9]', value):
        return False
    digits = [chars.index(char) * (1 + index % 2) for index, char in enumerate(value)]
    return sum(num // 10 + num % 10 for num in digits) % 10 == 0


def clean_text(value):
    return ' '.join(value.split()).strip()


def normalize_name(value):
    """Retain class tokens, dropping punctuation, ordinary corporate endings and footnotes."""
    value = re.sub(r'\([a-z]{1,2}\)|\*', ' ', value, flags=re.I)
    value = re.sub(r'[.,]', '', value.upper()).replace('&', ' AND ')
    tokens = re.findall(r'[A-Z0-9]+', value)
    suffix = {'INC', 'CORP', 'CORPORATION', 'CO', 'COMPANY', 'LTD', 'LIMITED', 'PLC'}
    return ' '.join('CLASS' if token == 'CL' else token for token in tokens if token not in suffix)


def metadata(record, report_date=None):
    return {'accession': record['accession'], 'form': record['form'],
            'report_date': pd.Timestamp(report_date or record['report_date']),
            'filing_date': record['filing_date'], 'accepted_at_utc': pd.Timestamp(record['accepted_at_utc']),
            'available_at_utc': available_at(record)}


def parse_nport(record):
    root = etree.fromstring(verified_bytes(record))
    assert root.findtext('.//{*}regCik') == '0000884394'
    assert root.findtext('.//{*}repPdDate') == record['report_date']
    rows = []
    for position in root.findall('.//{*}invstOrSec'):
        field = lambda name: (position.findtext(f'{{*}}{name}') or '').strip()
        cusip = field('cusip')
        shares, value = float(field('balance')), float(field('valUSD'))
        if (field('assetCat'), field('curCd'), field('units'), field('payoffProfile')) != ('EC', 'USD', 'NS', 'Long'):
            continue
        isin = position.find('.//{*}isin')
        isin = None if isin is None else isin.get('value')
        if not (shares > 0 and value > 0 and (cusip_valid(cusip) or isin)):
            continue
        rows.append({**metadata(record), 'issuer_name': field('name'), 'issue_title': field('title'),
                     'cusip': cusip if cusip_valid(cusip) else None, 'lei': field('lei'), 'isin': isin,
                     'country': field('invCountry'), 'currency': 'USD', 'shares': shares, 'value_usd': value})
    assert len(rows) >= 480
    assert len(set(row['cusip'] or row['isin'] for row in rows)) == len(rows)
    return rows


def parse_proxy(record):
    raw = verified_bytes(record)
    if record['file'].endswith('.htm'):
        doc = html.fromstring(raw)
        pre = doc.xpath('//pre')
        text = ('\n'.join(element.text_content() for element in pre) if pre else
                '\n'.join(clean_text(element.text_content()) for element in doc.xpath('//p')))
        matcher = re.compile(r'^[ \t]*ISSUER\s*:[ \t]*(.+?)\s*'
                             r'TICKER\s*:[ \t]*([A-Z0-9.\-/]+)\s+CUSIP\s*:[ \t]*([A-Z0-9*@#]{9})\s*'
                             r'MEETING\s+DATE\s*:?[ \t]*(\d{1,2}/\d{1,2}/\d{4})', re.I | re.M)
    else:
        text = raw.decode('utf-8', errors='replace')
        matcher = re.compile(r'^([^\n<>]+)\n\s*TICKER\s*:[ \t]*([A-Z0-9.\-/]+)\s+SECURITY ID\s*:[ \t]*([A-Z0-9*@#]{9})\s*'
                             r'MEETING\s+DATE\s*:[ \t]*([A-Z]{3} \d{1,2}, \d{4})', re.I | re.M)
    text = text.replace('\xa0', ' ').replace('\r', '')
    assert 'VANGUARD 500 INDEX FUND' in clean_text(text[:5000]).upper()
    rows = []
    for name, ticker, cusip, meeting in matcher.findall(text):
        meeting_date = pd.Timestamp(meeting)
        report_date = pd.Timestamp(record['report_date'])
        if not cusip_valid(cusip) or not report_date - timedelta(days=366) < meeting_date <= report_date:
            continue
        rows.append({**metadata(record), 'issuer_name': clean_text(name), 'ticker': ticker.upper(),
                     'cusip': cusip, 'meeting_date': meeting_date})
    return rows


def parse_old_spy(record):
    raw = verified_bytes(record)
    total = None
    values = []
    if record['file'].endswith('.htm'):
        doc = html.fromstring(raw)
        active = False
        for element in doc.xpath('//tr'):
            cells = [clean_text(cell.text_content()) for cell in element.xpath('./td')]
            if not cells:
                continue
            first = cells[0].upper()
            nums = [int(cell.replace(',', '')) for cell in cells[1:] if re.fullmatch(r'[\d,]+', cell)]
            if first.startswith('TOTAL COMMON STOCKS') and active:
                if len(nums) == 1:
                    total = nums[0]
                break
            if first.startswith('COMMON STOCKS'):
                active = True
            if active and len(nums) == 2 and cells[0] and nums[0] > 0 and nums[1] > 0:
                values.append((cells[0], nums[0], nums[1]))
    else:
        text = raw.decode('utf-8', errors='replace')
        heading = re.search(r'^\s*COMMON STOCKS[^\n]*\bSHARES\b[^\n]*\bVALUE\b', text, re.I | re.M)
        if heading:
            tail = text[heading.end():]
            end = re.search(r'^\s*(?:TOTAL (?:INVESTMENTS|COMMON STOCKS)|IDENTIFIED COST)\b', tail, re.I | re.M)
            if end:
                total_rows = '\n'.join(tail[end.start():].lstrip().splitlines()[:2])
                nums = re.findall(r'\d[\d,]+', total_rows)
                total = int(nums[-1].replace(',', '')) if nums else None
                tail = tail[:end.start()]
            value_pattern = re.compile(r'^\s*(.+?)[.]{2,}\s*([\d,]+)\s*\$?\s*([\d,]+)\s*$', re.M)
            values = [(clean_text(name), int(shares.replace(',', '')), int(value.replace(',', '')))
                      for name, shares, value in value_pattern.findall(tail) if int(shares.replace(',', '')) > 0]

    # SEC Submissions has a stale report end for this file. The schedule header dates the actual holdings.
    report_date = record['report_date']
    if record['accession'] == '0001193125-14-428689':
        assert b'September&nbsp;30, 2014' in raw or b'September 30, 2014' in raw
        report_date = '2014-09-30'
    rows = [{**metadata(record, report_date), 'issuer_name': name, 'issue_title': name,
             'cusip': None, 'lei': None, 'isin': None, 'country': None,
             'currency': 'USD', 'shares': shares, 'value_usd': value}
            for name, shares, value in values]
    extracted = sum(row['value_usd'] for row in rows)
    quality = {**metadata(record, report_date), 'rows_extracted': len(rows), 'printed_total_usd': total,
               'extracted_total_usd': extracted, 'exact_total_match': extracted == total,
               'report_date_in_submissions': record['report_date']}
    return rows, quality
