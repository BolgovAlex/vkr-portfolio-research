"""Recover exact rows from already verified annual statement tables."""

from concurrent.futures import ProcessPoolExecutor
from datetime import date
from decimal import Decimal
import os
import re

from lxml import html
import pandas as pd

from tools.data_foundation.s03_edgar import OUT, digest, read_report
from tools.data_foundation.s03_parse_annual import CFO, amounts, clean, row_label, selected_context


EARLY_END = '2010-12-31'
INPUT = OUT / 'original_report_versions.parquet'
CASH = re.compile(r'^cash and cash equivalents$', re.I)
LIABILITIES = re.compile(r'^total liabilities$', re.I)
PPE = re.compile(r'^(?:(?:cash )?payments? (?:for|to acquire)(?: the acquisition of)?|purchases? of|acquisitions? of|additions to) property,? plant,? and equipment$', re.I)
INVESTING = re.compile(r'^(?:cash flows? from |cash (?:provided by|used in) )?investing(?: activities)?$', re.I)
FINANCING = re.compile(r'^(?:cash flows? from )?financing(?: activities)?$', re.I)


def original_document(payload, expected):
    for document in re.findall(rb'<DOCUMENT>(.*?)</DOCUMENT>', payload, re.S):
        doc_type = re.search(rb'<TYPE>([^\r\n]+)', document[:220])
        name = re.search(rb'<FILENAME>([^\r\n]+)', document[:400])
        if (doc_type and name and doc_type[1].strip().decode('ascii', errors='replace') == expected.document_type
                and name[1].strip().decode('latin-1') == expected.document_name):
            return document
    raise ValueError(f'Previously verified document missing for accession {expected.accession}')


def statement_tables(document, method, offsets):
    if method == 'html':
        tables = html.fromstring(document).xpath('//table')
        for offset in offsets:
            table = tables[offset]
            before = clean(' '.join(str(value) for value in table.xpath('preceding::text()[normalize-space()][position()<=24]')))[-850:]
            rows = [[clean(cell.text_content()) for cell in tr.xpath('./td|./th')]
                    for tr in table.xpath('./tr|./thead/tr|./tbody/tr|./tfoot/tr')]
            yield offset, [[cell for cell in row if cell] for row in rows], before
        return
    text = document.decode('latin-1')
    matches = list(re.finditer(r'<TABLE>(.*?)</TABLE>', text, re.I | re.S))
    for offset in offsets:
        match = matches[offset]
        prior = clean(re.sub(r'<[^>]*>', ' ', text[max(0, match.start() - 900):match.start()]))
        rows = []
        for line in match[1].splitlines():
            line = re.sub(r'<[^>]*>', '', line).strip()
            line = re.sub(r'\.{2,}', '  ', line)
            if line:
                cells = [clean(cell) for cell in re.split(r'\s{2,}', line) if cell.strip()]
                if rows and len(rows[-1]) == 1 and len(cells) >= 2:
                    combined = f'{rows[-1][0]} {cells[0]}'
                    if CFO.fullmatch(row_label(combined)):
                        cells[0] = combined
                rows.append(cells)
        yield offset, rows, prior


def table_context(tables, locator, expected, end):
    mode, offset, row_number = locator.split(':')
    rows, before = tables[mode, int(offset)]
    head = [clean(' '.join(row)) for row in rows[:6]]
    multiplier, current, column_count = selected_context(head, before[-550:], end)
    anchor = rows[int(row_number)]
    assert ' | '.join(anchor)[:500] == expected
    return rows, int(row_number), column_count, current, multiplier, mode, offset


def read_amount(rows, expression, start, stop, column_count, current, multiplier, mode, offset, sign):
    matches = []
    for position in range(start, stop):
        cells = rows[position]
        if cells and expression.fullmatch(row_label(cells[0])):
            values = amounts(cells[1:])
            if len(values) == column_count and sign * values[current] >= 0:
                matches.append({'usd': str(sign * values[current] * multiplier), 'printed_row': ' | '.join(cells)[:500],
                                'locator': f'{mode}:{offset}:{position}', 'printed_unit_multiplier': multiplier})
    if len(matches) == 1:
        return matches[0]
    return None


def recover(report_dict):
    from types import SimpleNamespace

    report = SimpleNamespace(**report_dict)
    payload = read_report(OUT / report.source_path)
    assert digest(payload) == report.source_sha256
    document = original_document(payload, report)
    end = date.fromisoformat(report.period_end)
    offsets = {}
    for locator in (report.assets_locator, report.cfo_locator):
        mode, offset, _ = locator.split(':')
        offsets.setdefault(mode, set()).add(int(offset))
    tables = {(mode, offset): (rows, before) for mode, values in offsets.items()
              for offset, rows, before in statement_tables(document, mode, sorted(values))}
    balance, asset_row, bc, bi, bm, bmode, btable = table_context(tables, report.assets_locator, report.assets_row, end)
    annual, cfo_row, ac, ai, am, amode, atable = table_context(tables, report.cfo_locator, report.cfo_row, end)
    assert bm == report.assets_unit_multiplier and am == report.cfo_unit_multiplier
    assert amounts(balance[asset_row][1:])[bi] * bm == Decimal(report.denominator)
    assert amounts(annual[cfo_row][1:])[ai] * am == Decimal(report.numerator)
    cash = read_amount(balance, CASH, 0, asset_row, bc, bi, bm, bmode, btable, 1)
    liabilities = read_amount(balance, LIABILITIES, asset_row + 1, len(balance), bc, bi, bm, bmode, btable, 1)
    start = [i for i, cells in enumerate(annual) if cells and i > cfo_row and INVESTING.fullmatch(row_label(cells[0]))]
    stop = [i for i, cells in enumerate(annual) if cells and i > cfo_row and FINANCING.fullmatch(row_label(cells[0]))]
    capex = None
    if len(start) == len(stop) == 1 and start[0] < stop[0]:
        capex = read_amount(annual, PPE, start[0] + 1, stop[0], ac, ai, am, amode, atable, -1)
    return (report_dict, cash, liabilities, capex)


def recover_early(ciks):
    originals = pd.read_parquet(INPUT, filters=[('source_filed', '<=', EARLY_END)])
    originals = originals.loc[originals.cik.isin(ciks)]
    with ProcessPoolExecutor(max_workers=min(6, os.cpu_count() or 1)) as pool:
        recovered = list(pool.map(recover, originals.to_dict('records'), chunksize=8))
    return recovered
