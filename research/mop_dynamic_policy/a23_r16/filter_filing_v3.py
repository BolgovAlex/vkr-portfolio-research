"""Синтетический строгий разбор титульной таблицы SEC без допуска источников."""

import argparse
import re
from html.parser import HTMLParser

LATE = re.compile(r'(?<!\d)(?:20(?:2[2-9]|[3-9]\d)(?:\d{4})?|(?:0?[1-9]|1[0-2])[/.-](?:0?[1-9]|[12]\d|3[01])[/.-](?:2[2-9]|[3-9]\d))(?!\d)')
COMMON = re.compile(r'\bcommon\s+(?:stock|shares?)\b', re.I)
PREFERRED = re.compile(r'\b(?:preferred|bond|notes?|warrants?|debt|depositary)\b', re.I)
VENUES = [r'(?:the\s+)?new york stock exchange(?:,?\s*(?:inc\.?|llc))?',
          r'nyse(?:\s+arca)?(?:,?\s*(?:inc\.?|llc))?',
          r'(?:the\s+)?nasdaq(?:\s+global\s+select\s+market|\s+stock\s+market)?(?:,?\s*llc)?',
          r'(?:the\s+)?chicago stock exchange(?:,?\s*(?:inc\.?|llc))?']


class Tables(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.depth, self.table, self.row, self.cell = 0, None, None, None
        self.tables = []

    def handle_starttag(self, tag, attrs):
        if tag == 'table':
            if self.depth == 0:
                self.table = []
            elif self.row is not None:
                self.row['nested'] = True
            self.depth += 1
        elif tag == 'tr' and self.depth == 1:
            self.row = {'cells': [], 'nested': False}
        elif tag in ('td', 'th') and self.depth == 1 and self.row is not None:
            self.cell = []

    def handle_data(self, text):
        if self.cell is not None and self.depth == 1:
            self.cell.append(text)

    def handle_endtag(self, tag):
        if tag in ('td', 'th') and self.depth == 1 and self.cell is not None:
            self.row['cells'].append(' '.join(' '.join(self.cell).split()))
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
    text = ' '.join(text.split())
    if PREFERRED.search(text) or LATE.search(text):
        return ''
    par = r'(?:\s*[,;]?\s*(?:\(?\s*(?:\$[0-9]+(?:\.[0-9]+)?\s+par\s+value|par\s+value(?:\s+of)?\s*\$[0-9]+(?:\.[0-9]+)?|no\s+par\s+value|without\s+par\s+value)(?:\s+per\s+share)?\s*\)?))?'
    match = re.fullmatch(r'(?:class\s+([A-Z])\s+)?common\s+(?:stock|shares?)' + par + r'\.?', text, re.I)
    if match:
        return 'CL ' + match.group(1).upper() if match.group(1) else 'COM'
    match = re.fullmatch(r'common\s+(?:stock|shares?)\s*,\s*class\s+([A-Z])' + par + r'\.?', text, re.I)
    if not match:
        return ''
    return 'CL ' + match.group(1).upper()


def valid_venue(value):
    return bool(value and not LATE.search(value) and any(re.fullmatch(p, value, re.I) for p in VENUES))


def _extract_cover(html, ticker, expected_class):
    parser = Tables()
    parser.feed(html)
    results = []
    for table in parser.tables:
        candidates = []
        for header_index, header in enumerate(table):
            if header['nested']:
                continue
            patterns = {'class': r'title\s+of\s+each\s+class(?:\s+of\s+securities)?',
                        'ticker': r'trading\s+symbols?(?:\s*\(s\))?',
                        'venue': r'name\s+of\s+(?:each\s+)?exchange\s+on\s+which\s+registered'}
            hits = {key: [i for i, cell in enumerate(header['cells']) if re.fullmatch(pattern, cell.strip(' :'), re.I)]
                    for key, pattern in patterns.items()}
            if any(len(value) != 1 for value in hits.values()):
                continue
            positions = {key: value[0] for key, value in hits.items()}
            if len(set(positions.values())) != 3:
                continue
            candidates.append((header_index, positions))
        if len(candidates) != 1:
            continue
        header_index, positions = candidates[0]
        for index in range(header_index + 1, len(table)):
            row = table[index]
            cells = row['cells']
            if row['nested'] or max(positions.values()) >= len(cells) or cells[positions['ticker']].strip(' *') != ticker:
                continue
            observed = class_label(cells[positions['class']])
            expected = 'COM' if expected_class == 'COM NEW' else expected_class
            if not observed or observed != expected:
                continue
            venue = cells[positions['venue']].strip()
            if not valid_venue(venue):
                continue
            venues = [venue]
            for after in table[index + 1:]:
                other = after['cells']
                if (after['nested'] or len(other) != len(cells)
                        or any(cell for j, cell in enumerate(other) if j != positions['venue'])
                        or not valid_venue(other[positions['venue']])):
                    break
                venues.append(other[positions['venue']].strip())
            results.append({'ticker': ticker, 'observed_class': observed,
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
    valid = head + '<tr><td></td><td></td><td>Nasdaq Global Select Market</td></tr><tr><td></td><td></td><td>Chicago Stock Exchange</td></tr>'
    if _extract_cover(template.format(valid), 'VZ', 'COM')['registered_exchanges'] != 'New York Stock Exchange;Nasdaq Global Select Market;Chicago Stock Exchange':
        raise AssertionError('пропущены биржи')
    other = head + '<tr><td>Depositary Shares</td><td>OTHER</td><td>Nasdaq Global Select Market</td></tr>'
    if _extract_cover(template.format(other), 'VZ', 'COM')['registered_exchanges'] != 'New York Stock Exchange':
        raise AssertionError('присоединена соседняя бумага')
    arca = head.replace('New York Stock Exchange', 'NYSE Arca')
    if _extract_cover(template.format(arca), 'VZ', 'COM')['registered_exchanges'] != 'NYSE Arca':
        raise AssertionError('NYSE Arca сведена к NYSE')
    bad = [head.replace('Common Stock', x) for x in ('Class A and B Common Stock', 'Class A-1 Common Stock',
                                                       'Class AA Common Stock', 'Preferred Stock', 'Common Stock 20220102')]
    bad += [head.replace('<td>VZ</td>', '<td><table><tr><td>VZ</td></tr></table></td>'),
            head.replace('New York Stock Exchange', 'Application to Nasdaq pending; not registered'),
            '<tr><td>VZ</td><td>OTHER</td><td>Common Stock NYSE</td></tr>']
    for row in bad:
        try:
            _extract_cover(template.format(row), 'VZ', 'COM')
        except ValueError:
            continue
        raise AssertionError('принята подмена титула')
    duplicate = template.replace('<th>Trading Symbol(s)</th>', '<th>Trading Symbol(s)</th><th>Trading Symbol(s)</th>')
    try:
        _extract_cover(duplicate.format(head), 'VZ', 'COM')
    except ValueError:
        pass
    else:
        raise AssertionError('принят неоднозначный заголовок')
    for label in ('Class A or B Common Stock', 'Class A 1 Common Stock', 'Classes A and B Common Stock'):
        if class_label(label):
            raise AssertionError('принят составной класс')
    for bad_header in [template.replace('Trading Symbol(s)', 'Not the trading symbol'),
                       template.replace('{}</table>', '<tr><th>Title of each class</th><th>Name of each exchange on which registered</th><th>Trading Symbol(s)</th></tr>{}</table>')]:
        try:
            _extract_cover(bad_header.format(head), 'VZ', 'COM')
        except ValueError:
            continue
        raise AssertionError('принят ложный или повторный заголовок')
    print('PASS: классы, вложенность, заголовок, регистрация и продолжения')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--selftest', action='store_true')
    args = parser.parse_args()
    if not args.selftest:
        parser.error('укажите --selftest')
    synthetic_test()


if __name__ == '__main__':
    main()
