"""Package fixed price archive excerpts, retaining original symbols and source digests."""

from argparse import ArgumentParser
import csv
import gzip
import json
from pathlib import Path

from research.algorithm_growth.round6.two_archive_marks import archive as base


HERE = Path(__file__).resolve().parent
SCOPE = HERE / 'scope.csv'
CAPTURE = HERE / 'archive.jsonl.gz'


def read_csv(path):
    with path.open(newline='') as stream:
        return list(csv.DictReader(stream))


def scope():
    rows = read_csv(SCOPE)
    assert len(rows) == len({row['ticker'] for row in rows}) == len({row['security_id'] for row in rows})
    return {row['ticker']: row for row in rows}


def pack(raw):
    entries = []
    for ticker, identity in scope().items():
        packet = base.capture(raw, identity['archive_ticker'], identity['nominal_from'])
        packet['historical_ticker'] = ticker
        entries.append(json.dumps(packet, ensure_ascii=False, sort_keys=True, separators=(',', ':')) + '\n')
    return gzip.compress(''.join(entries).encode('utf-8'), mtime=0)


def documents():
    entries = [json.loads(line) for line in gzip.decompress(CAPTURE.read_bytes()).splitlines()]
    identity = scope()
    assert [entry['historical_ticker'] for entry in entries] == list(identity)
    for entry in entries:
        source = identity[entry['historical_ticker']]['archive_ticker']
        assert entry['ticker'] == source and entry['url'] == base.URL + source + '.csv'
        assert entry['bytes'] > 0 and len(entry['sha256']) == 64
    return entries


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--raw', required=True, type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    payload = pack(args.raw)
    if args.check:
        assert CAPTURE.read_bytes() == payload
    else:
        CAPTURE.write_bytes(payload)


if __name__ == '__main__':
    main()
