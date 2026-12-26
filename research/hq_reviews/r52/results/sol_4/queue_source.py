"""Фиксация очередей только по позициям и отметке 03.02"""

import argparse
import csv
import hashlib
import json
import sys
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

from research.hq_reviews.r52.results.sol_4.inputs import (BASE, KIT, MICRO_PER_CENT, MODELS, PINS, POSITIONS, SCOPE,
                                                          Sources, integer, require)


POSITION_COLUMNS = ('model', 'security_id', 'symbol', 'before', 'change', 'after', 'close_0203_cents', 'scope')
QUEUES = ('TURNOVER', 'POSITION', 'POSITION_DIFF')
QUEUE_FIELDS = ('queue', 'rank', 'key', 'symbol', 'anchor_cents', 'score_micro', 'scope')


def read_queue_positions(sources):
    kit = sources.table(KIT, ('path', 'sha256'))
    version_by_path = {row['path']: row['sha256'] for row in kit}
    require(len(kit) == len(version_by_path) == 3 and version_by_path.get(POSITIONS) == PINS[POSITIONS],
            'source inventory differs from R52', {'path': KIT})
    return sources.table(POSITIONS, POSITION_COLUMNS, project=True)


def position_metrics(rows):
    by_key = {}
    identity = {}
    quantities = {}
    for row in rows:
        model, sid, symbol = (row[prop] for prop in ('model', 'security_id', 'symbol'))
        key = f'P:{sid}'
        ref = {'model': model, 'key': key}
        require(model in MODELS and sid and symbol and (model, key) not in quantities and row['scope'] == SCOPE,
                'invalid or duplicate queue position', ref)
        start, change, after, anchor = (integer(row[field], ref) for field in ('before', 'change', 'after', 'close_0203_cents'))
        require(start >= 0 and after == start + change >= 0 and anchor > 0, 'invalid 03.02 position', ref)
        require(identity.setdefault(key, (symbol, anchor)) == (symbol, anchor), '03.02 quote differs across books', ref)
        quantities[model, key] = (change, after)

    for key, (symbol, anchor) in sorted(identity.items()):
        require(all((model, key) in quantities for model in MODELS), 'incomplete 03.02 book set', {'key': key})
        trade_qty, held_qty = zip(*(quantities[model, key] for model in MODELS), strict=True)
        cent_units = anchor * MICRO_PER_CENT
        gross_by_book = {m: abs(n) * cent_units for m, n in zip(MODELS, trade_qty, strict=True)}
        by_key[key] = {
            'symbol': symbol, 'anchor_cents': anchor, 'trade_micro_by_book': gross_by_book,
            'TURNOVER': max(gross_by_book.values()),
            'POSITION': max(held_qty) * cent_units,
            'POSITION_DIFF': (max(held_qty) - min(held_qty)) * cent_units,
        }
    return by_key


def queue_rows(metrics):
    rows = []
    for queue in QUEUES:
        keys = sorted(metrics, key=lambda key: (-metrics[key][queue], key))
        rows.extend({'queue': queue, 'rank': index, 'key': key, 'symbol': metrics[key]['symbol'],
                     'anchor_cents': metrics[key]['anchor_cents'], 'score_micro': metrics[key][queue],
                     'scope': SCOPE} for index, key in enumerate(keys, 1))
    return rows


def freeze_queues(sources, out):
    metrics = position_metrics(read_queue_positions(sources))
    require(len(metrics) == 22, 'price universe differs from R52', {'path': POSITIONS})
    rows = queue_rows(metrics)
    queue_path = out / 'queues.csv'
    with queue_path.open('w', encoding='utf-8', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=QUEUE_FIELDS, lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)
    manifest = {
        'base_commit': BASE, 'scope': SCOPE, 'input_sha256': {path: sources.hashes[path] for path in (KIT, POSITIONS)},
        'fields_from_positions': list(POSITION_COLUMNS), 'keys': len(metrics),
        'queues_sha256': hashlib.sha256(queue_path.read_bytes()).hexdigest(),
    }
    (out / 'queue_manifest.json').write_text(json.dumps(manifest, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    return metrics, {queue: tuple(row['key'] for row in rows if row['queue'] == queue) for queue in QUEUES}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('repository', type=Path)
    parser.add_argument('out', type=Path)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    freeze_queues(Sources(args.repository), args.out)


if __name__ == '__main__':
    main()
