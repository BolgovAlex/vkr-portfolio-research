"""Compare published closing auction volumes with the frozen S09 exit panel."""

from argparse import ArgumentParser
import csv
from decimal import Decimal
from hashlib import file_digest
from io import TextIOWrapper
import json
from pathlib import Path
from zipfile import ZipFile

from research.algorithm_growth.round6.exit_close_references import run as exits
from research.algorithm_growth.round6.hsic_forward_split import run as hsic


HERE = Path(__file__).resolve().parent
SOURCE = 'https://www.dropbox.com/s/q6cccdk5vbbqg2a/auction_data.zip?dl=1'
SOURCE_SHA256 = 'eef83d35706d175e98498d0b3bdc17f84f068768bb0cbfc73515b563a7428fd3'
START, END = '2010-01-04', '2018-12-31'
CROSSSTATS = HERE.parent / 'nasdaq_exit_volume/exit_volume.csv'
COLUMNS = ['date', 'permno', 'svol_3:55-4:00', 'svol_auc', 'd_auc_400']


def digest(path):
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


def dated_permnos(panel, reference):
    with reference.open(newline='', encoding='utf-8') as source:
        spans = list(csv.DictReader(source))
    mapped, unresolved = {}, []
    for (day, ticker), row in sorted(panel.items()):
        identities = {int(span['permno']) for span in spans
                      if ticker in span['ticker_variants'].split(', ')
                      and span['start'] <= row['signal_date'] < day <= span['end']}
        key = {'date': day, 'symbol': ticker, 'security_id': row['security_id']}
        if len(identities) != 1:
            unresolved.append(key)
            continue
        identity = identities.pop()
        if (day, identity) in mapped:
            raise ValueError('Two exit securities map to the same auction key')
        mapped[day, identity] = {**key, 'permno': identity}
    return mapped, unresolved


def auction_rows(path, selected):
    found, dates, row_count = {}, set(), 0
    with ZipFile(path) as archive, archive.open('auction_data.csv') as file:
        reader = csv.DictReader(TextIOWrapper(file, encoding='utf-8-sig', newline=''))
        if reader.fieldnames != COLUMNS:
            raise ValueError('Unexpected columns in the author archive')
        for row in reader:
            row_count += 1
            day = row['date']
            dates.add(day)
            key = day, int(row['permno'])
            if key not in selected:
                continue
            if key in found:
                raise ValueError('Duplicate date and PERMNO in the author archive')
            volume = Decimal(row['svol_auc']) if row['svol_auc'] else None
            if volume is not None and (volume < 0 or volume != volume.to_integral_value()):
                raise ValueError('Auction volume must be a whole nonnegative share count')
            found[key] = int(volume) if volume is not None else None
    if (min(dates), max(dates)) != (START, END):
        raise ValueError('Author archive dates changed')
    return found, dates, row_count


def audit(source, wrds):
    if digest(source) != SOURCE_SHA256:
        raise ValueError('The original author archive SHA-256 differs')
    protocol, inputs = hsic.coverage_inputs()
    inputs['split_terms'] += (hsic.TERMS,)
    snapshot = hsic.COVERAGE.run(hsic.ROOT, protocol, **inputs)
    gaps = set(map(tuple, snapshot['missing_off_roster_trade_states']))
    calendar_gaps = {key for key in gaps if START <= key[0] <= END}
    panel = exits.candidates(calendar_gaps)
    mapped, unlinked = dated_permnos(panel, wrds)
    volumes, dates, count = auction_rows(source, mapped)
    cross_stats = {(row['date'], row['security_id']): int(row['closing_cross_shares'])
                   for row in exits.apa.rows(CROSSSTATS) if row['listing_market'] == 'Q'}
    exchange_close = {(row['date'], row['security_id'])
                      for row in json.loads(exits.RESULT.read_text())['observed_exchange_close_references']}
    rows, positive = [], set()
    for key, record in sorted(mapped.items()):
        pair = record['date'], record['security_id']
        volume = volumes.get(key)
        if volume is not None and volume > 0:
            positive.add(pair)
        rows.append({**record, 'author_session_present': key[0] in dates,
                     'author_key_present': key in volumes, 'primary_auction_shares': volume,
                     'nasdaq_crossstats_shares': cross_stats.get(pair),
                     'nyse_primary_price_also_observed': pair in exchange_close})
    bounds = exits.state_gap_lower_bounds(snapshot['windows'], positive)
    return {
        'source': {'url': SOURCE, 'sha256': SOURCE_SHA256, 'bytes': source.stat().st_size,
                   'stock_days': count, 'sessions': len(dates), 'first': START, 'last': END},
        'wrds_mapping_sha256': digest(wrds),
        'comparison_sha256': {str(path.relative_to(hsic.ROOT)): digest(path)
                              for path in (CROSSSTATS, exits.RESULT, exits.EXITS)},
        'strict_status_gaps': len(gaps), 'gaps_in_source_date_range': len(calendar_gaps),
        'gaps_on_observed_author_dates': sum(day in dates for day, _ in calendar_gaps),
        'checked_exit_candidates': len(panel), 'identity_matches': len(mapped),
        'positive_primary_auction_records': len(positive),
        'positive_records_with_nasdaq_crossstats': len(positive & cross_stats.keys()),
        'exact_crossstats_matches': sum(row['primary_auction_shares'] == row['nasdaq_crossstats_shares']
                                       for row in rows if row['nasdaq_crossstats_shares'] is not None),
        'positive_records_with_nyse_primary_price': len(positive & exchange_close),
        'remaining_gaps_if_all_positive_records_resolve_status': len(gaps - positive),
        'minimum_entry_supported_window_gaps_if_all_positive_records_resolve_status': min(bounds.values()),
        'strict_windows_supported': snapshot['counts_by_layers']['continuity_and_cash'][
            'conservative_inventory_support_complete'],
        'status_or_fill_records_added': 0, 'unlinked_candidates': unlinked, 'rows': rows,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--source', required=True, type=Path)
    parser.add_argument('--wrds', required=True, type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    data = audit(args.source, args.wrds)
    payload = json.dumps(data, indent=2, ensure_ascii=False) + '\n'
    output = HERE / 'result.json'
    if args.check:
        if payload != output.read_text():
            raise SystemExit('Published auction volume audit differs')
    else:
        output.write_text(payload)
    print(data['positive_primary_auction_records'], data['strict_status_gaps'])


if __name__ == '__main__':
    main()
