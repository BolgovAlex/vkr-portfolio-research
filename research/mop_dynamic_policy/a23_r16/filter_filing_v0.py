"""Извлекать только целевой класс и биржи регистрации из титула SEC."""

import argparse
import re
from datetime import date
from html.parser import HTMLParser

LATE = re.compile(r'(?<!\d)(?:20(?:2[2-9]|[3-9]\d)(?:\d{4})?|(?:0?[1-9]|1[0-2])[/.-](?:0?[1-9]|[12]\d|3[01])[/.-](?:2[2-9]|[3-9]\d))(?!\d)')
COMMON = re.compile(r'\bcommon\s+(?:stock|shares?)\b', re.I)
PREFERRED = re.compile(r'\b(?:preferred|bond|notes?|warrants?|debt)\b', re.I)


class Tables(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.depth, self.table, self.row, self.cell = 0, None, None, None
        self.tables = []

    def handle_starttag(self, tag, attrs):
        if tag == 'table':
            if self.depth == 0:
                self.table = []
            self.depth += 1
        elif tag == 'tr' and self.depth == 1:
            self.row = []
        elif tag in ('td', 'th') and self.depth == 1 and self.row is not None:
            self.cell = []

    def handle_data(self, text):
        if self.cell is not None:
            self.cell.append(text)

    def handle_endtag(self, tag):
        if tag in ('td', 'th') and self.depth == 1 and self.cell is not None:
            self.row.append(' '.join(' '.join(self.cell).split()))
            self.cell = None
        elif tag == 'tr' and self.depth == 1 and self.row is not None:
            self.table.append(self.row)
            self.row = None
        elif tag == 'table' and self.depth:
            self.depth -= 1
            if self.depth == 0:
                self.tables.append(self.table)
                self.table = None


def exchanges(text):
    result = []
    for label, pattern in [('NYSE', r'New York Stock Exchange|\bNYSE\b'),
                           ('Nasdaq Global Select Market', r'Nasdaq Global Select Market'),
                           ('Chicago Stock Exchange', r'Chicago Stock Exchange')]:
        if re.search(pattern, text, re.I):
            result.append(label)
    return result


def extract_cover(raw, ticker, filed_date, allowed_tickers):
    day = date.fromisoformat(filed_date)
    if not date(2019, 1, 1) <= day <= date(2021, 12, 31) or ticker not in allowed_tickers:
        raise ValueError('период или выпуск вне очереди')
    parser = Tables()
    parser.feed(raw.decode('utf-8', errors='strict'))
    found = []
    for table in parser.tables:
        joined = ' '.join(' '.join(row) for row in table)
        if not re.search(r'trading\s+symbol', joined, re.I) or not re.search(r'exchange\s+on\s+which\s+registered', joined, re.I):
            continue
        for i, row in enumerate(table):
            clean = [' '.join(cell.split()) for cell in row]
            if not any(cell.strip(' *') == ticker for cell in clean):
                continue
            row_text = ' '.join(clean)
            if LATE.search(row_text) or not COMMON.search(row_text) or PREFERRED.search(row_text):
                continue
            venues = exchanges(row_text)
            if i + 1 < len(table):
                after = ' '.join(table[i + 1])
                if not LATE.search(after) and not COMMON.search(after) and not PREFERRED.search(after):
                    venues = list(dict.fromkeys(venues + exchanges(after)))
            if venues:
                found.append({'ticker': ticker, 'filed_date': filed_date, 'class': 'common',
                              'registered_exchanges': ';'.join(venues)})
    if len(found) != 1:
        raise ValueError('нет единственной целевой строки титула')
    return found[0]


def synthetic_test():
    html = b'''<table><tr><th>Title of each class</th><th>Trading Symbol(s)</th>
    <th>Name of each exchange on which registered</th></tr>
    <tr><td>Common Stock</td><td>VZ</td><td>New York Stock Exchange</td></tr>
    <tr><td></td><td></td><td>Nasdaq Global Select Market</td></tr>
    <tr><td>Preferred stock</td><td>OTHER</td><td>NYSE</td></tr></table>'''
    result = extract_cover(html, 'VZ', '2021-10-26', {'VZ'})
    if result['registered_exchanges'] != 'NYSE;Nasdaq Global Select Market':
        raise AssertionError('пропущена вторая биржа')
    for raw, ticker, day, allowed in [
        (html, 'OTHER', '2021-10-26', {'VZ'}),
        (html, 'VZ', '2022-01-01', {'VZ'}),
        (html.replace(b'Common Stock', b'Preferred Stock'), 'VZ', '2021-10-26', {'VZ'}),
        (html.replace(b'Common Stock', b'Common Stock 20220102'), 'VZ', '2021-10-26', {'VZ'}),
    ]:
        try:
            extract_cover(raw, ticker, day, allowed)
        except ValueError:
            continue
        raise AssertionError('принят посторонний выпуск, класс или дата')
    print('PASS: двойная регистрация сохранена, четыре подмены отклонены')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--selftest', action='store_true')
    args = parser.parse_args()
    if not args.selftest:
        parser.error('укажите --selftest')
    synthetic_test()


if __name__ == '__main__':
    main()
