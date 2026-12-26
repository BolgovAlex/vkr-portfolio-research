"""Состав книг для ценовых условий и возможных остатков"""

from collections import Counter, defaultdict
from typing import NamedTuple

from source import (ACCOUNTS, CONDITIONS, K_FIELDS, LIMITS, MODELS, PREFLIGHT, SIGNAL, TICKETS, integer,
                    require, sha256_text, signal_price_cents)


class Ticket(NamedTuple):
    held: int
    change: int
    mark: int | None


class Dependency(NamedTuple):
    order_books: set[str]
    held_books: set[str]

    @property
    def required_books(self):
        return self.order_books | self.held_books


def book_versions(rows, kit):
    books = {}
    sizes = {'H': (20, 13), 'B': (19, 14), 'M': (20, 14)}
    for row in rows:
        model = row['model']
        key = {'model': model, 'signal': row['signal']}
        require(model in MODELS and model not in books and row['signal'] == SIGNAL, 'invalid or duplicate preflight key', key)
        require((row['transition'], row['submission'], row['price_reads']) == ('STOP', 'STOP', '0'),
                'preflight is outside the closed price boundary', key)
        require(all(sha256_text(row[k]) for k in K_FIELDS[2:]) and row['account_sha256'] == kit.get(ACCOUNTS[model]),
                'preflight version differs from the HQ kit', key)
        require(tuple(integer(row[k], key) for k in ('rows', 'nonzero')) == sizes[model], 'preflight coverage differs', key)
        books[model] = {k: row[k] for k in K_FIELDS}
    require(set(books) == set(MODELS), 'incomplete preflight coverage', {'path': PREFLIGHT})
    return books


def ticket_positions(rows, books):
    positions, marks = {}, {}
    for row in rows:
        model, signal, sid = (row[k] for k in ('model', 'signal', 'security_id'))
        key = {'model': model, 'signal': signal, 'security_id': sid}
        identity = (model, signal, sid)
        require(signal == SIGNAL, 'ticket is outside the closed price boundary', key)
        require(model in books and sid and sid == sid.strip() and identity not in positions, 'invalid or duplicate ticket key', key)
        require({k: row[k] for k in K_FIELDS} == books[model] and row['submission'] == 'STOP',
                'ticket version or submission differs from preflight', key)
        require(row['active'] in ('True', 'False'), 'invalid ticket active flag', key)
        held, target, change = (integer(row[k], key) for k in ('held', 'target', 'change'))
        require(min(held, target, held + change) >= 0 and (row['active'] == 'True' or held + change == 0),
                'short position or inactive remainder', key)
        desired = target - held
        require((0 <= change <= desired) if desired > 0 else change == desired, 'ticket change differs from the confirmed package', key)
        mark = None
        if held > 0 or change != 0:
            mark = signal_price_cents(row.get('mark_usd'), key)
            require(marks.setdefault(sid, mark) == mark, 'conflicting signal prices across books', key)
        positions[identity] = Ticket(held, change, mark)
    return positions


def dependencies(positions):
    result = {}
    for (model, _, sid), ticket in positions.items():
        if ticket.change == 0 and ticket.held == 0:
            continue
        group = result.setdefault(sid, Dependency(set(), set()))
        if ticket.change:
            group.order_books.add(model)
        if ticket.held:
            group.held_books.add(model)
    return result


def validate_limits(rows, positions, books):
    expected = {key for key, ticket in positions.items() if ticket.change}
    checked = set()
    terms = defaultdict(set)
    for row in rows:
        model, signal, sid = (row[k] for k in ('model', 'signal', 'security_id'))
        identity = (model, signal, sid)
        key = {'model': model, 'signal': signal, 'security_id': sid}
        require(signal == SIGNAL, 'limit is outside the closed price boundary', key)
        require(identity in expected and identity not in checked, 'invalid or duplicate R43 limit key', key)
        require({k: row[k] for k in K_FIELDS} == books[model] and
                (row['actual_depth'], row['actual_execution']) == ('UNKNOWN', 'UNKNOWN'), 'R43 limit version or status differs', key)
        ticket = positions[identity]
        mark = signal_price_cents(row['mark_usd'], key)
        require(mark == ticket.mark, 'R43 mark differs from the ticket', key)
        side = 'BUY' if ticket.change > 0 else 'SELL'
        limit = (105 * mark) // 100 if side == 'BUY' else (95 * mark + 99) // 100
        require(row['trade_side'] == side and integer(row['quantity'], key) == abs(ticket.change) and
                signal_price_cents(row['limit_usd'], key) == limit, 'R43 direction, quantity or limit differs', key)
        checked.add(identity)
        terms[sid].add((side, mark, limit))
    require(checked == expected, 'incomplete R43 limit coverage', {'path': LIMITS})
    return terms


def book_set(value, key):
    if value == 'NONE':
        return set()
    books = value.split('|')
    require(len(books) == len(set(books)) and set(books) <= set(MODELS), 'invalid R44 book list', key)
    return set(books)


def verify_conditions(rows, groups, terms):
    seen = set()
    for row in rows:
        sid = row['security_id']
        key = {'security_id': sid}
        require(sid in groups and sid not in seen, 'invalid or duplicate R44 condition key', key)
        require((row['submission'], row['price_reads']) == ('STOP', '0'), 'R44 condition is outside the closed price boundary', key)
        group = groups[sid]
        require(book_set(row['order_books'], key) == group.order_books and
                book_set(row['valuation_or_order_books'], key) == group.required_books, 'R44 price dependencies differ', key)
        if group.order_books:
            expected = (row['trade_side'], integer(row['mark_cents'], key), integer(row['limit_cents'], key))
            require(terms.get(sid) == {expected}, 'R44 price condition differs from R43', key)
        seen.add(sid)
    require(seen == set(groups), 'incomplete R44 condition coverage', {'path': CONDITIONS})


def sorted_books(books):
    return '|'.join(sorted(books)) or 'NONE'


def request_rows(groups):
    return [{'security_id': sid, 'signal': SIGNAL, 'order_books': sorted_books(group.order_books),
             'held_books': sorted_books(group.held_books), 'required_books': sorted_books(group.required_books),
             'source_status': 'NOT_REQUESTED', 'price_reads': '0'}
            for sid, group in sorted(groups.items())]


def evaluate(preflight, tickets, limits, conditions, kit):
    books = book_versions(preflight, kit)
    positions = ticket_positions(tickets, books)
    require(Counter(key[0] for key in positions) == {'H': 20, 'B': 19, 'M': 20}, 'incomplete ticket coverage', {'path': TICKETS})
    require(Counter(k[0] for k, ticket in positions.items() if ticket.change) == {'H': 13, 'B': 14, 'M': 14},
            'incomplete nonzero coverage', {'path': TICKETS})
    groups = dependencies(positions)
    terms = validate_limits(limits, positions, books)
    verify_conditions(conditions, groups, terms)
    counts = {m: {'order_issues': sum(m in g.order_books for g in groups.values()),
                  'held_issues': sum(m in g.held_books for g in groups.values()),
                  'required_issues': sum(m in g.required_books for g in groups.values()),
                  'held_without_order': sum(m in (g.held_books - g.order_books) for g in groups.values())}
              for m in MODELS}
    return request_rows(groups), counts
