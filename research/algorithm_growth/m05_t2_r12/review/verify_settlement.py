"""Independently verify spendable sale dates against the pinned S04 calendar."""

import csv
import json
from collections import Counter
from hashlib import sha256
from pathlib import Path
import sys

run, work, books = map(Path, sys.argv[1:4])
expected_books = int(sys.argv[4]) if len(sys.argv) > 4 else None
manifest = json.loads((run/'inputs.json').read_bytes())
engine = Path(manifest['imports']['development']['path']).parents[2]
rel = 'research/s04_next/trade_dates.csv'
pin = 'a0eb6a4a46232248f6f8de2b0b38444ba2f48855eac643f4fd013238b40ec62a'
raw = (work/rel).read_bytes()
assert sha256(raw).hexdigest()==sha256((engine/rel).read_bytes()).hexdigest()==pin
settlement={r['trade_date']:r for r in csv.DictReader(raw.decode().splitlines())}
control_bytes = (work/'research/algorithm_growth/m05_t1_r10/evidence/results.json').read_bytes()
assert sha256(control_bytes).hexdigest() == '9f5a0951c23c00cc56c655fea00a7db703aa1c21c010cf13e3a7e6fdbc96ef58'
t1 = json.loads(control_bytes)
all_witness=[(books/(r['book']+'.witness.json'),r['witness_sha256']) for r in t1['results']]
for path in sorted(run.glob('*/attempt-*/result.json')):
    receipt=json.loads(path.read_bytes())
    if receipt['status'] in {'PASS','FAIL'}:
        all_witness.append((path.with_name('witness.json'),receipt['witness_sha256']))
assert expected_books is None or len(all_witness) == expected_books, (len(all_witness), expected_books)
counts = Counter()
by_origin = {}
for path, digest in all_witness:
    witness=path.read_bytes()
    assert sha256(witness).hexdigest()==digest
    decoded = json.loads(witness)
    origin = decoded['dates'][0]
    by_origin.setdefault(origin, Counter())
    for date, release in decoded['releases'].items():
        row=settlement[date]
        assert release==row['candidate_first_open_with_proceeds'], (str(path),date,release,row)
        counts[row['standard_lag']] += 1
        by_origin[origin][row['standard_lag']] += 1
print(json.dumps({
    'witnesses': len(all_witness), 'sale_dates': sum(counts.values()),
    'settlement_lag_counts': counts, 'settlement_sha256': pin, 'counts_by_origin': by_origin,
}, sort_keys=True, indent=2))
