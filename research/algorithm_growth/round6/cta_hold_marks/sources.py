"""Capture or verify the complete CTA summary extracts for fixed plans."""

from argparse import ArgumentParser
from base64 import b64decode, b64encode
from collections import defaultdict
import csv
from datetime import date
import gzip
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from research.algorithm_growth.round6.coverage.run import digest
from tools.data_foundation import sources_cta_summary as cta


HERE = Path(__file__).resolve().parent
TARGETS = HERE / 'targets.csv'
OUTCOMES = HERE / 'capture_outcomes.csv'
SNAPSHOTS = HERE / 'snapshots.jsonl.gz'
IDENTITIES = {
    'CUSIP.008252108': 'AMG',
    'CUSIP.15135B101': 'CNC',
    'CUSIP.260003108': 'DOV',
    'CUSIP.302491303': 'FMC',
    'CUSIP.34959J108': 'FTV',
    'CUSIP.59156R108': 'MET',
    'CUSIP.G7S00T104': 'PNR',
}


def fixed_targets(missing):
    with (cta.OUT / 'cta_index_development.csv').open(newline='') as stream:
        catalog = {row['session']: row for row in csv.DictReader(stream)}
    days = defaultdict(list)
    for day, issue in missing:
        if issue in IDENTITIES and day in catalog:
            days[day].append((issue, IDENTITIES[issue]))
    return [
        {'date': day, 'security_id': issue, 'ticker': ticker,
         'cta_file': catalog[day]['published_filename'], 'bytes': catalog[day]['file_size_bytes']}
        for day, issues in sorted(days.items()) if len(issues) >= 3
        for issue, ticker in sorted(issues)
    ]


def read_targets():
    with TARGETS.open(newline='') as stream:
        days = defaultdict(list)
        for row in csv.DictReader(stream):
            days[row['date']].append(row)
    return dict(days)


def capture_outcomes(targets):
    with OUTCOMES.open(newline='') as stream:
        outcomes = {row['date']: row for row in csv.DictReader(stream)}
    assert list(outcomes) == list(targets)
    supported = {'downloaded': '200', 'http_503': '503', 'without_verified_reply': ''}
    for day, outcome in outcomes.items():
        assert outcome['source_url'] == cta.INDEX + targets[day][0]['cta_file']
        assert outcome['http_status'] == supported[outcome['result']]
    return outcomes


def audit_day(day, targets, raw):
    filename = targets[0]['cta_file']
    size = int(targets[0]['bytes'])
    symbols = {row['ticker'] for row in targets}
    assert len(symbols) == len(targets)
    assert all(row['cta_file'] == filename and int(row['bytes']) == size for row in targets)
    receipt, prices = cta.audit_day(date.fromisoformat(day), symbols, filename, size, raw, offline=True)
    file = raw / f'{day}.csv.gz'
    assert receipt['date'] == day and receipt['url'] == cta.INDEX + filename
    assert receipt['http_status'] == 200 and receipt['bytes'] == size
    assert receipt['symbols'] == sorted(symbols) and len(receipt['sha256']) == 64
    assert receipt['subset_gzip_sha256'] == digest(file)
    return receipt, prices


def pack(raw):
    targets = read_targets()
    outcomes = capture_outcomes(targets)
    lines = []
    for day, outcome in outcomes.items():
        if outcome['result'] != 'downloaded':
            continue
        receipt, _ = audit_day(day, targets[day], raw)
        data = (raw / f'{day}.csv.gz').read_bytes()
        lines.append(json.dumps({'date': day, 'receipt': receipt, 'snapshot_b64': b64encode(data).decode('ascii')},
                                sort_keys=True, ensure_ascii=False, separators=(',', ':')) + '\n')
    return gzip.compress(''.join(lines).encode('utf-8'), mtime=0)


def price_rows():
    targets = read_targets()
    outcomes = capture_outcomes(targets)
    entries = [json.loads(line) for line in gzip.decompress(SNAPSHOTS.read_bytes()).splitlines()]
    assert [entry['date'] for entry in entries] == [day for day, row in outcomes.items()
                                                    if row['result'] == 'downloaded']
    with TemporaryDirectory(prefix='cta-hold-marks-') as path:
        raw = Path(path)
        output = []
        for entry in entries:
            day, receipt = entry['date'], entry['receipt']
            (raw / f'{day}.csv.gz').write_bytes(b64decode(entry['snapshot_b64'], validate=True))
            (raw / f'{day}.json').write_text(json.dumps(receipt), encoding='utf-8')
            checked, prices = audit_day(day, targets[day], raw)
            issues = {row['ticker']: row['security_id'] for row in targets[day]}
            for row in prices:
                ticker = row['source_symbol']
                output.append({'date': day, 'ticker': ticker, 'security_id': issues[ticker],
                               'source_url': checked['url'], 'source_sha256': checked['sha256'], **row})
    return output


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--cache', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    payload = pack(args.cache)
    if args.check:
        assert SNAPSHOTS.read_bytes() == payload
    else:
        SNAPSHOTS.write_bytes(payload)


if __name__ == '__main__':
    main()
