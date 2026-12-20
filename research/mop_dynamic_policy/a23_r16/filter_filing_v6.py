"""Только синтетическая проверка узкой грамматики титула SEC.

Нет доступа к источникам и нет привязки реальных байтов к очереди. Неподдержанную
разметку следует считать UNKNOWN, а не исправлять эвристиками.
"""

import argparse
import re
from html.parser import HTMLParser

ASCII_CI = re.I | re.ASCII
LATE = re.compile(r'(?<!\d)(?:20(?:2[2-9]|[3-9]\d)(?:\d{4})?|(?:0?[1-9]|1[0-2])[/.-](?:0?[1-9]|[12]\d|3[01])[/.-](?:2[2-9]|[3-9]\d))(?!\d)', re.ASCII)
PREFERRED = re.compile(r'\b(?:preferred|bond|notes?|warrants?|debt|depositary)\b', ASCII_CI)
VENUES = [r'(?:the\s+)?new york stock exchange(?:,?\s*(?:inc\.?|llc))?',
          r'nyse(?:\s+arca)?(?:,?\s*(?:inc\.?|llc))?',
          r'(?:the\s+)?nasdaq(?:\s+global\s+select\s+market|\s+stock\s+market)?(?:,?\s*llc)?',
          r'(?:the\s+)?chicago stock exchange(?:,?\s*(?:inc\.?|llc))?']
SECTION = re.compile(r'securities\s+registered\s+pursuant\s+to\s+section\s+12\s*\(\s*b\s*\)\s+of\s+the\s+act\s*[:.]?', ASCII_CI)
HEADERS = {'class': r'title\s+of\s+each\s+class(?:\s+of\s+securities)?',
           'ticker': r'trading\s+symbols?(?:\s*\(s\))?',
           'venue': r'name\s+of\s+(?:each\s+)?exchange\s+on\s+which\s+registered'}
BLOCKS = {'p', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6'}
INLINE = {'span', 'b', 'strong', 'i', 'em', 'u', 'small', 'big', 'sup', 'sub'}
BLOCK_CONTENT = BLOCKS | {'section', 'div', 'table'}
ALLOWED = {'html', 'body', 'section', 'div', 'p', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6',
           'span', 'table', 'thead', 'tbody', 'tr', 'td', 'th', 'b', 'strong',
           'i', 'em', 'u', 'small', 'big', 'sup', 'sub', 'br'}


def compact(parts):
    return ' '.join(' '.join(parts).split())


class StrictTables(HTMLParser):
    """Принимает только полную, не стилизованную и не объединенную разметку."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.paragraph = None
        self.pending_section = False
        self.pending_owner = None
        self.section_count = 0
        self.tables = []
        self.table = None
        self.row = None
        self.cell = None
        self.cell_tag = None
        self.mode = None
        self.body_seen = False
        self.html_closed = False
        self.containers = []
        self.container_serial = 0
        self.row_group = None

    def handle_decl(self, decl):
        raise ValueError('объявления документа не поддерживаются')

    def unknown_decl(self, data):
        raise ValueError('неизвестное объявление')

    def handle_pi(self, data):
        raise ValueError('инструкции обработки не поддерживаются')

    def handle_startendtag(self, tag, attrs):
        if tag != 'br' or attrs:
            raise ValueError('неподдерживаемая пустая конструкция')
        self.handle_starttag(tag, attrs)

    def handle_starttag(self, tag, attrs):
        if tag not in ALLOWED or attrs:
            raise ValueError('атрибуты, стили и неподдерживаемые теги запрещены')
        if self.table is not None and self.cell is None and tag not in ('thead', 'tbody', 'tr', 'td', 'th'):
            raise ValueError('элемент вне ячейки таблицы')
        if tag in BLOCK_CONTENT and any(parent in INLINE or parent in BLOCKS for parent in self.stack):
            raise ValueError('блочный элемент внутри строчной или текстовой обертки')
        if tag == 'br':
            if self.mode == 'document' and 'body' not in self.stack:
                raise ValueError('разметка вне body')
            self.handle_data(' ')
            return
        parent = self.stack[-1] if self.stack else ''
        if self.mode is None:
            self.mode = 'document' if tag == 'html' else 'fragment'
        if self.mode == 'fragment' and tag in ('html', 'body'):
            raise ValueError('смешение фрагмента и документа')
        if self.mode == 'document':
            if self.html_closed:
                raise ValueError('разметка после документа')
            if tag == 'html' and (self.stack or self.body_seen):
                raise ValueError('повторный корень')
            if tag == 'body':
                if parent != 'html' or self.body_seen:
                    raise ValueError('неоднозначная область body')
                self.body_seen = True
            elif tag != 'html' and 'body' not in self.stack:
                raise ValueError('разметка вне body')
        if tag in ('body', 'section', 'div'):
            self.container_serial += 1
            self.containers.append((tag, self.container_serial))
        if tag == 'table':
            if self.table is not None or self.paragraph is not None:
                raise ValueError('вложенная таблица')
            owner = self.containers[-1][1] if self.containers else None
            self.table = {'scoped': self.pending_section and self.pending_owner == owner,
                          'rows': [], 'row_groups': [], 'group_serial': 0, 'active_group': None}
            self.pending_section = False
            self.pending_owner = None
        elif tag in ('thead', 'tbody'):
            if self.table is None or parent != 'table' or self.table['active_group'] is not None:
                raise ValueError('неправильная область таблицы')
            self.table['group_serial'] += 1
            self.table['active_group'] = (tag, self.table['group_serial'])
        elif tag == 'tr':
            if self.table is None or self.row is not None or parent not in ('table', 'thead', 'tbody'):
                raise ValueError('неправильная строка таблицы')
            self.row = []
            self.row_group = ('table', 0) if parent == 'table' else self.table['active_group']
            if self.row_group is None:
                raise ValueError('неизвестная группа строки')
        elif tag in ('td', 'th'):
            if self.row is None or self.cell is not None or parent != 'tr':
                raise ValueError('неправильная ячейка')
            self.cell = []
            self.cell_tag = tag
        elif tag in BLOCKS and self.table is None:
            if self.paragraph is not None:
                raise ValueError('вложенный заголовок')
            self.paragraph = []
        self.stack.append(tag)

    def handle_data(self, text):
        if self.mode is None and text.strip():
            self.mode = 'fragment'
        if self.mode == 'document' and text.strip() and 'body' not in self.stack:
            raise ValueError('текст вне body')
        if self.table is not None:
            if self.cell is not None:
                self.cell.append(text)
            elif text.strip():
                raise ValueError('текст вне ячейки')
        else:
            if self.paragraph is not None:
                self.paragraph.append(text)
            if text.strip():
                self.pending_section = False
                self.pending_owner = None

    def handle_endtag(self, tag):
        if tag == 'br' or not self.stack or self.stack[-1] != tag:
            raise ValueError('неполная или неоднозначная разметка')
        if tag in ('td', 'th'):
            if self.cell is None or self.cell_tag != tag:
                raise ValueError('ячейка уже закрыта')
            self.row.append((tag, compact(self.cell)))
            self.cell = None
            self.cell_tag = None
        elif tag == 'tr':
            if self.row is None or self.cell is not None:
                raise ValueError('неполная строка')
            self.table['rows'].append(self.row)
            self.table['row_groups'].append(self.row_group)
            self.row = None
            self.row_group = None
        elif tag in ('thead', 'tbody'):
            if self.table is None or self.table['active_group'] is None or self.table['active_group'][0] != tag:
                raise ValueError('неполная группа таблицы')
            self.table['active_group'] = None
        elif tag == 'table':
            if self.row is not None or self.cell is not None or self.table['active_group'] is not None:
                raise ValueError('неполная таблица')
            self.tables.append(self.table)
            self.table = None
        elif tag in BLOCKS and self.table is None:
            if self.paragraph is None:
                raise ValueError('неполный заголовок')
            text = compact(self.paragraph)
            self.paragraph = None
            if SECTION.fullmatch(text):
                self.section_count += 1
                self.pending_section = True
                self.pending_owner = self.containers[-1][1] if self.containers else None
            elif text:
                self.pending_section = False
                self.pending_owner = None
        elif tag == 'html':
            self.html_closed = True
        if tag in ('body', 'section', 'div'):
            if not self.containers or self.containers[-1][0] != tag:
                raise ValueError('неоднозначная область заголовка')
            self.containers.pop()
        self.stack.pop()

    def finish(self):
        self.close()
        if (self.stack or self.table is not None or self.row is not None or self.cell is not None
                or self.paragraph is not None or (self.mode == 'document' and not (self.body_seen and self.html_closed))):
            raise ValueError('документ обрывается до закрытия разметки')
        scoped = [table for table in self.tables if table['scoped']]
        if self.section_count != 1 or len(scoped) != 1:
            raise ValueError('нет единственного раздела Section 12(b) с соседней таблицей')
        return scoped[0]


def class_label(text):
    text = ' '.join(text.split())
    if PREFERRED.search(text) or LATE.search(text):
        return ''
    amount = r'\$(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)'
    value = (r'(?:' + amount + r'\s+par\s+value|par\s+value(?:\s+of)?\s*' + amount +
             r'|no\s+par\s+value|without\s+par\s+value)(?:\s+per\s+share)?')
    par = r'(?:\s*[,;]?\s*(?:\(\s*' + value + r'\s*\)|' + value + r'))?'
    match = re.fullmatch(r'(?:class\s+([A-Z])\s+)?common\s+(?:stock|shares?)' + par + r'\.?', text, ASCII_CI)
    if match:
        return 'CL ' + match.group(1).upper() if match.group(1) else 'COM'
    match = re.fullmatch(r'common\s+(?:stock|shares?)\s*,\s*class\s+([A-Z])' + par + r'\.?', text, ASCII_CI)
    return 'CL ' + match.group(1).upper() if match else ''


def valid_venue(value):
    return bool(value and not LATE.search(value) and any(re.fullmatch(p, value, ASCII_CI) for p in VENUES))


def venue_identity(value):
    if not valid_venue(value):
        raise ValueError('площадка не распознана')
    if re.fullmatch(VENUES[1], value, ASCII_CI):
        return 'NYSE_ARCA' if re.search(r'\barca\b', value, ASCII_CI) else 'NYSE'
    if re.fullmatch(VENUES[0], value, ASCII_CI):
        return 'NYSE'
    if re.fullmatch(VENUES[2], value, ASCII_CI):
        return 'NASDAQ'
    if re.fullmatch(VENUES[3], value, ASCII_CI):
        return 'CHICAGO'
    raise ValueError('неоднозначная площадка')


def validate_comments(html):
    opened = False
    for item in re.finditer(r'<!--|-->', html):
        if item.group() == '<!--':
            if opened:
                raise ValueError('вложенный комментарий')
            opened = True
        else:
            if not opened:
                raise ValueError('закрытие неоткрытого комментария')
            opened = False
    if opened:
        raise ValueError('незакрытый комментарий')


def _extract_cover(html, ticker, expected_class):
    if not isinstance(html, str) or not isinstance(ticker, str) or not re.fullmatch(r'[A-Z][A-Z0-9.-]{0,9}', ticker):
        raise ValueError('неверный синтетический ввод')
    if not isinstance(expected_class, str) or (expected_class != 'COM' and not re.fullmatch(r'CL [A-Z]', expected_class)):
        raise ValueError('класс требует отдельного доказательства')
    validate_comments(html)
    parser = StrictTables()
    parser.feed(html)
    table = parser.finish()
    tagged_rows = table['rows']
    if not tagged_rows or any(len(row) != 3 for row in tagged_rows):
        raise ValueError('неполная строка или сдвиг ячеек')
    data_groups = set(table['row_groups'][1:])
    if len(data_groups) != 1 or next(iter(data_groups))[0] == 'thead':
        raise ValueError('данные распределены между группами таблицы')
    if any(tag == 'th' for row in tagged_rows[1:] for tag, _ in row):
        raise ValueError('повторный заголовок таблицы')
    rows = [[text for _, text in row] for row in tagged_rows]
    header_fragment = re.compile(r'title\s+of\s+(?:each|the)\s+class|trading\s+symbols?|exchange\s+on\s+which', ASCII_CI)
    if any(header_fragment.search(cell) for row in rows[1:] for cell in row):
        raise ValueError('повторный или отрицательный заголовок')
    headers = []
    for i, row in enumerate(rows):
        hits = {key: [j for j, cell in enumerate(row) if re.fullmatch(pattern, cell.strip(' :'), ASCII_CI)]
                for key, pattern in HEADERS.items()}
        if all(len(value) == 1 for value in hits.values()):
            positions = {key: value[0] for key, value in hits.items()}
            if len(set(positions.values())) == 3:
                headers.append((i, positions))
    if len(headers) != 1 or headers[0][0] != 0:
        raise ValueError('нет единственного заголовка таблицы')
    header_index, positions = headers[0]
    for row in rows[header_index + 1:]:
        symbol = row[positions['ticker']]
        if symbol and not re.fullmatch(r'[A-Z][A-Z0-9.-]{0,9}', symbol, re.ASCII):
            raise ValueError('неоднозначный тикер в целевой колонке')
    matches = [i for i in range(header_index + 1, len(rows)) if rows[i][positions['ticker']] == ticker]
    if len(matches) != 1:
        raise ValueError('нет единственного вхождения целевого тикера')
    i = matches[0]
    cells = rows[i]
    observed = class_label(cells[positions['class']])
    venue = cells[positions['venue']].strip()
    if observed != expected_class or not valid_venue(venue):
        raise ValueError('класс или площадка не определены')
    venues = [venue]
    venue_ids = {venue_identity(venue)}
    for other in rows[i + 1:]:
        name = other[positions['class']]
        symbol = other[positions['ticker']]
        other_venue = other[positions['venue']].strip()
        if name and symbol:
            break
        if name or symbol or not valid_venue(other_venue):
            raise ValueError('неоднозначное продолжение строки')
        other_id = venue_identity(other_venue)
        if other_id in venue_ids:
            raise ValueError('биржа повторяется в продолжении строки')
        venue_ids.add(other_id)
        venues.append(other_venue)
    return {'ticker': ticker, 'observed_class': observed,
            'registered_exchanges': ';'.join(venues),
            'class_compatibility': 'name_compatible_not_direct_cusip_proof'}


def synthetic_test():
    section = '<p>Securities registered pursuant to Section 12(b) of the Act:</p>'
    template = section + '''<table><tr><th>Title of each class</th><th>Trading Symbol(s)</th>
    <th>Name of each exchange on which registered</th></tr>{}</table>'''
    head = '<tr><td>Common Stock</td><td>VZ</td><td>New York Stock Exchange</td></tr>'
    valid = head + '<tr><td></td><td></td><td>Nasdaq Global Select Market</td></tr><tr><td></td><td></td><td>Chicago Stock Exchange</td></tr>'
    result = _extract_cover(template.format(valid), 'VZ', 'COM')
    assert result['registered_exchanges'] == 'New York Stock Exchange;Nasdaq Global Select Market;Chicago Stock Exchange'
    other = head + '<tr><td>Depositary Shares</td><td>OTHER</td><td>Nasdaq Global Select Market</td></tr>'
    assert _extract_cover(template.format(other), 'VZ', 'COM')['registered_exchanges'] == 'New York Stock Exchange'
    assert _extract_cover(template.format(head.replace('New York Stock Exchange', 'NYSE Arca')), 'VZ', 'COM')['registered_exchanges'] == 'NYSE Arca'
    assert _extract_cover(template.format(head.replace('Common Stock', 'Common Stock, par value $.01')), 'VZ', 'COM')['observed_class'] == 'COM'
    assert _extract_cover(template.format(head.replace('Common Stock', 'Class A Common Stock')), 'VZ', 'CL A')['observed_class'] == 'CL A'
    assert _extract_cover(template.format(head.replace('Common Stock', '<p>Common Stock</p>')), 'VZ', 'COM')['observed_class'] == 'COM'
    assert _extract_cover(template.format(head + '<tr><td></td><td></td><td>NYSE Arca</td></tr>'), 'VZ', 'COM')['registered_exchanges'] == 'New York Stock Exchange;NYSE Arca'
    assert _extract_cover('<html><body>' + template.format(head) + '</body></html>', 'VZ', 'COM')['observed_class'] == 'COM'
    assert _extract_cover('<section>' + template.format(head) + '</section>', 'VZ', 'COM')['observed_class'] == 'COM'
    grouped = template.replace('<table><tr>', '<table><thead><tr>').replace('</tr>{}</table>', '</tr></thead><tbody>{}</tbody></table>')
    assert _extract_cover(grouped.format(head), 'VZ', 'COM')['observed_class'] == 'COM'
    bad = [head.replace('Common Stock', x) for x in ('Class A and B Common Stock', 'Class A or B Common Stock',
            'Class A-1 Common Stock', 'Class A 1 Common Stock', 'Class AA Common Stock',
            'Classes A and B Common Stock', 'Preferred Stock', 'Common Stock 20220102', 'Class B Common Stock',
            'Common Stock, ($.01 par value', 'Common Stock, $.01 par value)')]
    bad += [head.replace('<td>VZ</td>', '<td><table><tr><td>VZ</td></tr></table></td>'),
            head.replace('New York Stock Exchange', 'Application to Nasdaq pending; not registered'),
            '<tr><td>VZ</td><td>OTHER</td><td>Common Stock NYSE</td></tr>',
            head.replace('<td>VZ</td>', '<td colspan="2">VZ</td>'),
            head.replace('<td>VZ</td>', '<td rowspan="2">VZ</td>'),
            head.replace('<td>VZ</td>', '<td><span style="display:none">VZ</span></td>'),
            head.replace('<td>VZ</td>', '<td aria-hidden="true">VZ</td>'),
            head.replace('<td>VZ</td>', '<td class="hidden">VZ</td>'),
            head.replace('<td>VZ</td>', '<td hidden>VZ</td>'),
            head.replace('<td>VZ</td>', '<td>VZ</td><td></td>'),
            head + '<tr><td></td><td></td><td>Not an exchange</td></tr>',
            head + head.replace('Common Stock', 'Class A Common Stock'),
            head.replace('Common Stock', 'Class A Common Stock') + head,
            head + head.replace('New York Stock Exchange', 'Unrecognized Exchange'),
            head + head.replace('<td>VZ</td>', '<td>vz</td>'),
            head.replace('Common Stock', 'Common ſtock'),
            head.replace('New York Stock Exchange', 'NYſE'),
            head.replace('New York Stock Exchange', 'NYSE Arca') + '<tr><td></td><td></td><td>NYSE Arca</td></tr>',
            head.replace('New York Stock Exchange', 'NYSE') + '<tr><td></td><td></td><td>New York Stock Exchange</td></tr>',
            head.replace('New York Stock Exchange', 'Nasdaq Stock Market') + '<tr><td></td><td></td><td>Nasdaq Global Select Market</td></tr>']
    for row in bad:
        try:
            _extract_cover(template.format(row), 'VZ', 'COM')
        except ValueError:
            continue
        raise AssertionError('принята подмена титула')
    invalid_documents = [
        template.replace(section, ''),
        template.replace(section, '<!-- ' + section + ' -->'),
        template.replace(section, '<p>Not Securities registered pursuant to Section 12(b) of the Act:</p>'),
        template.replace('Section 12(b)', 'Section 12(g)'),
        template.replace(section, section + '<p>Securities registered pursuant to Section 12(g) of the Act:</p>'),
        template.replace(section, section + '<p>Other intervening text</p>'),
        template.replace(section, section + section),
        template.replace(section, '<section>' + section + '</section><section>').replace('</table>', '</table></section>'),
        template.replace(section, '<div>' + section + '</div><div>').replace('</table>', '</table></div>'),
        template.replace(section, '<span>' + section + '</span>'),
        template.replace(section, section + '<span>').replace('</table>', '</table></span>'),
        template.replace(section, '<p><div>Securities registered pursuant to Section 12(b) of the Act:</div></p>'),
        template.replace('<table>', '<table><div></div>'),
        template.replace('<table>', '<table><br>'),
        template.replace('Securities registered', 'ſecurities registered'),
        template.replace('Trading Symbol(s)', 'Trading ſymbol(s)'),
        grouped.replace('</tbody></table>', '</tbody><tfoot><tr><td></td><td></td><td>Nasdaq Global Select Market</td></tr></tfoot></table>'),
        grouped.replace('</tbody></table>', '</tbody><tbody><tr><td></td><td></td><td>Nasdaq Global Select Market</td></tr></tbody></table>'),
        template.replace(section, '<div style="display:none">' + section + '</div>'),
        '<style>.hidden{display:none}</style>' + template,
        '<script>' + section + '</script>' + template.replace(section, ''),
        '<head>' + template + '</head>',
        '<html><body>' + section + '</body>' + template.replace(section, '') + '</html>',
        template.replace('<th>Trading Symbol(s)</th>', '<th>Trading Symbol(s)</th><th>Trading Symbol(s)</th>'),
        template.replace('{}</table>', '<tr><th>Title of each class</th><th>Name of each exchange on which registered</th><th>Trading Symbol(s)</th></tr>{}</table>'),
        template.replace('{}</table>', '<tr><td>Not Title of each class</td><td>Not Trading Symbol(s)</td><td>Not Name of each exchange on which registered</td></tr>{}</table>'),
        template.replace('Trading Symbol(s)', 'Not the trading symbol'),
        template.replace('</table>', ''),
        template.format(head) + template.format(head),
        template + '<!--',
        '<html><body>' + template + '</body></html><br>',
    ]
    for document in invalid_documents:
        try:
            _extract_cover(document.replace('{}', head), 'VZ', 'COM')
        except ValueError:
            continue
        raise AssertionError('принят неверный контекст или неоднозначная таблица')
    try:
        _extract_cover(template.format(head), 'VZ', 'COM NEW')
    except ValueError:
        pass
    else:
        raise AssertionError('COM NEW отождествлен с COM')
    print('PASS: область 12(b), тикер, группы, HTML, повтор биржи, ASCII и классы')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--selftest', action='store_true')
    args = parser.parse_args()
    if not args.selftest:
        parser.error('укажите --selftest')
    synthetic_test()


if __name__ == '__main__':
    main()
