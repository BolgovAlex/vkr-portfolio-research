"""Синтетический разбор титульной таблицы SEC, без допуска источников."""

import argparse
import re
from html.parser import HTMLParser

LATE = re.compile(r'(?<!\d)(?:20(?:2[2-9]|[3-9]\d)(?:\d{4})?|(?:0?[1-9]|1[0-2])[/.-](?:0?[1-9]|[12]\d|3[01])[/.-](?:2[2-9]|[3-9]\d))(?!\d)')
COMMON = re.compile(r'\bcommon\s+(?:stock|shares?)\b', re.I)
PREFERRED = re.compile(r'\b(?:preferred|bond|notes?|warrants?|debt|depositary)\b', re.I)
VENUE = re.compile(r'New York Stock Exchange|\bNYSE(?:\s+Arca)?\b|Nasdaq|Chicago Stock Exchange', re.I)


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


def class_label(text):
    if not COMMON.search(text) or PREFERRED.search(text) or LATE.search(text):
        return ''
    explicit = re.findall(r'\bclass\s+([A-Z])\b', text, re.I)
    if len(set(x.upper() for x in explicit)) > 1:
        return ''
    return 'CL ' + explicit[0].upper() if explicit else 'COM'


def _extract_cover(html, ticker, expected_class):
    parser = Tables()
    parser.feed(html)
    results = []
    for table in parser.tables:
        for header_index, header in enumerate(table):
            positions = {}
            for i, cell in enumerate(header):
                if re.search(r'title\s+of\s+each\s+class', cell, re.I):
                    positions['class'] = i
                if re.search(r'trading\s+symbol', cell, re.I):
                    positions['ticker'] = i
                if re.search(r'exchange\s+on\s+which\s+registered', cell, re.I):
                    positions['venue'] = i
            if set(positions) != {'class', 'ticker', 'venue'} or len(set(positions.values())) != 3:
                continue
            for index in range(header_index + 1, len(table)):
                row = table[index]
                if max(positions.values()) >= len(row) or row[positions['ticker']].strip(' *') != ticker:
                    continue
                description = row[positions['class']]
                observed_class = class_label(description)
                expected = 'COM' if expected_class == 'COM NEW' else expected_class
                if not observed_class or observed_class != expected:
                    continue
                venue = row[positions['venue']].strip()
                if not venue or not VENUE.search(venue) or LATE.search(venue):
                    continue
                venues = [venue]
                if index + 1 < len(table):
                    after = table[index + 1]
                    if (len(after) == len(row) and all(not cell for j, cell in enumerate(after) if j != positions['venue'])
                            and VENUE.search(after[positions['venue']]) and not LATE.search(after[positions['venue']])):
                        venues.append(after[positions['venue']].strip())
                results.append({'ticker': ticker, 'observed_class': observed_class,
                                'registered_exchanges': ';'.join(venues),
                                'class_compatibility': 'name_compatible_not_direct_cusip_proof'})
    unique = {tuple(sorted(r.items())) for r in results}
    if len(unique) != 1:
        raise ValueError('нет единственной целевой строки титула')
    return dict(next(iter(unique)))


def synthetic_test():
    template = '''<table><tr><th>Title of each class</th><th>Trading Symbol(s)</th>
    <th>Name of each exchange on which registered</th></tr>{}</table>'''
    head = '<tr><td>Common Stock</td><td>VZ</td><td>New York Stock Exchange</td></tr>'
    valid = head + '<tr><td></td><td></td><td>Nasdaq Global Select Market</td></tr>'
    x = _extract_cover(template.format(valid), 'VZ', 'COM')
    if x['registered_exchanges'] != 'New York Stock Exchange;Nasdaq Global Select Market':
        raise AssertionError('пропущена двойная регистрация')
    next_issue = head + '<tr><td>Depositary Shares</td><td>OTHER</td><td>Nasdaq Global Select Market</td></tr>'
    x = _extract_cover(template.format(next_issue), 'VZ', 'COM')
    if x['registered_exchanges'] != 'New York Stock Exchange':
        raise AssertionError('присоединена соседняя бумага')
    arca = head.replace('New York Stock Exchange', 'NYSE Arca')
    if _extract_cover(template.format(arca), 'VZ', 'COM')['registered_exchanges'] != 'NYSE Arca':
        raise AssertionError('NYSE Arca сведена к NYSE')
    for body, ticker, expected in [
        (head.replace('<td>VZ</td>', '<td>OTHER</td>'), 'VZ', 'COM'),
        (head.replace('Common Stock', 'Preferred Stock'), 'VZ', 'COM'),
        (head.replace('Common Stock', 'Class B Common Stock'), 'VZ', 'CL A'),
        (head.replace('Common Stock', 'Common Stock 20220102'), 'VZ', 'COM'),
        ('<tr><td>VZ</td><td>OTHER</td><td>Common Stock NYSE</td></tr>', 'VZ', 'COM'),
    ]:
        try:
            _extract_cover(template.format(body), ticker, expected)
        except ValueError:
            continue
        raise AssertionError('принят посторонний тикер, класс или дата')
    print('PASS: двойная регистрация, соседний выпуск, NYSE Arca и пять подмен')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--selftest', action='store_true')
    args = parser.parse_args()
    if not args.selftest:
        parser.error('укажите --selftest')
    synthetic_test()


if __name__ == '__main__':
    main()
