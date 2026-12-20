"""Дефицит на точных префиксах A22 при ставке от 1 до 10 б.п."""

import argparse
import csv
import hashlib
import io
import json
from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
A22 = Path('research/mop_dynamic_policy/auction_position_a22/output')


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


def read(name, pins):
    relative = A22 / (name + '.csv')
    data = (ROOT / relative).read_bytes()
    require(hashlib.sha256(data).hexdigest() == pins[relative.as_posix()], relative)
    return list(csv.DictReader(io.StringIO(data.decode('utf-8'))))


def key(row):
    return row['year'], row['book'], row['security_id']


def prefix(rows, timing):
    # Дата поставки идет до продаж того же открытия
    events = []
    for i, row in enumerate(rows):
        fill = int(row['archived_fill'])
        if not fill:
            continue
        volume = row[timing + '_volume']
        if not volume:
            return sorted(events), i, row['execution']
        require(int(volume) > 0, key(row))
        day = row['delivery'] if fill > 0 else row['execution']
        events.append((day, fill < 0, abs(fill), int(volume)))
    return sorted(events), len(rows), ''


def thresholds(events):
    # После насыщения заявки следующие скачки потолка на нее не влияют
    rates = {Fraction(1), Fraction(10)}
    for _, _, size, volume in events:
        start = volume // 10000 + 1
        end = min(size, volume * 10 // 10000)
        rates.update(Fraction(10000 * k, volume) for k in range(start, end + 1))
    return sorted(rates)


def at_rate(events, rate):
    balance = low = 0
    first = worst = ''
    for day, sale, size, volume in events:
        units = min(size, volume * rate.numerator // (10000 * rate.denominator))
        balance += -units if sale else units
        if balance < low:
            first = first or day
            low, worst = balance, day
    return low, first, worst


def deficit_spans(rates, minima):
    # В точке скачка действует новое значение, ставку 10 проверяем отдельно
    spans = []
    start = None
    for rate, value in zip(rates, minima):
        if value < 0 and start is None:
            start = rate
        if value >= 0 and start is not None:
            spans.append(f'[{start},{rate})')
            start = None
    if start is not None:
        spans.append(f'[{start},10]')
    return spans


def scan(identity, timing, copies, chains):
    rows = copies[timing, '1']
    events, known, gap = prefix(rows, timing)
    rates = thresholds(events)
    results = [at_rate(events, z) for z in rates]
    for bp, result in [('1', results[0]), ('10', results[-1])]:
        reference = chains[identity + (timing, bp)]
        require((len(rows), known, gap, result[0], result[1]) ==
                (int(reference['rows']), int(reference['exact_rows']), reference['first_gap_date'],
                 int(reference['exact_prefix_min']), reference['first_exact_sale']), reference)
        require(all(row['exact'] == ('true' if i < known else 'false')
                    for i, row in enumerate(copies[timing, bp])), identity)
    minima = [v[0] for v in results]
    worst = min(minima)
    i = minima.index(worst)
    spans = deficit_spans(rates, minima)
    return dict(year=identity[0], book=identity[1], security_id=identity[2], timing=timing,
                rows=len(rows), prefix_rows=known, first_gap=gap, rates_checked=len(rates),
                min_1bp=minima[0], first_sale_1bp=results[0][1],
                min_10bp=minima[-1], first_sale_10bp=results[-1][1],
                prefix_min=worst, witness_bp=rates[i] if worst < 0 else '',
                witness_sale=results[i][2], deficit_intervals=len(spans),
                deficit_set_bp='|'.join(spans),
                sign_changes=sum((a < 0) != (b < 0) for a, b in zip(minima, minima[1:])),
                missed_inside=int(worst < 0 and minima[0] == minima[-1] == 0),
                deeper_inside=int(worst < min(minima[0], minima[-1])))


def audit():
    pins = json.loads((HERE / 'inputs.json').read_text())
    basis = {key(r): r for r in read('basis', pins)}
    chains = {key(r) + (r['timing'], r['bp']): r for r in read('chains', pins)}
    grouped = defaultdict(lambda: defaultdict(list))
    for row in read('rows', pins):
        grouped[key(row)][row['timing'], row['bp']].append(row)
    require(len(basis) == len(grouped) == 323 and len(chains) == 1292, 'A22')
    totals = Counter()
    output = []
    for identity, copies in sorted(grouped.items()):
        for items in copies.values():
            items.sort(key=lambda r: r['execution'])
        base = copies['lag', '1']
        days = [row['execution'] for row in base]
        b = basis[identity]
        require(days and len(days) == len(set(days)) and int(b['sessions']) > 0 and
                (b['first_execution'], b['last_execution']) == (days[0], days[-1]) and
                b['unconfirmed_basis_sessions'] == b['quantity_change_sessions'] == '0', identity)
        archive = 0
        for row in base:
            fill = int(row['archived_fill'])
            require(int(row['archive_units_at_signal']) == archive and
                    (fill, row['archive_fill_status']) in
                    [(int(row['signed_order']), 'full'), (0, 'no_archived_fill')], identity)
            if fill > 0:
                require(row['execution'] < row['settlement'] < row['delivery'], identity)
            archive += fill
            require(archive >= 0, identity)
        totals[identity[0]] += len(base)
        fields = ('execution', 'archived_fill', 'lag_volume', 'execution_volume', 'delivery')
        for part in copies.values():
            require(len(part) == len(base) and all(not row['basis_changes'] and
                    all(row[k] == ref[k] for k in fields) for row, ref in zip(part, base)), identity)
        for timing in ('lag', 'execution'):
            output.append(scan(identity, timing, copies, chains))
    require(totals == {'2019': 584, '2020': 597}, totals)
    return output


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--write', action='store_true')
    args = parser.parse_args()
    rows = audit()
    data = io.StringIO()
    writer = csv.DictWriter(data, fieldnames=list(rows[0]), lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    target = HERE / 'participation.csv'
    raw = data.getvalue().encode('utf-8')
    if args.write:
        target.write_bytes(raw)
    require(target.read_bytes() == raw, target)
    print('PASS', len(rows), 'prefixes,', sum(r['rates_checked'] for r in rows), 'rates checked')
    for timing in ('lag', 'execution'):
        selected = [s for s in rows if s['timing'] == timing]
        print(timing, 'missed', sum(s['missed_inside'] for s in selected),
              'deeper', sum(s['deeper_inside'] for s in selected))


if __name__ == '__main__':
    main()
