"""Compare incomplete S01 CTA paths with archived public daily price estimates."""

from argparse import ArgumentParser
import csv
from collections import Counter
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
MARKS = HERE.parent / 'by_day.csv'
EASTERN = ZoneInfo('America/New_York')
CENT = Decimal('0.01')


def prices(raw, sources):
    result = {}
    for symbol, source in sources.items():
        data = (raw / source['file']).read_bytes()
        if len(data) != source['bytes'] or sha256(data).hexdigest() != source['sha256']:
            raise ValueError(f'Unexpected source bytes for {symbol}')
        entry, = json.loads(data)['chart']['result']
        meta = entry['meta']
        if (meta['symbol'], meta['currency'], meta['exchangeName']) != (symbol, 'USD', 'NMS'):
            raise ValueError(f'Unexpected instrument record for {symbol}')
        quote, = entry['indicators']['quote']
        ratio = source['undo_split_factor']
        for timestamp, close, volume in zip(entry['timestamp'], quote['close'], quote['volume'], strict=True):
            session = datetime.fromtimestamp(timestamp, EASTERN).date().isoformat()
            key = (symbol, session)
            price = (Decimal(str(close)) * ratio).quantize(CENT)
            if price <= 0 or volume <= 0 or volume % ratio or key in result:
                raise ValueError(f'Invalid or ambiguous daily bar for {key}')
            result[key] = (price, volume // ratio)
    return result


def audit(raw):
    sources = json.loads((HERE / 'sources.json').read_text())
    observed = prices(raw, sources)
    if observed['GRAL', '2024-06-28'][0] != Decimal('15.37'):
        raise ValueError('GRAL disagrees with the issuer close')
    marks = []
    before, required = Counter(), Counter()
    seen = set()
    with MARKS.open(newline='') as handle:
        for row in csv.DictReader(handle):
            child = row['expected_child_cta_symbol']
            link = (row['signal'], row['parent_symbol'])
            day_key = (*link, row['session'])
            if day_key in seen:
                raise ValueError(f'Duplicate signal and session: {day_key}')
            seen.add(day_key)
            both = bool(row['parent_cta_close_usd'] and row['child_cta_close_usd'])
            before[link] += int(both)
            qualifies = child in sources and row['child_regime'] == 'regular_way'
            if qualifies and not row['child_cta_close_usd']:
                price, volume = observed[child, row['session']]
                marks.append({'signal': row['signal'], 'session': row['session'],
                              'parent_symbol': row['parent_symbol'], 'child_symbol': child,
                              'parent_cta_close_usd': row['parent_cta_close_usd'],
                              'child_secondary_close_usd': format(price, '.2f'),
                              'child_secondary_volume_shares': volume})
            required[link] += 1
    paired = before.copy()
    for row in marks:
        paired[row['signal'], row['parent_symbol']] += int(bool(row['parent_cta_close_usd']))
    prior_complete = {key for key, count in before.items() if count == required[key]}
    mixed_complete = {key for key, count in paired.items() if count == required[key]}
    summary = {
        'signal_action_links': len(required),
        'full_cta_pairs': len(prior_complete),
        'full_mixed_source_pairs': len(mixed_complete),
        'new_complete_diagnostic_links': sorted(mixed_complete - prior_complete),
        'secondary_child_rows': len(marks),
        'secondary_child_distinct_sessions': len({(row['child_symbol'], row['session']) for row in marks}),
        'secondary_child_rows_with_parent_cta_close': sum(bool(row['parent_cta_close_usd']) for row in marks),
    }
    return marks, summary


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--raw', required=True, type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    marks, summary = audit(args.raw)
    table = StringIO(newline='')
    writer = csv.DictWriter(table, fieldnames=list(marks[0]), lineterminator='\n')
    writer.writeheader()
    writer.writerows(marks)
    output = {
        'by_day.csv': table.getvalue(),
        'result.json': json.dumps(summary, indent=2, ensure_ascii=False) + '\n',
    }
    for name, value in output.items():
        if args.check:
            if value != (HERE / name).read_text():
                raise SystemExit(f'Different output in {name}')
        else:
            (HERE / name).write_text(value)
    print(output['result.json'], end='')


if __name__ == '__main__':
    main()
