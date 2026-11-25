"""Check a pinned secondary halt archive against dated S02 ticker keys."""
from argparse import ArgumentParser
from collections import Counter
import csv
import gzip
from pathlib import Path
import json

import pyarrow.parquet as pq

from verify_price_witnesses import digest, read_json


SIGNAL = '2022-09-30'
FIRST = '2022-10-03'
LAST = '2022-11-01'
CLOSE = '16:00:00'
DATASET = 'https://github.com/Quant-Lodge/ticker-reference-data/tree/main/history/halts'


def ticker_symbol(value):
    return value.strip().upper().replace('-', '.').replace(' ', '.')


def contains_close(event, day, close):
    if event['halt_date'] > day or event['halt_date'] == day and event['halt_time'] > close:
        return False
    resumed_day = event['resume_date']
    resumed_time = event['resume_trade_time']
    return not resumed_day or resumed_day > day or (
        resumed_day == day and (not resumed_time or resumed_time > close))


def inspect(repo, witness, prices, price_report):
    admissions = repo / 'research/data_foundation/s02/admissions.parquet'
    calendar = repo / 'data/long_history/market/sessions.csv'
    expected_price_source = read_json(price_report)
    assert digest(prices) == expected_price_source['witness_sha256']
    raw = read_json(witness)
    assert raw['source_rows'] == {'2019': 1212, '2020': 14895, '2021': 5595, '2022': 6834}
    assert set(raw['source_rows']) == set(raw['sources']) and all(len(blob) == 40 for blob in raw['sources'].values())
    rows = pq.read_table(admissions, columns=['signal_date', 'ticker', 'security_id']).to_pylist()
    roster = {ticker_symbol(row['ticker']): row['security_id'] for row in rows
              if str(row['signal_date'])[:10] == SIGNAL}
    joint = {ticker_symbol(row['ticker']): row['key'] for row in read_json(prices)}
    assert len(roster) == 421 and len(joint) == 308
    assert joint.items() <= roster.items()
    with calendar.open(newline='') as f:
        dates = [row['date'] for row in csv.DictReader(f) if FIRST <= row['date'] <= LAST]
    assert len(dates) == 22 and dates[0] == FIRST and dates[-1] == LAST

    close_matches = []
    new_matches = []
    by_date = []
    for day in dates:
        started = [row for row in raw['events'] if row['halt_date'] == day]
        possible = [row for row in raw['events'] if contains_close(row, day, CLOSE)]
        by_date.append({
            'date': day, 'started_today': len(started),
            'possibly_overlapping_close': len(possible),
            'source_labels_for_started_today': dict(sorted(Counter(row['fuentes'] for row in started).items())),
            'source_labels_for_possible_close': dict(sorted(Counter(row['fuentes'] for row in possible).items())),
        })
        for rows, matches in ((started, new_matches), (possible, close_matches)):
            for row in rows:
                symbol = ticker_symbol(row['symbol'])
                if symbol in roster:
                    matches.append({
                        'date': day, 'security_id': roster[symbol], 'joint_candidate': symbol in joint,
                        **row,
                    })

    return {
        'scope': 'Secondary NYSE-derived halt screen, retrospective ticker matches. Missing matches do not attest continuous tradability.',
        'source': DATASET, 'yearly_git_blob_ids': raw['sources'], 'yearly_rows': raw['source_rows'],
        'received_event_subset_rows': len(raw['events']), 'admitted_s02_issues': len(roster),
        'joint_price_cfo_issues': len(joint), 'sessions': len(dates),
        'candidate_flags_started_today': sum(row['joint_candidate'] for row in new_matches),
        'candidate_possible_flags_spanning_close': sum(row['joint_candidate'] for row in close_matches),
        's02_matches_started_today': new_matches,
        's02_matches_possibly_spanning_close': close_matches,
        'by_date': by_date,
        'strict_trading_status_established': False,
        'evidence_sha256': {'dataset_subset': digest(witness), 'secondary_price_witness': digest(prices),
                            'price_report': digest(price_report), 'admissions': digest(admissions),
                            'calendar': digest(calendar)},
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--repo', type=Path, default=Path.cwd())
    parser.add_argument('--witness', type=Path, required=True)
    parser.add_argument('--prices', type=Path, required=True)
    parser.add_argument('--price-report', type=Path, required=True)
    parser.add_argument('--summary', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    report = inspect(args.repo, args.witness, args.prices, args.price_report)
    data = json.dumps(report, indent=2) + '\n'
    if args.check:
        assert args.summary.read_text() == data
    else:
        args.summary.write_text(data)
    print('secondary halt matches for 308 candidates:', report['candidate_flags_started_today'],
          'started and', report['candidate_possible_flags_spanning_close'], 'possibly open at close')


if __name__ == '__main__':
    main()
