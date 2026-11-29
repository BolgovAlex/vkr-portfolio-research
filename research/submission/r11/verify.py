"""Пересчитать М05 и сверить доказательства R11 из чистой распаковки."""

from argparse import ArgumentParser
from datetime import datetime
from decimal import Decimal
import gzip
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

from build import APPENDIX, DEFENSE, HERE, REPLAY


ROOT = HERE.parents[1]
POST = ROOT / REPLAY
RESEARCH = POST / 'research'


def run(cwd, *arguments, capture=False):
    return subprocess.run([sys.executable, '-B', *arguments], cwd=cwd,
                          stdout=subprocess.PIPE if capture else None, check=True).stdout


def read(path):
    return json.loads(path.read_bytes())


def verify_m05():
    for width in (21, 63):
        for count in (59, 299):
            run(POST, '-m', 'tools.s09.m05_policy_year_scale_audit', '--check',
                '--width', str(width), '--count', str(count))
    result = run(POST, '-m', 'tools.s09.m05_policy_year_joint_check', capture=True)
    receipt = RESEARCH / 'completion/m05_policy_year_scale/joint_limits.json'
    assert result == receipt.read_bytes(), receipt
    joint = json.loads(result)
    assert joint['paths_per_law'] == 299 and len(joint['components']) == 20
    assert joint['all_limits_confirmed'] is False
    failures = [row for row in joint['components'] if not row['passes']]
    assert [(row['block_sessions'], row['policy'], row['exceedances']) for row in failures] == [(63, 'equal', 1)]
    print(f"М05: два закона по 299 путей, p = {joint['joint_p_value']:.5f}", flush=True)


def verify_s02_receipt():
    report = read(RESEARCH / 's02_extension_1990/yahoo_nominal_probe.json')
    assert (report['unchanged_johnbrick_rows'], report['compared_signals']) == (566938, 39)
    gis = report['yahoo']['GIS']
    assert gis['permno'] == 17144 and list(gis['windows']) == ['1996-01-31', '1996-02-29']
    for window in gis['windows'].values():
        assert window['sessions'] == window['restored_close_matches'] == 253
        assert window['cmu_days'] == window['cmu_all_prices_match'] == window['cmu_volume_matches'] == 252
    minutes = report['gis_gap_minute_rows']
    assert [(row['cutoff_minutes_after_close'], row['volume']) for row in minutes] == [
        (0, 571700), (1, 571900), (5, 578500), (15, 578600),
    ]


def verify_s03_receipts(raw_logs):
    sec = RESEARCH / 's03_sec_quarter_audit'
    timing = sec / 'filing_time/filing_time_rows.json.gz'
    evidence = sec / 'public_edgar_logs/fulltext.json.gz'
    report = json.loads(gzip.decompress(evidence.read_bytes()))
    assert report['timing_bundle_sha256'] == sha256(timing.read_bytes()).hexdigest()
    assert (report['bridge_keys'], report['bridge_uses']) == (2587, 27424)
    rows = json.loads(gzip.decompress(timing.read_bytes()))['rows']
    index = {(int(row['cik']), row['accession']): row for row in rows}
    assert len(index) == 2587 and sum(row['uses'] for row in rows) == 27424
    assert [(a['candidates'], a['matched'], a['matched_uses']) for a in report['audits']] == [
        (114, 103, 1123), (73, 2, 14),
    ]
    for audit, status in zip(report['audits'], (200, None), strict=True):
        assert audit['matched'] == len(audit['records'])
        assert audit['matched_uses'] == sum(row['uses'] for row in audit['records'])
        eligible = [row for row in rows if row['accepted_local'][:10] <= audit['archive_date'] <= row['first_signal']]
        assert (audit['candidates'], audit['candidate_uses']) == (len(eligible), sum(row['uses'] for row in eligible))
        for match in audit['records']:
            timing_row = index[(match['cik'], match['accession'])]
            assert match['uses'] == timing_row['uses'] and match['signal_utc'] == timing_row['first_signal_utc']
            assert datetime.fromisoformat(match['event_utc_upper_bound']) < datetime.fromisoformat(match['signal_utc'])
            assert match['status'] == status
    if raw_logs is not None:
        reproduced = run(POST, '-m', 'tools.repro.audit_s03_edgar_fulltext',
                         '--raw-dir', str(raw_logs.resolve()), capture=True)
        assert reproduced == gzip.decompress(evidence.read_bytes()), evidence
        print('S03: полный пересчет по двум журналам SEC совпал', flush=True)


def verify_arca_receipts():
    arca = RESEARCH / 'algorithm_growth/auction_arca_development'
    base = read(arca / 'verification.json')
    report = read(arca / 'venue_scope.json')
    assert base['download']['sha256'] == report['arca_sha256']
    trades = {entry['symbol']: entry['events'][0] for entry in base['replay']['positive_by_symbol']}
    assert len(trades) == len(report['records']) == report['arca_non_primary_crosses'] == 8
    pairs = differences = 0
    for row in report['records']:
        event = trades[row['symbol']]
        assert (row['cross_id'], row['arca_auction_price_usd'], row['arca_auction_shares']) == (
            event['cross_id'], event['price'], event['volume'],
        )
        assert row['source_market_id'] == '3' and row['listing_exchange_code'] == 'Q'
        chart = row['nasdaq_chart_daily_close_usd']
        if chart is not None:
            pairs += 1
            difference = Decimal(row['arca_auction_price_usd']) - Decimal(chart)
            assert difference == Decimal(row['arca_minus_chart_usd'])
            differences += difference != 0
    assert report['chart_pairs'] == pairs == 7
    assert report['chart_price_differences'] == differences == 6


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--edgar-logs', type=Path, help='Каталог с двумя исходными ZIP SEC')
    args = parser.parse_args()
    run(ROOT, 'checks/r10_build/verify.py')
    manifest = read(HERE / 'manifest.json')
    assert sha256((ROOT / APPENDIX).read_bytes()).hexdigest() == manifest['release_appendix']['sha256']
    defense = manifest['release_defense_note']
    paragraph, = (item.rstrip('\n').encode() for item in (ROOT / DEFENSE).read_text().split('\n\n')
                  if item.startswith(defense['heading']))
    assert sha256(paragraph).hexdigest() == defense['paragraph_sha256']
    verify_m05()
    verify_s02_receipt()
    verify_s03_receipts(args.edgar_logs)
    verify_arca_receipts()
    print('R11: унаследованные проверки R10, пересчет М05 и сверка сохраненных доказательств S02, S03 и Arca пройдены')


if __name__ == '__main__':
    main()
