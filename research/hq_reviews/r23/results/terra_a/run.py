#!/usr/bin/env python3
"""Independent R23 Terra A raw LOBSTER admission audit, standard library only."""
import csv
import hashlib
import itertools
import json
import sys
import tempfile
from fractions import Fraction
from pathlib import Path
from zipfile import ZipFile

PS = 10**12
NS = 10**9
EMPTY = 9_999_999_999
SIGNALS = tuple(range(10 * 3600, 15 * 3600 + 31 * 60, 30 * 60))
DELAYS = (0, 100, 1000)
SIZES = (100, 500, 2000, 10000)
OFFSETS = (0, 10, 100)
SOURCES = {
    'AMZN': (4814504, '5cff62a609b27aef82285382ad646c4c2facc0a692a60bedda633de64c4aa54f', 269748,
             'd5f4af6eba601552796333fec323b794c62fe68dd6d90cd736972bf3ed6ce936', 'a32324d87094f64f41d9dfc62603a3e3309d31a8d48a773187e2816f8cff3323'),
    'INTC': (8266754, '327121717467df0050654ba8a76e490d4dfe5a454a166294ace59b7e0877dff6', 624040,
             'd0502bffb5128ff03c4b5964a3f19c8e5c814572866ac32a73284062f30694c7', '27fc72bc525142bf7553b46cb041699f421a9d5008d9c8191e017f3ba1ed41a6'),
    'MSFT': (8956947, '0825e00ec83cb8ac8b53fd1efb7f2138b7848659e625c49621ebd9b55757be4c', 668765,
             'e60d90e833665604690085307513fa4447e80032aea54d96337ba31d7144271b', '14adbc4178f3fe8cab14c001b6353b3b210ba84251435c0b1da31ff9eefdf531'),
}

class Stop(Exception):
    pass

def require(condition, reason):
    if not condition:
        raise Stop(reason)

def sha_file(path):
    h = hashlib.sha256()
    with path.open('rb') as src:
        for chunk in iter(lambda: src.read(1048576), b''):
            h.update(chunk)
    return h.hexdigest()

def parse_time(raw):
    parts = raw.split(b'.')
    require(len(parts) <= 2 and parts[0].isdigit(), 'bad message time')
    frac = parts[1] if len(parts) == 2 else b''
    require(len(frac) <= 12 and (not frac or frac.isdigit()), 'bad message time precision')
    return int(parts[0]) * PS + (int(frac.ljust(12, b'0')) if frac else 0)

def parse_message(line):
    fields = line.rstrip(b'\r\n').split(b',')
    require(len(fields) == 6, 'message field count')
    try:
        values = [int(x) for x in fields[1:]]
    except ValueError:
        raise Stop('message integer field') from None
    t = parse_time(fields[0])
    kind, order_id, size, price, direction = values
    require(1 <= kind <= 7 and size >= 0 and direction in (-1, 0, 1), 'message units/type')
    if kind == 7:
        require(price in (-1, 0, 1), 'unknown halt state')
    return t, kind, price

def parse_book(line):
    parts = line.rstrip(b'\r\n').split(b',')
    require(len(parts) == 40, 'book field count')
    try:
        values = [int(x) for x in parts]
    except ValueError:
        raise Stop('book integer field') from None
    sides = []
    for pos, sign in ((0, 1), (2, -1)):
        result, sentinel = [], False
        for i in range(pos, 40, 4):
            price, size = values[i:i + 2]
            if price == sign * EMPTY and size == 0:
                sentinel = True
            else:
                require(not sentinel and 0 < price < EMPTY and size > 0, 'book units/empty tail')
                require(not result or sign * (price - result[-1][0]) > 0, 'book side ordering')
                result.append([price, size])
        sides.append(result)
    return sides

def pair_hash(message, book):
    return hashlib.sha256(message + b'\x00' + book).hexdigest()

def build_snapshot(symbol, bound, previous):
    result = dict(symbol=symbol, bound_ns=bound, row=None, time_ps=None, age_ps=None,
                  asks=[], bids=[], status='UNKNOWN', reason='NO_PREVIOUS')
    if previous is None:
        return result, dict(ask_levels=0, bid_levels=0, pair_sha256='')
    row, timestamp, halted, asks, bids, digest = previous
    require(timestamp < bound * 1000, 'snapshot not before boundary')
    age = bound * 1000 - timestamp
    result.update(row=row, time_ps=timestamp, age_ps=age)
    detail = dict(ask_levels=len(asks), bid_levels=len(bids), pair_sha256=digest)
    if halted:
        result['reason'] = 'HALTED'
    elif age > 60 * PS:
        result['reason'] = 'STALE'
    elif not asks or not bids:
        result['reason'] = 'EMPTY_SIDE'
    elif bids[0][0] >= asks[0][0]:
        result['reason'] = 'LOCKED_OR_CROSSED'
    else:
        result.update(status='OK', reason='', asks=asks, bids=bids)
    return result, detail

def scan_prefix(message_path, book_path, symbol, bound):
    """Consume only the physically written pre-boundary prefix."""
    previous, halted, last_time, n = None, False, -1, 0
    with message_path.open('rb') as m, book_path.open('rb') as b:
        for n, (ml, bl) in enumerate(itertools.zip_longest(m, b), 1):
            require(ml is not None and bl is not None, 'prefix paired length')
            timestamp, kind, price = parse_message(ml)
            require(last_time <= timestamp < bound * 1000, 'prefix ordering/boundary')
            asks, bids = parse_book(bl)
            if kind == 7:
                halted = price != 1
            previous = (n, timestamp, halted, asks, bids, pair_hash(ml, bl))
            last_time = timestamp
    return build_snapshot(symbol, bound, previous)

def inspect_archive(symbol, archive, prefix_dir):
    expected_size, expected_hash, expected_rows, _, _ = SOURCES[symbol]
    require(archive.is_file(), symbol + ' missing ZIP')
    require(archive.stat().st_size == expected_size and sha_file(archive) == expected_hash,
            symbol + ' ZIP size/SHA')
    stem = symbol + '_2012-06-21_34200000_57600000_'
    msgname, bookname = stem + 'message_10.csv', stem + 'orderbook_10.csv'
    bounds = sorted(s * NS + d * 1_000_000 for s in SIGNALS for d in DELAYS)
    prefix_bound = 12 * 3600 * NS
    snapshots, detail = {}, {}
    cursor, previous, halted, last_time, count = 0, None, False, -1, 0
    crossed_prefix, prefix_count = False, 0
    transition_checks, halt_copies = 0, 0
    previous_book, first_time = None, None
    msg_sha, book_sha = hashlib.sha256(), hashlib.sha256()
    prefix_m, prefix_b = prefix_dir / (symbol + '.message'), prefix_dir / (symbol + '.book')
    with ZipFile(archive) as z:
        names = z.namelist()
        require(names.count(msgname) == names.count(bookname) == 1, symbol + ' ZIP members')
        with z.open(msgname) as messages, z.open(bookname) as books, \
             prefix_m.open('wb') as pm, prefix_b.open('wb') as pb:
            for count, (ml, bl) in enumerate(itertools.zip_longest(messages, books), 1):
                require(ml is not None and bl is not None, symbol + ' paired length')
                msg_sha.update(ml)
                book_sha.update(bl)
                timestamp, kind, price = parse_message(ml)
                if first_time is None:
                    first_time = timestamp
                require(timestamp >= last_time, symbol + ' message time order')
                while cursor < len(bounds) and timestamp >= bounds[cursor] * 1000:
                    snap, ext = build_snapshot(symbol, bounds[cursor], previous)
                    snapshots[bounds[cursor]], detail[bounds[cursor]] = snap, ext
                    cursor += 1
                asks, bids = parse_book(bl)
                if previous is not None:
                    if kind == 7:
                        require(bl == previous_book, symbol + ' halt book changed')
                        halt_copies += 1
                    elif kind in (1, 2, 3, 4):
                        fields = ml.rstrip(b'\r\n').split(b',')
                        size, direction = int(fields[3]), int(fields[5])
                        if size > 0 and direction in (-1, 1):
                            old = dict(previous[4] if direction == 1 else previous[3])
                            new = dict(bids if direction == 1 else asks)
                            if price in old and price in new:
                                delta = size if kind == 1 else -size
                                require(new[price] - old[price] == delta, symbol + ' message/book transition')
                                transition_checks += 1
                if timestamp < prefix_bound * 1000:
                    require(not crossed_prefix, symbol + ' prefix time reversal')
                    pm.write(ml)
                    pb.write(bl)
                    prefix_count += 1
                else:
                    crossed_prefix = True
                if kind == 7:
                    halted = price != 1
                previous = (count, timestamp, halted, asks, bids, pair_hash(ml, bl))
                previous_book = bl
                last_time = timestamp
    require(cursor == len(bounds), symbol + ' missing tail beyond last boundary')
    require(first_time is not None and first_time < bounds[0] * 1000, symbol + ' missing early boundary')
    require(count == expected_rows, symbol + ' inventory event count')
    require(crossed_prefix and prefix_count > 0, symbol + ' prefix completeness witness')
    prefix_snap, prefix_detail = scan_prefix(prefix_m, prefix_b, symbol, prefix_bound)
    require(prefix_snap == snapshots[prefix_bound] and prefix_detail == detail[prefix_bound],
            symbol + ' physical prefix mismatch')
    return snapshots, detail, dict(symbol=symbol, archive_sha256=expected_hash, events=count,
        message_sha256=msg_sha.hexdigest(), book_sha256=book_sha.hexdigest(),
        prefix_bound_ns=prefix_bound, prefix_rows=prefix_count, prefix_next_time_ge_bound=True,
        prefix_snapshot_row=prefix_snap['row'], prefix_pair_sha256=prefix_detail['pair_sha256'],
        prefix_message_sha256=sha_file(prefix_m), prefix_book_sha256=sha_file(prefix_b),
        visible_transition_checks=transition_checks, halt_book_copy_checks=halt_copies,
        first_row_before_first_boundary=True, last_row_at_or_after_last_boundary=True, archive_members=names)

def load_prepared(symbol, folder, snapshots):
    _, _, _, snapshot_hash, orders_hash = SOURCES[symbol]
    sp, op = folder / 'snapshots.jsonl', folder / 'orders.csv'
    require(sp.is_file() and op.is_file(), symbol + ' missing prepared files')
    require(sha_file(sp) == snapshot_hash and sha_file(op) == orders_hash,
            symbol + ' prepared SHA')
    with sp.open(encoding='utf-8') as f:
        saved = [json.loads(line) for line in f]
    require(len(saved) == 36 and len({s['bound_ns'] for s in saved}) == 36,
            symbol + ' prepared snapshot keys')
    for snap in saved:
        require(snap['bound_ns'] in snapshots and snap == snapshots[snap['bound_ns']],
                symbol + ' snapshot mismatch')
    with op.open(newline='', encoding='utf-8') as f:
        reader = csv.DictReader(f)
        expected_header = ['case_id','order_id','symbol','signal_ns','arrival_ns','delay_ms',
                           'side','shares','offset_bp','limit_1e4']
        require(reader.fieldnames == expected_header, symbol + ' order schema')
        orders = list(reader)
    require(len(orders) == 864 and len({o['case_id'] for o in orders}) == 864,
            symbol + ' case keys')
    expected = {}
    for sec, side, size, offset, delay in itertools.product(SIGNALS, ('BUY','SELL'), SIZES, OFFSETS, DELAYS):
        oid = f'{symbol}-{sec}-{side}-{size}-{offset}'
        cid = f'{oid}-{delay}'
        sig = snapshots[sec * NS]
        if sig['status'] != 'OK':
            limit = ''
        elif side == 'BUY':
            cents = (sig['asks'][0][0] * (10000 + offset)) // 1_000_000
            limit = str(cents * 100)
        else:
            product = sig['bids'][0][0] * (10000 - offset)
            cents = -(-product // 1_000_000)
            limit = str(cents * 100)
        expected[cid] = dict(case_id=cid, order_id=oid, symbol=symbol, signal_ns=str(sec*NS),
            arrival_ns=str(sec*NS + delay*1_000_000), delay_ms=str(delay), side=side,
            shares=str(size), offset_bp=str(offset), limit_1e4=limit)
    require(set(expected) == {o['case_id'] for o in orders}, symbol + ' grid')
    for order in orders:
        require(order == expected[order['case_id']], symbol + ' order/signal limit')
    require(len({o['order_id'] for o in orders}) == 288, symbol + ' order keys')
    return orders

def case_rows(symbol, orders, snapshots, details):
    rows = []
    for o in orders:
        signal, arrival = int(o['signal_ns']), int(o['arrival_ns'])
        ss, aa = snapshots[signal], snapshots[arrival]
        sd, ad = details[signal], details[arrival]
        reason = ('SIGNAL:' + ss['reason'] if ss['status'] != 'OK' else
                  'ARRIVAL:' + aa['reason'] if aa['status'] != 'OK' else '')
        row = dict(case_id=o['case_id'], order_id=o['order_id'], symbol=symbol,
            delay_ms=o['delay_ms'], signal_bound_ns=signal, arrival_bound_ns=arrival,
            signal_row=ss['row'], arrival_row=aa['row'], signal_age_ps=ss['age_ps'],
            arrival_age_ps=aa['age_ps'], signal_ask_levels=sd['ask_levels'],
            signal_bid_levels=sd['bid_levels'], arrival_ask_levels=ad['ask_levels'],
            arrival_bid_levels=ad['bid_levels'], status='UNKNOWN' if reason else 'OK', reason=reason,
            archive_sha256=SOURCES[symbol][1], signal_pair_sha256=sd['pair_sha256'],
            arrival_pair_sha256=ad['pair_sha256'])
        notional_twice_1e4 = (int(o['shares']) * (ss['asks'][0][0] + ss['bids'][0][0])
                               if ss['status'] == 'OK' else None)
        rows.append((row, notional_twice_1e4))
    return rows

def unavailable_rows(symbol, reason):
    """Keep the fixed denominator when a whole symbol cannot be admitted."""
    rows = []
    for sec, side, size, offset, delay in itertools.product(SIGNALS, ('BUY','SELL'), SIZES, OFFSETS, DELAYS):
        oid = f'{symbol}-{sec}-{side}-{size}-{offset}'
        row = dict(case_id=f'{oid}-{delay}', order_id=oid, symbol=symbol, delay_ms=str(delay),
            signal_bound_ns=sec*NS, arrival_bound_ns=sec*NS+delay*1_000_000,
            signal_row=None, arrival_row=None, signal_age_ps=None, arrival_age_ps=None,
            signal_ask_levels=None, signal_bid_levels=None, arrival_ask_levels=None,
            arrival_bid_levels=None, status='UNKNOWN', reason='SOURCE:' + reason,
            archive_sha256=SOURCES[symbol][1], signal_pair_sha256='', arrival_pair_sha256='')
        rows.append((row, None))
    return rows

def write_csv(path, rows):
    require(bool(rows), 'empty output table')
    with path.open('w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)

def main(input_dir, output_dir, cache_dir):
    output_dir.mkdir(parents=True, exist_ok=True)
    require(not any(output_dir.iterdir()), 'output must be empty')
    all_rows, receipts, errors = [], [], []
    with tempfile.TemporaryDirectory(prefix='r23-prefix-') as tmp:
        for symbol in SOURCES:
            try:
                snapshots, details, receipt = inspect_archive(symbol, cache_dir / (symbol + '.zip'), Path(tmp))
                orders = load_prepared(symbol, input_dir / symbol, snapshots)
                all_rows.extend(case_rows(symbol, orders, snapshots, details))
                receipts.append(receipt)
            except (Stop, OSError, ValueError, KeyError) as error:
                reason = str(error) if isinstance(error, Stop) else 'input or I/O error'
                errors.append(dict(symbol=symbol, type=type(error).__name__, reason=reason))
                all_rows.extend(unavailable_rows(symbol, 'STOP'))
    require(len(all_rows) == 2592 and len({r['case_id'] for r, _ in all_rows}) == 2592,
            'combined case keys')
    summary = []
    for delay in DELAYS:
        group = [(r,n) for r,n in all_rows if int(r['delay_ms']) == delay]
        available = [(r,n) for r,n in group if r['status'] == 'OK']
        known = [n for _,n in group if n is not None]
        missing = len(group) - len(known)
        numerator = sum(n for _,n in available if n is not None)
        denominator = sum(known)
        summary.append(dict(delay_ms=delay, cases=len(group), available=len(available),
            unavailable=len(group)-len(available), coverage_count=str(Fraction(len(available),len(group))),
            known_signal_notional_cases=len(known), unknown_signal_notional_cases=missing,
            available_notional_usd=str(Fraction(numerator, 20000)),
            known_signal_notional_usd=str(Fraction(denominator, 20000)),
            coverage_notional_conditional=str(Fraction(numerator,denominator)) if denominator else 'UNKNOWN'))
    write_csv(output_dir / 'coverage.csv', [r for r,_ in sorted(all_rows, key=lambda x:x[0]['case_id'])])
    write_csv(output_dir / 'summary.csv', summary)
    (output_dir / 'source_receipts.json').write_text(json.dumps(receipts, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    (output_dir / 'stops.json').write_text(json.dumps(errors, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    if errors:
        print('STOP incomplete release:', json.dumps(errors, ensure_ascii=False), file=sys.stderr)
        return False
    print('PASS cases=2592 orders=864 snapshots=108 archives=3 physical_prefixes=3')
    return True

if __name__ == '__main__':
    if len(sys.argv) != 4:
        print('usage: run.py INPUT OUTPUT CACHE', file=sys.stderr)
        sys.exit(2)
    try:
        if not main(*(Path(x).resolve() for x in sys.argv[1:])):
            sys.exit(1)
    except (Stop, OSError, ValueError, KeyError) as error:
        print('STOP', type(error).__name__, str(error) if isinstance(error, Stop) else 'input or I/O error', file=sys.stderr)
        sys.exit(1)
