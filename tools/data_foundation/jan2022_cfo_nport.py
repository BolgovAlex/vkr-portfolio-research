"""Independently rerun January 2022 CUSIP/LEI CFO coverage using SEC N-PORT and published inputs."""

import gzip
import json
from argparse import ArgumentParser
from datetime import date, timedelta
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

import pandas as pd

from tools import s03_extension as original
from tools.stage_close.s03 import EXACT, ROOT, file_info, load_json, save_json


OUT = ROOT / 'research/completion'
DEFAULT_SOURCES = OUT / 'jan2022_sec_nport_holdings.json.gz'

SIGNAL = '2022-01-31'
CUTOFF = '2021-12-31'
S02 = ROOT / 'research/data_foundation/s02'
S03 = ROOT / 'research/data_foundation/s03'
PROVENANCE = S03 / 'provenance_development.parquet'
EXTENSION = ROOT / 'research/stages/s03/extension'
NPORT = original.S02 / 'source_manifest.json'
V1 = ROOT / 'data/release_v1/identity/issuer_links.csv'
ROSTER_COLUMNS = ['signal_date', 'security_id', 'signal_at_utc', 'membership_accession',
                  'membership_available_at_utc', 'issuer_name', 'ticker']
HISTORY_COLUMNS = ['signal_date', 'security_id', 'v1_cik', 'issuer_link_valid_from',
                   'issuer_link_valid_to_exclusive', 'membership_accession', 'membership_available_at_utc',
                   'issuer_name', 'known_wrong_successor', 'edgar_cik_conflict']


def raw_files():
    release = load_json(S02 / 'run.json')
    v1_provenance = load_json(S03 / 'verification.json')
    extension = load_json(EXTENSION / 'verification.json')
    inputs = [file_info(path) for path in (S02 / 'admissions.parquet', PROVENANCE, original.FACTS, V1,
                                         NPORT, EXTENSION / 'coverage.csv', original.IDENTITY_ADJUDICATIONS)]
    assert inputs[0]['sha256'] == release['outputs'][inputs[0]['path']]
    assert inputs[1] in v1_provenance['outputs']
    assert inputs[2] in extension['inputs']
    assert inputs[5] in extension['outputs']
    assert inputs[6] in extension['inputs']
    blocked = [item for item in extension['inputs'] if not (ROOT / item['path']).exists()]
    strict_parquet = next(row for row in extension['outputs'] if row['path'].endswith('reserved_provenance.parquet'))
    return inputs, blocked, strict_parquet


def input_frames():
    roster = pd.read_parquet(S02 / 'admissions.parquet', columns=ROSTER_COLUMNS,
                             filters=[('signal_date', '==', pd.Timestamp(SIGNAL))])
    assert roster.security_id.is_unique and roster.security_id.str.fullmatch(r'CUSIP\.[A-Z0-9*@#]{9}').all()
    assert roster.membership_available_at_utc.le(roster.signal_at_utc).all()
    history = pd.read_parquet(PROVENANCE, columns=HISTORY_COLUMNS, filters=[('signal_date', '<=', CUTOFF)])
    assert not history.duplicated(['signal_date', 'security_id']).any()
    bridge = pd.read_csv(V1, dtype={'issuer_cik': str})
    windows = set(bridge.loc[bridge.identity_admitted, ['issuer_cik', 'valid_from', 'valid_to_exclusive']]
                  .itertuples(index=False, name=None))
    history = history.loc[history.security_id.isin(roster.security_id) & history.v1_cik.notna()].copy()
    assert history.v1_cik.str.fullmatch(r'\d{10}').all()
    assert history.issuer_link_valid_from.le(history.signal_date).all()
    assert history.issuer_link_valid_to_exclusive.gt(history.signal_date).all()
    assert set(history[['v1_cik', 'issuer_link_valid_from', 'issuer_link_valid_to_exclusive']]
               .itertuples(index=False, name=None)) <= windows
    annual = pd.read_parquet(original.FACTS).rename(columns={'filed': 'source_filed', 'cfo_usd': 'numerator',
                                                           'assets_usd': 'denominator'})
    annual['version_id'] = annual.accession
    return roster, history, annual



def asof_time(record):
    following_day = (pd.Timestamp(record['filing_date']) + pd.Timedelta(days=1)).tz_localize('America/New_York').tz_convert('UTC')
    return max(following_day, pd.Timestamp(record['accepted_at_utc']))


def holding_rows(bundle, trusted_signal_time):
    record = json.loads(gzip.decompress(bundle.read_bytes()))
    extracted = {filing['accession']: filing for filing in record['filings']}
    assert len(extracted) == len(record['filings'])
    use = [entry for entry in load_json(NPORT)['nport'] if asof_time(entry) <= trusted_signal_time]
    result = []
    receipts = []
    for item in use:
        accession = item['accession']
        if accession not in extracted:
            continue
        raw = extracted[accession]
        assert raw['source'] == item['url'].rsplit('/', 1)[0] + f'/{accession}.txt'
        assert raw['submission_holdings'] >= 480
        frame = pd.DataFrame(raw['cusip_lei'], columns=['cusip', 'lei'])
        assert frame.cusip.is_unique and len(frame) >= 450
        assert frame.cusip.str.fullmatch(r'[A-Z0-9*@#]{8}[0-9]').all() and frame.cusip.ne('000000000').all()
        frame['security_id'] = 'CUSIP.' + frame.pop('cusip')
        frame['membership_accession'] = accession
        frame['holding_available_at'] = asof_time(item)
        frame['lei'] = frame.lei.where(frame.lei.map(original.valid_lei))
        result.append(frame)
        receipts.append({'accession': accession, 'filing_date': item['filing_date'], 'sec_submission_url': raw['source'],
                         'position_cusip_rows': len(frame), 'submission_holdings': raw['submission_holdings'],
                         'precompact_extraction_sha256': raw['precompact_extraction_sha256'],
                         'expected_primary_xml_sha256': item['sha256']})
    return pd.concat(result, ignore_index=True), receipts, [item['accession'] for item in use]


def run(bundle):
    inputs, blocked, archived_provenance = raw_files()
    roster, historical_v1, annual = input_frames()
    assert roster.signal_at_utc.nunique() == 1
    holdings, receipts, expected_filings = holding_rows(bundle, roster.signal_at_utc.iat[0])
    by_membership = ['security_id', 'membership_accession']
    assert not holdings.duplicated(by_membership).any()
    anchor_grid = historical_v1.loc[~historical_v1.known_wrong_successor].merge(
        holdings.dropna(subset=['lei']), on=by_membership, how='inner', validate='many_to_one',
    )
    anchor_grid = anchor_grid.rename(columns={'v1_cik': 'issuer_cik'})
    assert anchor_grid.signal_date.le(CUTOFF).all()
    # The original conflict test pools LEI evidence across all anchored CUSIPs, so add published non-roster anchors.
    other = pd.read_parquet(original.ROOT / 'research/data_foundation/s03/provenance_development.parquet',
                            columns=['signal_date', 'security_id', 'membership_accession', 'v1_cik',
                                     'issuer_link_valid_from', 'known_wrong_successor'],
                            filters=[('signal_date', '<=', CUTOFF)])
    other = other.loc[~other.known_wrong_successor & other.v1_cik.notna() & ~other.security_id.isin(roster.security_id)]
    other = other.merge(holdings.dropna(subset=['lei']), on=by_membership, how='inner', validate='many_to_one')
    other = other.rename(columns={'v1_cik': 'issuer_cik'})
    anchor_grid = pd.concat([anchor_grid, other], ignore_index=True)
    late = roster.merge(holdings, on=by_membership, how='left', validate='one_to_one')
    assert late.holding_available_at.notna().all()
    assert late.holding_available_at.eq(late.membership_available_at_utc).all()
    late['signal_date'] = SIGNAL
    late = late.sort_values('security_id').reset_index(drop=True)
    visible = annual.loc[annual.available_date.le(SIGNAL)]
    future = annual.loc[annual.available_date.gt(SIGNAL)].assign(cfo_to_assets=-999., numerator='-999999')
    result = original.select_rows(anchor_grid, late, holdings, visible)
    pd.testing.assert_frame_equal(result, original.select_rows(anchor_grid, late, holdings, pd.concat([visible, future])))
    keys = ['issuer_cik', 'report_accession', 'period_end', 'available_date']
    facts = visible.rename(columns={'cik': 'issuer_cik', 'accession': 'report_accession'})
    values = ['period_start', 'source_filed', 'numerator', 'denominator', 'source_sha256']
    result = result.merge(facts[keys+values].drop_duplicates(), how='left', on=keys, validate='many_to_one')
    exact = result.loc[result[EXACT].notna()]
    for row in exact.to_dict('records'):
        assert row['source_filed'] < SIGNAL and row['available_date'] <= SIGNAL
        assert date.fromisoformat(row['source_filed']) + timedelta(days=1) == date.fromisoformat(row['available_date'])
        assert float(Decimal(row['numerator']) / Decimal(row['denominator'])) == row[EXACT]
    result = result.merge(late[['security_id', 'ticker', 'signal_at_utc', 'membership_available_at_utc']],
                          on='security_id', validate='one_to_one')
    assert len(result) == len(roster) == 422
    csv = result.to_csv(index=False, lineterminator='\n')
    reference = pd.read_csv(EXTENSION / 'coverage.csv').set_index('signal_date').loc[SIGNAL].to_dict()
    counts = {'price_rows': len(result), 'linked_rows': int(result.issuer_cik.notna().sum()), 'cfo_rows': len(exact)}
    summary = {'signal': SIGNAL, 'scope': 'SEC N-PORT CUSIP/LEI and published prior v1 CIK, original annual fact selection',
               'original_archive_reproduced': False, 'raw_filing_bytes_hash_verified': False,
               'outcomes_read': False, 'counts': counts, 'original_aggregate_only': reference,
               'matches_original_aggregate': counts == reference, 'valid_signal_leis': int(late.lei.notna().sum()),
               'independent_exact_decimal_ratio_checks': len(exact), 'status_counts': result.status.value_counts().to_dict(),
               'future_filing_mutation_checked': True, 'sources': inputs, 'missing_original_inputs': blocked,
               'expected_original_provenance': archived_provenance,
               'code': [file_info(Path(original.__file__))],
               'extracted_sec_bundle': {'name': bundle.name, 'sha256': sha256(bundle.read_bytes()).hexdigest(),
                                        'bytes': bundle.stat().st_size},
               'sec_holdings_reports': receipts, 'expected_through_signal_reports': expected_filings,
               'sec_holding_history_complete': len(receipts) == len(expected_filings),
               'csv_sha256': sha256(csv.encode()).hexdigest()}
    return csv, summary


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--sources', default=DEFAULT_SOURCES, type=Path)
    parser.add_argument('--output', default=OUT, type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    csv, summary = run(args.sources)
    rows = args.output / 'jan2022_cfo_nport.csv'
    receipt = args.output / 'jan2022_cfo_nport.json'
    if args.check:
        assert rows.read_bytes() == csv.encode()
        assert load_json(receipt) == summary
    else:
        rows.write_text(csv, encoding='utf-8')
        save_json(receipt, summary)
    print(summary['counts'], summary['original_aggregate_only'], summary['status_counts'])
    print('Filing sources', len(summary['sec_holdings_reports']), 'of', len(summary['expected_through_signal_reports']))


if __name__ == '__main__':
    main()
