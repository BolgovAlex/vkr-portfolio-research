#!/usr/bin/env python3
"""Freeze the admitted 2026-05-29 analytical universe without reading any tape."""
import csv
from datetime import datetime
import gzip
import hashlib
import io
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parent.parent/'stages/s02/public_window_2026'/'audit.json.gz'
SOURCE_SHA = '15428c03bd7dede2340cc8fb3bed4ad6257f4aab5960a351945fd5d275bfd463'
EXPECTED_FOUR = {'AAPL':'037833100', 'MSFT':'594918104', 'NVDA':'67066G104', 'AMZN':'023135106'}
FIELDS = ('security_id', 'cusip', 'ticker', 'ticker_known_at_utc', 'ticker_evidence_accession')


def time(value):
    return datetime.fromisoformat(value.replace('Z', '+00:00'))


def select_universe(source):
    if hashlib.sha256(source).hexdigest() != SOURCE_SHA:
        raise ValueError('audit SHA-256 mismatch')
    audit = json.loads(gzip.decompress(source))
    matches = [s for s in audit['signals'] if s['signal_date']=='2026-05-29']
    if len(matches) != 1:
        raise ValueError('expected exactly one 2026-05-29 signal')
    signal = matches[0]
    if (signal['signal_at_utc'], signal['analytical_candidates'], signal['expected_holdings'],
        signal['membership_report_date'], signal['membership_accession'], signal['prefix_replay_agrees']) != (
            '2026-05-29T23:00:00+00:00', 424, 503, '2026-03-31', '0001410368-26-055357', True):
        raise ValueError('unexpected signal provenance')
    if time(signal['membership_available_at_utc']) > time(signal['signal_at_utc']):
        raise ValueError('membership not available at signal')
    if len(signal['records']) != signal['expected_holdings']:
        raise ValueError('unexpected holdings count')
    rows = []
    for item in signal['records']:
        eligible = item.get('analytical_eligible') is True
        admitted = item.get('status') == 'admitted_dated_disclosed_cohort'
        if eligible != admitted:
            raise ValueError('eligibility and status conflict')
        if not eligible:
            continue
        sid, ticker = item['security_id'], item['ticker']
        if not sid.startswith('CUSIP.') or len(sid[6:]) != 9 or not ticker or not item.get('ticker_evidence_accession'):
            raise ValueError('missing identifier evidence')
        if time(item['ticker_known_at_utc']) > time(signal['signal_at_utc']):
            raise ValueError('ticker observed after signal')
        rows.append({'security_id':sid, 'cusip':sid[6:], 'ticker':ticker,
                     'ticker_known_at_utc':item['ticker_known_at_utc'],
                     'ticker_evidence_accession':item['ticker_evidence_accession']})
    if len(rows) != 424 or len({r['ticker'] for r in rows}) != 424 or len({r['security_id'] for r in rows}) != 424:
        raise ValueError('candidate count or identifier uniqueness mismatch')
    if any({r['ticker']:r['cusip'] for r in rows}.get(ticker) != cusip for ticker,cusip in EXPECTED_FOUR.items()):
        raise ValueError('fixed four identifiers mismatch')
    rows.sort(key=lambda r: (r['ticker'],r['security_id']))
    table = io.StringIO(newline='')
    writer = csv.DictWriter(table, fieldnames=FIELDS, lineterminator='\n')
    writer.writeheader(); writer.writerows(rows)
    return signal, table.getvalue().encode('utf-8')


def main():
    if len(sys.argv) != 1:
        raise SystemExit('usage: python3 prepare_universe.py')
    signal, table = select_universe(SOURCE.read_bytes())
    (HERE/'universe.csv').write_bytes(table)
    receipt = {'source_path':'research/stages/s02/public_window_2026/audit.json.gz', 'source_sha256':SOURCE_SHA,
               'signal_date':signal['signal_date'], 'signal_at_utc':signal['signal_at_utc'],
               'membership_accession':signal['membership_accession'],
               'membership_report_date':signal['membership_report_date'],
               'membership_available_at_utc':signal['membership_available_at_utc'],
               'holdings':signal['expected_holdings'], 'analytical_candidates':424,
               'unique_tickers':424, 'unique_security_ids':424, 'prefix_replay_agrees':signal['prefix_replay_agrees'],
               'frozen_universe_sha256':hashlib.sha256(table).hexdigest(),
               'identity_scope':'CUSIP-ticker mapping is from the May 29 analytical audit; ticker continuity to June 12 is not proved by ITCH R'}
    (HERE/'universe-receipt.json').write_text(json.dumps(receipt, ensure_ascii=False, indent=2)+'\n')
    print('Frozen 424 May 29 analytical candidates; SHA-256 {}'.format(receipt['frozen_universe_sha256']))


if __name__ == '__main__':
    main()
