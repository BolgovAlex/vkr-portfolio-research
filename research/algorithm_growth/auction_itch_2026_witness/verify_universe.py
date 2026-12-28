#!/usr/bin/env python3
"""Independently compare the frozen May 29 universe to every admitted audit row."""
import csv
import gzip
import hashlib
import io
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parent.parent/'stages/s02/public_window_2026'/'audit.json.gz'
SOURCE_SHA = '15428c03bd7dede2340cc8fb3bed4ad6257f4aab5960a351945fd5d275bfd463'


def verify(source, table, receipt):
    blob = source.read_bytes()
    if hashlib.sha256(blob).hexdigest()!=SOURCE_SHA or receipt['source_sha256']!=SOURCE_SHA:
        raise ValueError('audit hash mismatch')
    csv_blob = table.read_bytes()
    if hashlib.sha256(csv_blob).hexdigest()!=receipt['frozen_universe_sha256']:
        raise ValueError('universe hash mismatch')
    data = json.loads(gzip.decompress(blob))
    signals = [s for s in data['signals'] if s['signal_date']=='2026-05-29']
    if len(signals)!=1:
        raise ValueError('signal cardinality mismatch')
    signal = signals[0]
    expected = {(r['security_id'],r['security_id'].removeprefix('CUSIP.'),r['ticker'],
                 r['ticker_known_at_utc'],r['ticker_evidence_accession'])
                for r in signal['records'] if r.get('analytical_eligible') is True}
    rows = list(csv.DictReader(io.StringIO(csv_blob.decode('utf-8'))))
    found = {(r['security_id'],r['cusip'],r['ticker'],r['ticker_known_at_utc'],r['ticker_evidence_accession']) for r in rows}
    if (len(rows),len(found),len(expected),len({r['ticker'] for r in rows}),len({r['security_id'] for r in rows})) != (424,424,424,424,424) or found!=expected:
        raise ValueError('universe differs from analytical audit')
    targets = {'AAPL':'037833100','MSFT':'594918104','NVDA':'67066G104','AMZN':'023135106'}
    if any({r['ticker']:r['cusip'] for r in rows}.get(t)!=c for t,c in targets.items()):
        raise ValueError('four target keys differ')
    if receipt['signal_at_utc']!=signal['signal_at_utc'] or receipt['membership_available_at_utc']!=signal['membership_available_at_utc']:
        raise ValueError('source timing mismatch')
    return len(rows)


def main():
    if len(sys.argv)!=1:
        raise SystemExit('usage: python3 verify_universe.py')
    count=verify(SOURCE,HERE/'universe.csv',json.loads((HERE/'universe-receipt.json').read_text()))
    print('OK: {} exact analytical rows, unique CUSIP and ticker, fixed four keys'.format(count))


if __name__=='__main__':
    main()
