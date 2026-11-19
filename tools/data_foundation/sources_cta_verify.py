"""Independently check the frozen S04 CTA results from the published tables."""

from collections import Counter, defaultdict
import csv
from decimal import Decimal
import gzip
import hashlib
import json
from pathlib import Path


OUT = Path(__file__).resolve().parents[2] / 'research/data_foundation/sources'


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def digest_bytes(archive):
    return hashlib.sha256(archive).hexdigest()


def verify_mode(mode):
    reference = read_json(OUT / f'cta_summary_{mode}.json')
    assert reference['status'] == 'executed' and not reference['errors']
    for date, entry in reference['downloaded'].items():
        folder = OUT / 'cta_snapshots'
        raw = gzip.decompress((folder / f'{date}.csv.gz').read_bytes())
        assert digest_bytes(raw) == entry['subset_sha256']
        assert len(raw.splitlines()) == entry['retained_count'] + 2
        assert entry['retained_count'] > 0 and date <= '2021-12-31'
        assert len(entry['sha256']) == 64 and entry['http_status'] == 200
    with gzip.open(OUT / f'cta_summary_{mode}_rows.csv.gz', 'rt', encoding='utf-8', newline='') as source:
        rows = list(csv.DictReader(source))
    keys = {(row['signal_date'], row['security_id'], row['next_scheduled_session']) for row in rows}
    assert len(keys) == len(rows) == reference['joined_keys']
    months = defaultdict(list)
    for row in rows:
        months[row['next_scheduled_session']].append(row)
    assert set(months) == set(reference['downloaded'])
    with (OUT / f'cta_summary_{mode}_coverage.csv').open(newline='', encoding='utf-8') as source:
        coverage = list(csv.DictReader(source))
    for summary in coverage:
        date_rows = months[summary['next_scheduled_session']]
        assert len(date_rows) == int(summary['eligible'])
        for column, field in (('consolidated', 'cta_consolidated_close_usd'), ('primary_open', 'cta_primary_open_usd'),
                              ('primary_close', 'cta_primary_close_usd')):
            assert sum(bool(row[field]) for row in date_rows) == int(summary[column])
    with (OUT / 'cta_index_development.csv').open(newline='', encoding='utf-8') as source:
        available = [row['session'] for row in csv.DictReader(source) if row['s04_next_scheduled_session'] == 'True']
    if mode == 'all':
        assert sorted(months) == sorted(available) and len(available) == 96
        assert len({day[:7] for day in available}) == len(available)
    for comparison, expected in reference['comparisons'].items():
        left, right = comparison.split('__')
        amounts = [abs(Decimal(row[left]) - Decimal(row[right])) for row in rows if row[left] and row[right]]
        observed = {'pairs': len(amounts), 'within_cent': sum(amount <= Decimal('0.01') for amount in amounts),
                    'above_one_usd': sum(amount > 1 for amount in amounts)}
        assert observed == expected, (comparison, observed, expected)
    return {'dates': len(months), 'joined_keys': len(rows), 'first': min(months), 'last': max(months),
            'schemas': dict(Counter(entry['schema'] for entry in reference['downloaded'].values())),
            'earliest_primary': min(day for day, date_rows in months.items()
                                    if any(row['cta_primary_close_usd'] for row in date_rows)),
            'consolidated_count': sum(bool(row['cta_consolidated_close_usd']) for row in rows),
            'primary_close_count': sum(bool(row['cta_primary_close_usd']) for row in rows),
            'consolidated_width': [min(int(row['consolidated']) for row in coverage),
                                   max(int(row['consolidated']) for row in coverage)],
            'day_width_at_least_200': sum(int(row['consolidated']) >= 200 for row in coverage),
            'primary_close_keys_without_proxy': sum(bool(row['cta_primary_close_usd']) and not row['proxy_close_usd']
                                                    for row in rows),
            'consolidated_close_keys_without_proxy': sum(bool(row['cta_consolidated_close_usd'])
                                                         and not row['proxy_close_usd'] for row in rows),
            'more_than_one_consolidated_price_iteration': sum(int(row['cta_consolidated_price_iterations']) > 1
                                                             for row in rows),
            'comparisons': reference['comparisons']}


def main():
    metrics = {mode: verify_mode(mode) for mode in ('pilot', 'all')}
    receipt = read_json(OUT / 'cta_terminal_case_receipt.json')
    assert receipt['status'] == 'executed'
    with (OUT / 'cta_terminal_case_results.csv').open(newline='', encoding='utf-8') as source:
        terminal = {(row['session_date'], row['source_symbol']): row for row in csv.DictReader(source)}
    jci = terminal['2016-09-01', 'JCI']
    assert Decimal(jci['nyse_participant_last']) == Decimal(jci['cta_consolidated_close_raw']) == Decimal('45.04')
    assert Decimal(receipt['JCI_cash_in_lieu']['gross_reference_cash_usd']) == Decimal('598.6028')
    assert not terminal['2017-02-27', 'SE']['cta_consolidated_close_usd']
    metrics['terminal_controls'] = {'dates': receipt['dates'], 'rows': len(terminal),
                                    'jci_checked_close_usd': '45.04', 'jci_checked_gross_usd': '598.6028'}
    metrics['status'] = 'passed'
    metrics['code_sha256'] = digest_bytes(Path(__file__).read_bytes())
    (OUT / 'cta_verification.json').write_text(json.dumps(metrics, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(metrics, indent=2))


if __name__ == '__main__':
    main()
