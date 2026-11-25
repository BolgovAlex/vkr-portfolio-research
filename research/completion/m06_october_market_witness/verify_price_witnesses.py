"""Check October 2022 secondary quote witnesses without computing returns."""
from argparse import ArgumentParser
from collections import Counter
import csv
import gzip
from datetime import datetime
from decimal import Decimal, ROUND_HALF_EVEN
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path, PureWindowsPath
from zoneinfo import ZoneInfo

import pyarrow.parquet as pq


SOURCE_PIN = '0352380b59129a878249aedbb1723696c893f920'
ALIAS_FORM = 'https://www.sec.gov/Archives/edgar/data/798354/000119312523154199/d470900d8k.htm'
SIGNAL = '2022-09-30'
ENTRY = '2022-10-03'
END = '2022-11-01'
CENT = Decimal('0.01')
RELATIVE_SCALE_TOLERANCE = Decimal('0.0005')


def read_json(path):
    payload = path.read_bytes()
    if path.suffix == '.gz':
        payload = gzip.decompress(payload)
    return json.loads(payload, parse_float=Decimal)


def read_csv(path):
    with path.open(newline='') as f:
        return list(csv.DictReader(f))


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def price_row(fields):
    assert len(fields) == 6
    day, close, volume, opening, high, low = fields
    opening, high, low, close = map(lambda value: Decimal(value.removeprefix('$').replace(',', '')), (opening, high, low, close))
    assert low > 0 and low <= min(opening, close) <= max(opening, close) <= high
    clean_volume = int(volume.replace(',', ''))
    assert clean_volume > 0
    return datetime.strptime(day, '%m/%d/%Y').date().isoformat(), close, clean_volume


def process(repo, cfo_path, witness_path, basis_actions_path):
    completion = repo / 'research/completion'
    root = repo / 'data/release_v1/prices'
    raw = root / 'raw'
    anchors_path = completion / 'm02_reserved_anchor_supplement/valuation_candidates.parquet'
    cfo_receipt = completion / 'm02_reserved_cfo_crosscheck/summary.json'
    calendar = repo / 'data/long_history/market/sessions.csv'
    manifests = root / 'download_manifest_future.json', root / 'retry_future.jsonl'
    report_inputs = [anchors_path, cfo_receipt, calendar, *manifests]

    assert digest(cfo_path) == read_json(cfo_receipt)['reconstructed_rows_csv_sha256']
    cash_flow = {row['security_id'] for row in read_csv(cfo_path) if row['signal_date'] == SIGNAL
                 and row['status'] == 'observed_asof_in_saved_snapshot'}
    columns = ['signal_date', 'security_id', 'ticker', 'provider_ticker', 'potential_next_mark',
               'provider_to_nominal_scale', 'conditional_signal_nominal_usd']
    anchors = {row['security_id']: row for row in pq.read_table(anchors_path, columns=columns).to_pylist()
               if str(row['signal_date'])[:10] == SIGNAL and row['potential_next_mark']
               and row['security_id'] in cash_flow}
    assert len(anchors) == 308
    sessions = [row['date'] for row in read_csv(calendar) if ENTRY <= row['date'] <= END]
    assert len(sessions) == 22 and sessions[0] == ENTRY and sessions[-1] == END
    expected = {SIGNAL, *sessions}
    manifest_rows = [*read_json(manifests[0]), *(json.loads(line) for line in manifests[1].read_text().splitlines())]
    archive_index = {row['ticker']: row for row in manifest_rows if row['status'] == 'downloaded'}
    snapshots = read_json(witness_path)
    assert len(snapshots) == len(anchors) and {row['key'] for row in snapshots} == set(anchors)

    direct = Counter()
    indexed = Counter()
    split_rebased = Counter()
    actions = read_json(basis_actions_path)
    documented_aliases = set()
    same_basis_diff_issues = set()
    quote_gaps = {}
    with_scale_outside_tolerance = set()
    details = []

    for row in snapshots:
        issue = row['key']
        anchor = anchors[issue]
        ticker = row['ticker']
        assert ticker == anchor['ticker'] and row['provider_ticker'] == anchor['provider_ticker']
        if row['archive_ticker'] != ticker:
            assert (ticker, row['archive_ticker'], issue) == ('FISV', 'FI', 'CUSIP.337738108')
            documented_aliases.add(ticker)
        parsed = list(map(price_row, csv.reader(row['rows'])))
        quotes = {day: (value, volume) for day, value, volume in parsed}
        assert len(parsed) == len(quotes) and set(quotes) <= expected
        if not row.get('sha') or not expected <= set(quotes):
            quote_gaps[issue] = sorted(expected - set(quotes))
        if row.get('sha'):
            assert len(row['sha']) == 40 and SOURCE_PIN in row['url']
        if not quotes:
            continue

        record = archive_index[ticker]
        archive_path = raw / PureWindowsPath(record['file']).name
        assert digest(archive_path) == record['sha256']
        chart, = read_json(archive_path)['chart']['result']
        meta = chart['meta']
        assert meta['symbol'] == anchor['provider_ticker'] and meta['currency'] == 'USD'
        zone = ZoneInfo(meta['exchangeTimezoneName'])
        event_date = lambda stamp: datetime.fromtimestamp(stamp, tz=zone).date().isoformat()
        nominal_scale = Decimal(str(anchor['provider_to_nominal_scale']))
        anchor_nominal = Decimal(str(anchor['conditional_signal_nominal_usd']))
        assert nominal_scale > 0 and anchor_nominal > 0
        assert all(not SIGNAL < event_date(entry['date']) <= END
                   for entry in chart.get('events', {}).get('splits', {}).values())
        yahoo_values, = chart['indicators']['quote']
        chart_closes = {event_date(stamp): yahoo_values['close'][q_idx]
                        for q_idx, stamp in enumerate(chart['timestamp']) if event_date(stamp) in expected}
        assert set(chart_closes) == expected
        assert (nominal_scale * chart_closes[SIGNAL]).quantize(CENT, rounding=ROUND_HALF_EVEN) == anchor_nominal
        source_basis = anchor_nominal / quotes[SIGNAL][0] if SIGNAL in quotes else None
        action = actions.get(issue)
        factor = Decimal(1)
        if action:
            assert action['ticker'] == ticker
            assert all(END < event['effective'] <= '2024-03-01' for event in action['events'])
            if action['nominal_price_factor'] is None:
                assert {event['kind'] for event in action['events']} == {'spin_off'}
                factor = None
            else:
                exact_factor = Fraction(1)
                for event in action['events']:
                    assert event['kind'] == 'split'
                    exact_factor *= Fraction(event['ratio'])
                factor = Decimal(action['nominal_price_factor'])
                assert Fraction(factor) == exact_factor
        for day in sessions:
            if day not in quotes:
                continue
            secondary_close, secondary_volume = quotes[day]
            # S04's published scale predates the execution dates. This test remains
            # retrospective because the secondary download has a later archive vintage.
            anchor_based_close = nominal_scale * chart_closes[day]
            exact_difference = secondary_close - anchor_based_close
            rounded_close = anchor_based_close.quantize(CENT, rounding=ROUND_HALF_EVEN)
            matches_cents = secondary_close.quantize(CENT, rounding=ROUND_HALF_EVEN) == rounded_close
            relative_error = abs(exact_difference) / anchor_based_close
            direct[day, 'observations'] += 1
            direct[day, 'same_rounded_cent'] += matches_cents
            direct[day, 'within_one_cent'] += int(abs(secondary_close - rounded_close) <= CENT)
            direct[day, 'within_five_bp'] += int(relative_error <= RELATIVE_SCALE_TOLERANCE)
            direct[day, 'matches_raw_adjusted_provider'] += (
                secondary_close.quantize(CENT, rounding=ROUND_HALF_EVEN) ==
                chart_closes[day].quantize(CENT, rounding=ROUND_HALF_EVEN))
            if not matches_cents:
                same_basis_diff_issues.add(issue)
            if relative_error > RELATIVE_SCALE_TOLERANCE:
                with_scale_outside_tolerance.add(issue)
            basis_relative_error = None
            if source_basis is not None:
                basis_relative_error = abs(secondary_close * source_basis - anchor_based_close) / anchor_based_close
                indexed[day, 'observations'] += 1
                indexed[day, 'within_five_bp'] += int(basis_relative_error <= RELATIVE_SCALE_TOLERANCE)
            split_adjusted_match = None
            if factor is not None:
                split_rebased[day, 'observations'] += 1
                split_adjusted_match = abs(secondary_close * factor - anchor_based_close) / anchor_based_close <= RELATIVE_SCALE_TOLERANCE
                split_rebased[day, 'within_five_bp'] += int(split_adjusted_match)
            details.append({
                'date': day, 'security_id': issue, 'ticker': ticker, 'archive_ticker': row['archive_ticker'],
                'secondary_price': str(secondary_close), 'secondary_positive_reported_volume': secondary_volume,
                'direct_within_five_bp': relative_error <= RELATIVE_SCALE_TOLERANCE,
                'direct_same_rounded_cent': matches_cents,
                'known_split_restatement_within_five_bp': split_adjusted_match,
                'secondary_signal_rebased_within_five_bp': (
                    None if basis_relative_error is None else basis_relative_error <= RELATIVE_SCALE_TOLERANCE),
                'source_git_blob_sha': row['sha'], 'provider_sha256': record['sha256'],
            })

    assert set(actions) == with_scale_outside_tolerance
    report = {
        'scope': 'Secondary OHLCV only, dated CUSIP candidates on a predeclared calendar; no returns or portfolio calculation.',
        'source_commit': SOURCE_PIN, 'alias_evidence': ALIAS_FORM, 'alias_tickers': sorted(documented_aliases),
        'candidates': len(anchors), 'sessions': len(sessions), 'possible_issue_days': len(anchors) * len(sessions),
        'observations': len(details), 'quote_gaps_including_anchor': quote_gaps,
        'direct': {day: {kind: direct[day, kind] for kind in (
            'observations', 'same_rounded_cent', 'within_one_cent', 'within_five_bp', 'matches_raw_adjusted_provider')}
            for day in sessions},
        'anchor_basis_diagnostic_only': {day: {kind: indexed[day, kind] for kind in ('observations', 'within_five_bp')}
                                         for day in sessions},
        'documented_split_restatement_only': {
            day: {kind: split_rebased[day, kind] for kind in ('observations', 'within_five_bp')} for day in sessions
        },
        'basis_action_receipt_sha256': digest(basis_actions_path),
        'issues_with_direct_mismatch_at_cent': sorted(same_basis_diff_issues),
        'issues_with_direct_mismatch_above_five_bp': sorted(with_scale_outside_tolerance),
        'strict_execution_paths_established': 0,
        'source_daily_halt_or_fill_certified': False,
        'input_sha256': {str(path.relative_to(repo)): digest(path) for path in report_inputs},
        'witness_sha256': digest(witness_path),
    }
    return report, details


def main():
    arg = ArgumentParser(description=__doc__)
    arg.add_argument('--repo', type=Path, default=Path.cwd())
    arg.add_argument('--cfo-rows', type=Path, required=True)
    arg.add_argument('--witness', type=Path, required=True)
    arg.add_argument('--basis-actions', type=Path, required=True)
    arg.add_argument('--summary', type=Path)
    arg.add_argument('--details', type=Path)
    arg.add_argument('--check', action='store_true')
    args = arg.parse_args()
    report, details = process(args.repo.resolve(), args.cfo_rows, args.witness, args.basis_actions)
    if args.summary:
        payload = json.dumps(report, indent=2) + '\n'
        if args.check:
            assert args.summary.read_text() == payload
        else:
            args.summary.write_text(payload)
    if args.details:
        payload = json.dumps(details, separators=(',', ':')) + '\n'
        if args.check:
            assert args.details.read_text() == payload
        else:
            args.details.write_text(payload)
    print(report['candidates'], report['sessions'], report['observations'], report['quote_gaps_including_anchor'])
    print({k: report['direct'][k] for k in (ENTRY, END)})
    print('issues with relative error exceeding 5bp:', len(report['issues_with_direct_mismatch_above_five_bp']))
    print('documented split restatement matches:', sum(v['within_five_bp'] for v in report['documented_split_restatement_only'].values()),
          'of', sum(v['observations'] for v in report['documented_split_restatement_only'].values()))


if __name__ == '__main__':
    main()
