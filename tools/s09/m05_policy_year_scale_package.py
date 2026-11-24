"""Preserve and independently check the raw annual checkpoint sample and summary."""

import argparse
from gzip import decompress
from hashlib import sha256
import json
from pathlib import Path

from tools.s09 import m05_policy_year_scale as scale


PATHS_PER_SHARD = 20
MAXIMUM_SHARD_BYTES = 420 * 1024


def sha(payload):
    return sha256(payload).hexdigest()


def check_payload(raw, summary, width, count):
    plan, source, args = scale.context()
    protocol, settings, config = args[1:4]
    tasks = scale.commitments(plan, source, protocol, width)[:count]
    assert len(raw) == summary['completed_tasks'] == count
    experiment = scale.experiment_receipt(plan, source, width)
    assert all(summary[key] == value for key, value in experiment.items())
    methods = set(scale.annual.METHODS)
    for path, expected in zip(raw, tasks, strict=True):
        assert path['task'] == expected and path['experiment'] == experiment['fingerprint']
        assert set(path['profiles']) == set(protocol['profiles'])
        for group in path['profiles'].values():
            assert set(group) == methods
            for method, result in group.items():
                assert result['nav_usd'][0] == float(settings['initial_capital_usd'])
                if result['completed']:
                    assert len(result['nav_usd']) == protocol['horizon'] + 1
                if method == 'cash':
                    assert len(set(result['nav_usd'])) == 1 and result['fills'] == 0
    assert scale.aggregate(raw, protocol, config, settings) == summary['statistics']


def encode_shard(rows, width):
    payload = scale.encode_archive((json.dumps(rows, indent=2, allow_nan=False) + '\n').encode())
    if len(payload) > MAXIMUM_SHARD_BYTES and len(rows) > 1:
        middle = len(rows) // 2
        return [*encode_shard(rows[:middle], width), *encode_shard(rows[middle:], width)]
    first, last = rows[0]['task']['index'], rows[-1]['task']['index']
    path = f'width_{width}_paths_{first:04}_{last:04}.json.gz'
    return [(path, payload)]


def package_shards(raw, width):
    # Keeping the first confidence checkpoint at its declared boundary makes
    # the 299-path release reuse the original three 59-path shards.
    checkpoint = min(scale.load_json(scale.PROTOCOL)['path_counts'])
    for rows in (raw[:checkpoint], raw[checkpoint:]):
        for start in range(0, len(rows), PATHS_PER_SHARD):
            yield from encode_shard(rows[start:start + PATHS_PER_SHARD], width)


def package(directory, width, count, *, check):
    checkpoint_summary = scale.OUT / f'width_{width}_n{count}.json'
    if check:
        summary = json.loads(checkpoint_summary.read_text())
        raw = []
        for receipt in summary['raw_archives']:
            payload = (scale.OUT / receipt['path']).read_bytes()
            assert len(payload) == receipt['bytes'] and sha(payload) == receipt['sha256']
            raw.extend(json.loads(decompress(payload)))
    else:
        summary = json.loads((directory / f'summary_{count}.json').read_text())
        raw = []
        for receipt in summary['checkpoint_receipts']:
            item = (directory / receipt['path']).read_bytes()
            assert sha(item) == receipt['sha256']
            raw.append(json.loads(decompress(item)))
    check_payload(raw, summary, width, count)
    if check:
        print(f'PASS: exact frozen source receipts and metrics for {count} width-{width} ledgers')
    else:
        shards = list(package_shards(raw, width))
        for path, payload in shards:
            target = scale.OUT / path
            if target.exists():
                assert target.read_bytes() == payload, target
            else:
                target.write_bytes(payload)
        summary['raw_archives'] = [
            {'path': path, 'sha256': sha(payload), 'bytes': len(payload)} for path, payload in shards
        ]
        checkpoint_summary.write_text(json.dumps(summary, indent=2, allow_nan=False) + '\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--destination', type=Path)
    parser.add_argument('--width', type=int, default=21)
    parser.add_argument('--count', type=int, default=59)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    if args.check == (args.destination is not None):
        parser.error('use exactly one of --check or --destination')
    package(args.destination, args.width, args.count, check=args.check)


if __name__ == '__main__':
    main()
