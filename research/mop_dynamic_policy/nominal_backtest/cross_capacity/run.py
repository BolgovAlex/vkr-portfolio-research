"""Post-trade share caps on saved 2020 fills using Nasdaq Closing Cross volume."""

import argparse
from collections import Counter
import csv
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
import gzip
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZipFile


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
NOMINAL = HERE.parent / 'result.json'
RISK = HERE.parent / 'slippage_sensitivity/result.json'
RANKS = HERE.parents[1] / 'monthly_rank_tape/result.json'
CALENDAR = ROOT / 'data/release_v1/market_inputs/sessions.csv'
MAPPING = ROOT / 'research/stages/s04/close_acceptance/status/daily_volume_matches.csv.gz'
MANIFEST = ROOT / 'research/algorithm_growth/round6/nasdaq_exit_volume/sources.json'
BOOKS = ('historical_standard', 'boosted_standard', 'markowitz_standard')
SCALES = (1, 10, 100)
RHO_DENOMINATORS = (10_000, 1_000, 100)
COVERAGE = (
    'q_positive', 'q_zero', 'outside_q_positive', 'outside_q_zero',
    'no_dated_ticker', 'no_crossstats_row',
)
CROSS_HEADER = ('Date', 'Symbol', 'ListingMarket', 'OpeningCross', 'ClosingCross', 'IntradayCross', '')


@dataclass(frozen=True)
class Order:
    signal_date: str
    quantity: int
    limit: Decimal


def load_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def receipt(path):
    payload = path.read_bytes()
    return {'path': str(path.relative_to(ROOT)), 'bytes': len(payload), 'sha256': sha256(payload).hexdigest()}


def execution_days(source):
    with CALENDAR.open(newline='', encoding='utf-8') as stream:
        sessions = [row['session_date'] for row in csv.DictReader(stream)]
    if sessions != sorted(set(sessions)) or receipt(CALENDAR) not in source['inputs']:
        raise ValueError('Calendar differs from the original model input')
    return dict(zip(sessions, sessions[1:]))


def whole_quantity(raw):
    quantity = Decimal(raw)
    if not quantity or quantity != quantity.to_integral_value():
        raise ValueError(f'Expected a nonzero whole-share quantity, found {raw}')
    return int(quantity)


def model_orders(book, next_day):
    signals = [signal for signal, _, _ in book['submitted']]
    if signals != sorted(book['signals']) or len(signals) != 12:
        raise ValueError('Submitted batches differ from the 12 original signals')
    dates = {next_day[signal] for signal in signals}
    if sorted(day[:7] for day in dates) != [f'2020-{month:02d}' for month in range(1, 13)]:
        raise ValueError('Execution dates differ from the 12 monthly sessions in 2020')
    orders = {}
    for signal, _, lines in book['submitted']:
        for issue, quantity, limit in lines:
            key = next_day[signal], issue
            if key in orders:
                raise ValueError(f'Duplicate submitted order {key}')
            orders[key] = Order(signal, whole_quantity(quantity), Decimal(limit))
    fills = {}
    for day, issue, quantity, price, _ in book['fills']:
        key = day, issue
        if key in fills or key not in orders:
            raise ValueError(f'Duplicate model fill or missing submitted order {key}')
        order = orders[key]
        units, price = whole_quantity(quantity), Decimal(price)
        if (price <= 0 or order.limit <= 0 or units * order.quantity <= 0 or abs(units) > abs(order.quantity)
                or units * (price - order.limit) > 0):
            raise ValueError(f'Model fill violates signed quantity or limit on {key}')
        fills[key] = units
    if (len(orders), len(fills)) != (book['summary']['submitted_lines'], book['summary']['filled_lines']):
        raise ValueError('Order or fill count differs from the original summary')
    return dates, orders, fills


def dated_tickers(dates):
    result = {}
    with gzip.open(MAPPING, 'rt', newline='', encoding='utf-8') as stream:
        for row in csv.DictReader(stream):
            if row['day'] not in dates or not row['source_symbol']:
                continue
            key = row['day'], row['security_id']
            symbol = row['source_symbol']
            if result.setdefault(key, symbol) != symbol:
                raise ValueError(f'Inconsistent dated tickers for {key}')
    return result


def cross_report(payload, source):
    day = source['date']
    if len(payload) != source['bytes'] or sha256(payload).hexdigest() != source['sha256']:
        raise ValueError(f'CrossStats size or SHA-256 differs on {day}')
    rows = csv.reader(payload.decode('ascii').splitlines())
    if tuple(field.strip() for field in next(rows)) != CROSS_HEADER:
        raise ValueError(f'Unexpected CrossStats columns on {day}')
    if any(field.strip('-') for field in next(rows)):
        raise ValueError(f'Missing CrossStats header divider on {day}')
    stamp = date.fromisoformat(day).strftime('%m/%d/%Y')
    symbols = {}
    totals = [0, 0, 0]
    final = False
    for number, row in enumerate(rows, start=3):
        session, symbol, listing, opening, closing, intraday, empty = (field.strip() for field in row)
        amounts = tuple(map(int, (opening, closing, intraday)))
        if final or empty or session != stamp or not symbol or symbol in symbols or min(amounts) < 0:
            raise ValueError(f'Invalid CrossStats row on {day}, line {number}')
        if symbol == 'TOTAL':
            if listing != 'NULL' or tuple(totals) != amounts:
                raise ValueError(f'CrossStats totals differ on {day}')
            final = True
            continue
        symbols[symbol] = listing, amounts[1]
        totals = [subtotal + quantity for subtotal, quantity in zip(totals, amounts, strict=True)]
    if not final:
        raise ValueError(f'Missing CrossStats TOTAL on {day}')
    return symbols


def cross_sources(snapshot, dates):
    sources = [source for source in load_json(MANIFEST) if source['date'] in dates]
    if Counter(source['date'] for source in sources) != Counter({day: 1 for day in dates}):
        raise ValueError('Expected exactly one CrossStats manifest entry per execution date')
    observations = {}
    with ZipFile(snapshot) as archive:
        names = Counter(archive.namelist())
        for source in sources:
            day, filename = source['date'], source['file']
            if filename != f"CrossStats{day.replace('-', '')}.txt" or names[filename] != 1:
                raise ValueError(f'Expected exactly one archive member for {day}')
            observations[day] = cross_report(archive.read(filename), source)
    return observations, sources


def coverage_status(ticker, cross):
    if ticker is None:
        return 'no_dated_ticker'
    if cross is None:
        return 'no_crossstats_row'
    listing, volume = cross
    if listing == 'Q':
        return 'q_positive' if volume else 'q_zero'
    return 'outside_q_positive' if volume else 'outside_q_zero'


def count_status(keys, statuses):
    counts = Counter(statuses[key] for key in keys)
    return {status: counts[status] for status in COVERAGE}


def limit_sizes(rows, scale, denominator):
    requested = [abs(order.quantity) * scale for order, _ in rows]
    admitted = [min(abs(order.quantity) * scale, volume // denominator) for order, volume in rows]
    full = sum(q == passed for q, passed in zip(requested, admitted, strict=True))
    total = sum(requested)
    lost = total - sum(admitted)
    return {
        'quantity_scale': scale, 'rho_denominator': denominator,
        'full_lines': full, 'limited_lines': len(rows) - full, 'zero_admitted_lines': admitted.count(0),
        'requested_shares': total, 'lost_requested_shares': lost,
        'lost_share_fraction': round(lost / total, 12) if total else None,
    }


def calculate(snapshot):
    nominal, risk = load_json(NOMINAL), load_json(RISK)
    if risk['slippage_bps'] != 10 or risk['reference_take'] != receipt(NOMINAL):
        raise ValueError('10 bp sensitivity receipt differs from the nominal book')
    branches = {name: nominal['branches'][name] for name in BOOKS}
    branches['boosted_risk_10bp'] = risk['branch']
    next_day = execution_days(nominal)
    books = {name: model_orders(branch, next_day) for name, branch in branches.items()}
    dates = set.union(*(days for days, _, _ in books.values()))
    if any(days != dates for days, _, _ in books.values()):
        raise ValueError('Books differ in execution sessions')
    tickers = dated_tickers(dates)
    ranks = {signal: dict(zip(row['ids'], row['tickers'], strict=True))
             for signal, row in load_json(RANKS)['signals'].items()}
    cross, sources = cross_sources(snapshot, dates)
    submitted_keys = set.union(*(set(orders) for _, orders, _ in books.values()))
    filled_keys = set.union(*(set(fills) for _, _, fills in books.values()))
    ticker_keys = [(key[0], tickers[key]) for key in submitted_keys if key in tickers]
    if len(set(ticker_keys)) != len(ticker_keys):
        raise ValueError('Multiple submitted CUSIPs match the same execution day and ticker')
    matches = {key: cross[key[0]].get(tickers.get(key)) for key in submitted_keys}
    statuses = {key: coverage_status(tickers.get(key), matches[key]) for key in submitted_keys}
    result = {}
    for name, (_, orders, fills) in books.items():
        for key, order in orders.items():
            rank_ticker = ranks[order.signal_date].get(key[1])
            if rank_ticker is not None and tickers.get(key) is not None and rank_ticker != tickers[key]:
                raise ValueError(f'S04 and the signal roster disagree on {key}')
        rows = [(orders[key], matches[key][1]) for key in fills if statuses[key] == 'q_positive']
        result[name] = {
            'submitted_lines': len(orders), 'submitted_coverage': count_status(orders, statuses),
            'filled_lines': len(fills), 'filled_coverage': count_status(fills, statuses),
            'partial_model_fills': sum(quantity != orders[key].quantity for key, quantity in fills.items()),
            'filled_requested_shares': sum(abs(orders[key].quantity) for key in fills),
            'limits': [limit_sizes(rows, scale, denominator) for scale in SCALES for denominator in RHO_DENOMINATORS],
        }
    sample = '2020-01-02', 'CUSIP.22160K105'
    _, example_orders, example_fills = books['boosted_standard']
    order = example_orders[sample]
    if statuses[sample] != 'q_positive':
        raise ValueError('The protocol example is missing a positive Nasdaq volume')
    volume = matches[sample][1]
    return {
        'inputs': [receipt(path) for path in (NOMINAL, RISK, CALENDAR, RANKS, MAPPING, MANIFEST)],
        'code': receipt(Path(__file__).resolve()), 'protocol': receipt(HERE / 'PROTOCOL.md'),
        'crossstats_files': sorted(sources, key=lambda source: source['date']),
        'unique_submitted_keys': count_status(submitted_keys, statuses),
        'unique_model_filled_keys': count_status(filled_keys, statuses),
        'books': result,
        'example': {
            'book': 'boosted_standard', 'signal_date': order.signal_date, 'execution_date': sample[0],
            'security_id': sample[1], 'ticker': tickers[sample], 'limit': str(order.limit),
            'signed_requested_shares': order.quantity, 'signed_model_filled_shares': example_fills[sample],
            'listing_market': 'Q', 'closing_cross_shares': volume,
            'scale_1_limits': [limit_sizes([(order, volume)], 1, denominator) for denominator in RHO_DENOMINATORS],
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--snapshot', type=Path, required=True, help='Local ZIP with the saved Nasdaq CrossStats files')
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--check', action='store_true')
    action.add_argument('--output', type=Path)
    args = parser.parse_args()
    payload = json.dumps(calculate(args.snapshot), ensure_ascii=False, indent=2, sort_keys=True) + '\n'
    if args.check:
        if payload != (HERE / 'result.json').read_text(encoding='utf-8'):
            parser.exit(1, 'Диагностика предела количества расходится с result.json\n')
        print('Сверены 12 файлов Nasdaq CrossStats, заявки, охват и ограничения количества')
    else:
        args.output.write_text(payload, encoding='utf-8')


if __name__ == '__main__':
    main()
