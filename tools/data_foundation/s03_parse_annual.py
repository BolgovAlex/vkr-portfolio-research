"""Read exact annual cash flow and assets from original SEC 10-K statements."""

from datetime import date, timedelta
from decimal import Decimal
import json
import re

from lxml import etree, html

from tools.data_foundation.s03_edgar import digest, read_report, saved_report_path
from tools.data_foundation.s03_panel_inputs import normalize_name


ASSETS = re.compile(r'^total assets\s*[:.]?$', re.I)
CFO = re.compile(r'^(?:net )?cash(?: flows?)? (?!.*(?:discontinued|continuing|investing|financing))(?=.*\b(?:from|provided|used|generated)\b)(?:[a-z()/-]+ ){0,8}(?:operating activities|operations)\s*[:.]?$', re.I)
BALANCE = re.compile(r'\b(?:consolidated (?:balance sheets?|statements? of financial (?:condition|position))|balance sheets?\s*\(consolidated\))\b', re.I)
CASH_FLOW = re.compile(r'\b(?:consolidated (?:statements? of cash flows?|cash flow statements?)|statements? of consolidated cash flows?)\b', re.I)
UNITS = re.compile(r'\b(?:in\s+(thousands|millions|billions)(?:\s+of\s+(?:us |u\.s\. )?dollars)?|(thousands|millions|billions)\s+of\s+(?:us |u\.s\. )?dollars)\b', re.I)
YEAR = re.compile(r'(?<!\d)(?:19[89]\d|20[012]\d)(?!\d)')
NUMBER = re.compile(r'^\$?\s*(\()?(\s*[-−]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s*(\))?\s*$')
ZERO = {'—', '–', '-', '\x97', '--'}
STATES = set('AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY DC'.split())
MONEY = {'thousands': 1_000, 'millions': 1_000_000, 'billions': 1_000_000_000}
STATEMENTS = {'assets': (ASSETS, BALANCE), 'cfo': (CFO, CASH_FLOW)}


def clean(value):
    return ' '.join(value.replace('\u200b', '').split())


def header_value(header, label):
    match = re.search(r'^\s*' + label + r':[^\S\r\n]*([^\r\n]+)', header, re.M)
    return match.group(1).strip() if match else None


def sec_date(compact):
    return date.fromisoformat(f'{compact[:4]}-{compact[4:6]}-{compact[6:8]}')


def amounts(cells):
    values = []
    pending = ''
    for cell in cells:
        cell = cell.strip()
        if cell in ZERO and pending.strip() in ('', '$'):
            values.append(Decimal(0))
            pending = ''
            continue
        pending = f'{pending} {cell}'.strip()
        match = NUMBER.fullmatch(pending)
        if not match:
            if pending in ('$', '(', '$ (') or (not values and re.fullmatch(r'[A-Z](?:\([0-9]\))?', pending)):
                if pending[:1].isalpha():
                    pending = ''
                continue
            return []
        opened, raw, closed = match.groups()
        if opened and not closed:
            continue
        if not opened and closed:
            return []
        decimal = Decimal(raw.strip().replace('−', '-').replace(',', ''))
        values.append(-decimal if opened else decimal)
        pending = ''
    return values if not pending else []


def row_label(value):
    value = re.sub(r'\s*\([0-9a-zA-Z]\)\s*$', '', value)
    return value.strip(' .:')


def selected_context(head, before, end, units_pattern=UNITS):
    joined = clean(' '.join(head))
    year_rows = (tuple(dict.fromkeys(int(year) for year in YEAR.findall(line))) for line in head)
    years = next((line for line in year_rows if len(line) >= 2), ())
    if not years:
        years = tuple(dict.fromkeys(int(year) for year in YEAR.findall(before)))
    if len(years) < 2 or max(years) not in {end.year, end.year - (end.month == 1)}:
        return None
    if max(years) != end.year and not re.search(rf'\bJanuary\s+0?{end.day},?\s+{end.year}\b', before + ' ' + joined, re.I):
        return None
    if sorted(years, reverse=True) != list(years) and sorted(years) != list(years):
        return None
    relevant = before + ' ' + joined
    if re.search(r'\b(?:CANADIAN|AUSTRALIAN|HONG KONG|SINGAPORE) DOLLARS|\b(?:EUROS|YEN|POUNDS STERLING)\b|(?:^|\W)C\$|(?:^|\W)CAD\b', relevant, re.I):
        return None
    unit_matches = [first or second for first, second in units_pattern.findall(joined)]
    if not unit_matches:
        unit_matches = [first or second for first, second in units_pattern.findall(before)]
    if len({unit.lower() for unit in unit_matches}) != 1:
        return None
    return MONEY[unit_matches[0].lower()], years.index(max(years)), len(years)


def extract_candidate(kind, rows, before, end, position, mode):
    pattern, heading = STATEMENTS[kind]
    head = [clean(' '.join(row)) for row in rows[:12]]
    heading_context = clean(before + ' ' + ' '.join(head[:5]))
    matches = list(heading.finditer(heading_context))
    if not matches and re.search(r'\bITEM\s+8\b', heading_context, re.I):
        alternatives = 'balance sheets?' if kind == 'assets' else 'cash flows? statements?|statements? of cash flows?'
        matches = list(re.finditer(r'\b(?:' + alternatives + r')\b', heading_context, re.I))
    if not matches:
        return []
    after_heading = heading_context[matches[-1].end():]
    if re.search(r'\b(?:as follows|following table|selected financial data|unconsolidated|parent company only)\b', after_heading, re.I):
        return []
    if len(after_heading) > 360:
        return []
    context = selected_context(head[:6], before[-550:], end)
    if context is None:
        return []
    multiplier, current_column, year_count = context
    matched = []
    for idx, cells in enumerate(rows):
        if not cells or not pattern.fullmatch(row_label(cells[0])):
            continue
        numbers = amounts(cells[1:])
        if len(numbers) != year_count:
            continue
        number = numbers[current_column]
        if kind == 'assets' and number <= 0:
            continue
        matched.append({'usd': str(number * multiplier), 'row': ' | '.join(cells)[:500],
                        'statement_heading': heading_context[max(0, matches[-1].start() - 90):][:500],
                        'unit_multiplier': multiplier, 'locator': f'{mode}:{position}:{idx}'})
    return matched


def html_statements(body, end):
    tree = html.fromstring(body)
    results = {'assets': [], 'cfo': []}
    for table_idx, table in enumerate(tree.xpath('//table')):
        rows = [[clean(cell.text_content()) for cell in tr.xpath('./td|./th')]
                for tr in table.xpath('./tr|./thead/tr|./tbody/tr|./tfoot/tr')]
        rows = [[cell for cell in row if cell] for row in rows]
        matches = [kind for kind, (pattern, _) in STATEMENTS.items()
                   if any(row and pattern.fullmatch(row_label(row[0])) for row in rows)]
        if not matches:
            continue
        before = clean(' '.join(str(x) for x in table.xpath('preceding::text()[normalize-space()][position()<=24]')))[-850:]
        for kind in matches:
            results[kind].extend(extract_candidate(kind, rows, before, end, table_idx, 'html'))
    return results


def text_statements(body, end):
    text = body.decode('latin-1')
    results = {'assets': [], 'cfo': []}
    for table_idx, match in enumerate(re.finditer(r'<TABLE>(.*?)</TABLE>', text, re.I | re.S)):
        prior = clean(re.sub(r'<[^>]*>', ' ', text[max(0, match.start() - 900):match.start()]))
        rows = []
        for line in match[1].splitlines():
            line = re.sub(r'<[^>]*>', '', line).strip()
            line = re.sub(r'\.{2,}', '  ', line)
            if line:
                rows.append([clean(cell) for cell in re.split(r'\s{2,}', line) if cell.strip()])
        for i in range(1, len(rows)):
            previous, current = rows[i - 1], rows[i]
            if len(previous) == 1 and len(current) >= 2:
                combined = f'{previous[0]} {current[0]}'
                if CFO.fullmatch(row_label(combined)):
                    current[0] = combined
        for kind in STATEMENTS:
            results[kind].extend(extract_candidate(kind, rows, prior, end, table_idx, 'text'))
    return results


def unique_pair(items):
    if any(len({Decimal(row['usd']) for row in items[kind]}) != 1 for kind in STATEMENTS):
        return None
    return {kind: min(items[kind], key=lambda item: item['locator']) for kind in STATEMENTS}


def parse_report(path, candidate):
    receipt_path = path.with_suffix(path.suffix + '.json')
    if not receipt_path.is_file() or not saved_report_path(path).is_file():
        return 'download_unavailable', None
    receipt = json.loads(receipt_path.read_bytes())
    data = read_report(path)
    if not receipt['sha256'] or digest(data) != receipt['sha256']:
        raise ValueError(f'Changed original report: {path}')
    header = data.split(b'</SEC-HEADER>', 1)[0].split(b'</IMS-HEADER>', 1)[0].decode('latin-1')
    accession = header_value(header, 'ACCESSION NUMBER')
    cik = header_value(header, 'CENTRAL INDEX KEY')
    filed = header_value(header, 'FILED AS OF DATE')
    period = header_value(header, 'CONFORMED PERIOD OF REPORT')
    form = header_value(header, 'CONFORMED SUBMISSION TYPE')
    name = header_value(header, 'COMPANY CONFORMED NAME')
    try:
        filing_day = sec_date(filed or '')
        end = sec_date(period or '')
    except ValueError:
        return 'conflicting_or_incomplete_sec_header', None
    if (not all((accession, cik, filed, period, form, name)) or cik != candidate.cik or accession != path.stem
            or filing_day.isoformat() != candidate.filed or form != candidate.form
            or normalize_name(name) != normalize_name(candidate.edgar_name)
            or len(re.findall('CENTRAL INDEX KEY:', header)) != 1):
        return 'conflicting_or_incomplete_sec_header', None
    if header_value(header, 'STATE OF INCORPORATION') not in STATES:
        return 'usd_currency_not_established_for_foreign_registrant', None
    if not 0 <= (filing_day - end).days <= 370:
        return 'filing_period_not_current_annual_report', None
    documents = []
    for doc in re.findall(rb'<DOCUMENT>(.*?)</DOCUMENT>', data, re.S):
        doc_type = re.search(rb'<TYPE>([^\r\n]+)', doc[:220])
        filename = re.search(rb'<FILENAME>([^\r\n]+)', doc[:400])
        if not doc_type or not filename:
            continue
        doc_type = doc_type[1].strip().decode('ascii', errors='replace')
        if doc_type == form or doc_type == 'EX-13' or doc_type.startswith('EX-13.'):
            documents.append((doc_type, filename[1].strip().decode('latin-1'), doc))
    parsed = []
    for doc_type, filename, body in documents:
        if re.search(rb'<html\b|<table\s+[^>]*\b(?:border|width|cellpadding)\s*=', body[:10_000], re.I):
            try:
                items = html_statements(body, end)
            except etree.ParserError:
                continue
        else:
            items = text_statements(body, end)
        chosen = unique_pair(items)
        if chosen is not None:
            parsed.append((doc_type, filename, chosen))
    if not parsed:
        return 'exact_consolidated_statement_pair_unresolved', None
    if len({(Decimal(chosen['cfo']['usd']), Decimal(chosen['assets']['usd'])) for _, _, chosen in parsed}) != 1:
        return 'conflicting_consolidated_statement_pairs', None
    # If the 10-K incorporates Exhibit 13, use the attached annual report from the same accession.
    doc_type, filename, chosen = sorted(parsed, key=lambda item: (item[0] != form, item[1]))[0]
    numerator, denominator = (chosen[kind]['usd'] for kind in ('cfo', 'assets'))
    version = {'cik': cik, 'accession': accession, 'period_start': None, 'period_end': end.isoformat(),
               'source_filed': candidate.filed, 'available_date': (filing_day + timedelta(days=1)).isoformat(),
               'numerator': numerator, 'denominator': denominator,
               'cfo_to_assets': float(Decimal(numerator) / Decimal(denominator)), 'source_sha256': receipt['sha256'],
               'source_path': receipt['path'], 'source_url': receipt['url'], 'source_kind': 'sec_original_annual_statement',
               'version_id': accession, 'filing_form': form, 'document_type': doc_type, 'document_name': filename,
               'edgar_name': name, 'index_sha256': candidate.index_sha256}
    for kind, fields in chosen.items():
        version.update({f'{kind}_{key}': value for key, value in fields.items() if key != 'usd'})
    return 'accepted_exact_original_statement_pair', version
