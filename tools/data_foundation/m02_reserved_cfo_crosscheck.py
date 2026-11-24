"""Replay 24 months of CFO/Assets with published S02, SEC N-PORT CUSIP/LEI, and frozen annual facts."""

from argparse import ArgumentParser
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

import pandas as pd

from tools import s03_extension as extension
from tools.data_foundation import jan2022_cfo_nport as january
from tools.data_foundation import m02_reserved_fundamental as coverage
from tools.stage_close.s03 import EXACT, ROOT, file_info, load_json, save_json


OUT = ROOT / 'research/completion/m02_reserved_cfo_crosscheck'
SOURCES = OUT / 'nport_holdings.json.gz'
START = pd.Timestamp('2022-01-01')
END = pd.Timestamp('2023-12-31')
MUTATION_DATES = {'2022-01-31', '2022-06-30', '2023-12-29'}


def annual_facts():
    columns = ['cik', 'accession', 'period_start', 'period_end', 'filed', 'available_date', 'cfo_usd', 'assets_usd',
               'cfo_to_assets', 'source_sha256']
    facts = pd.read_parquet(extension.FACTS, columns=columns).rename(
        columns={'filed': 'source_filed', 'cfo_usd': 'numerator', 'assets_usd': 'denominator'},
    )
    facts['version_id'] = facts.accession
    assert facts.available_date.eq((pd.to_datetime(facts.source_filed) + pd.Timedelta(days=1)).dt.strftime('%Y-%m-%d')).all()
    return facts


def historical_anchors(holdings):
    columns = ['signal_date', 'security_id', 'v1_cik', 'issuer_link_valid_from', 'issuer_link_valid_to_exclusive',
               'membership_accession', 'membership_available_at_utc', 'known_wrong_successor']
    history = pd.read_parquet(january.PROVENANCE, columns=columns, filters=[('signal_date', '<=', january.CUTOFF)])
    assert not history.duplicated(['signal_date', 'security_id']).any()
    anchors = history.loc[history.v1_cik.notna() & ~history.known_wrong_successor].rename(columns={'v1_cik': 'issuer_cik'})
    anchors = anchors.merge(holdings.dropna(subset=['lei']), on=['membership_accession', 'security_id'],
                            how='inner', validate='many_to_one')
    assert anchors.holding_available_at.eq(anchors.membership_available_at_utc).all()
    assert anchors.issuer_link_valid_from.le(anchors.signal_date).all()
    assert anchors.issuer_link_valid_to_exclusive.gt(anchors.signal_date).all()
    bridge = pd.read_csv(january.V1, dtype={'issuer_cik': str})
    intervals = set(bridge.loc[bridge.identity_admitted, ['issuer_cik', 'valid_from', 'valid_to_exclusive']]
                    .itertuples(index=False, name=None))
    assert set(anchors[['issuer_cik', 'issuer_link_valid_from', 'issuer_link_valid_to_exclusive']]
               .itertuples(index=False, name=None)) <= intervals
    return anchors


def run(source):
    source_receipts, missing_original, expected_original = january.raw_files()
    published_receipt = file_info(coverage.PUBLISHED)
    assert published_receipt in load_json(january.S03 / 'verification.json')['outputs']
    january_csv_receipt = file_info(coverage.JANUARY_ROWS)
    assert january_csv_receipt['sha256'] == load_json(coverage.JANUARY_RECEIPT)['csv_sha256']
    roster, published = coverage.admissions_and_counts()
    roster = roster.loc[roster.signal_date.between(START, END)].copy()
    published = published.loc[START:END]
    last_at = roster.signal_at_utc.max()
    holdings, holdings_receipts, expected_filings = january.holding_rows(source, last_at)
    anchors = historical_anchors(holdings)
    late = roster.merge(holdings, on=['membership_accession', 'security_id'], how='left', validate='many_to_one')
    assert late.holding_available_at.eq(late.membership_available_at_utc).all()
    assert late.holding_available_at.le(late.signal_at_utc).all()
    facts = annual_facts()
    seen_ciks = anchors.issuer_cik.unique()
    facts = facts.loc[facts.cik.isin(seen_ciks)]
    selections, monthly = [], []
    for signal, group in late.groupby('signal_date', sort=True):
        text = signal.date().isoformat()
        group = group.assign(signal_date=text).sort_values('security_id')
        seen = holdings.loc[holdings.holding_available_at.le(group.signal_at_utc.iloc[0])]
        visible = facts.loc[facts.available_date.le(text)]
        result = extension.select_rows(anchors, group, seen, visible)
        if text in MUTATION_DATES:
            future = facts.loc[facts.available_date.gt(text)].assign(cfo_to_assets=-999., numerator='-999999')
            later_holdings = holdings.loc[holdings.holding_available_at.gt(group.signal_at_utc.iloc[0])].assign(lei='FUTURE_MUTATION')
            mutated = extension.select_rows(anchors, group, pd.concat([seen, later_holdings]), pd.concat([visible, future]))
            pd.testing.assert_frame_equal(result, mutated)
        reported = published.loc[signal]
        observed = int(result[EXACT].notna().sum())
        linked = int(result.issuer_cik.notna().sum())
        monthly.append({'signal_date': text, 'membership_accession': group.membership_accession.iloc[0],
                        's02_price_keys': len(result), 'replayed_linked_rows': linked, 'published_linked_rows': int(reported.linked),
                        'replayed_cfo_rows': observed, 'published_cfo_rows': int(reported.cfo_rows),
                        'cfo_rows_delta': observed - int(reported.cfo_rows)})
        selections.append(result)

    result = pd.concat(selections, ignore_index=True)
    assert len(result) == len(roster) and not result.duplicated(['signal_date', 'security_id']).any()
    assert result[EXACT].notna().eq(result.status.eq('observed_asof_in_saved_snapshot')).all()
    fact_keys = ['issuer_cik', 'report_accession', 'period_end', 'available_date']
    details = facts.rename(columns={'cik': 'issuer_cik', 'accession': 'report_accession'})
    details = details[fact_keys + ['period_start', 'source_filed', 'numerator', 'denominator', 'source_sha256']].drop_duplicates()
    result = result.merge(details, on=fact_keys, how='left', validate='many_to_one')
    observed = result.loc[result[EXACT].notna()]
    assert observed.source_filed.lt(observed.signal_date).all() and observed.available_date.le(observed.signal_date).all()
    for n, d, value in observed[['numerator', 'denominator', EXACT]].itertuples(index=False, name=None):
        assert float(Decimal(n) / Decimal(d)) == value
    month = pd.DataFrame(monthly)
    saved_jan = pd.read_csv(coverage.JANUARY_ROWS, dtype={'issuer_cik': str}, float_precision='round_trip')
    check_keys = ['security_id', 'lei', 'issuer_cik', 'report_accession', 'period_end', 'available_date', 'status', EXACT]
    replayed_jan = result.loc[result.signal_date.eq(january.SIGNAL), check_keys].reset_index(drop=True)
    pd.testing.assert_frame_equal(replayed_jan.convert_dtypes(), saved_jan[check_keys].convert_dtypes())
    csv = month.to_csv(index=False, lineterminator='\n')
    row_csv = result.to_csv(index=False, lineterminator='\n')
    month_matches = month.replayed_linked_rows.eq(month.published_linked_rows) & month.replayed_cfo_rows.eq(month.published_cfo_rows)
    summary = {
        'scope': 'Independent replay of the first 24 reserved S02 signals with updated SEC CUSIP/LEI and original CFO version selection',
        'first_signal': month.signal_date.iat[0], 'last_signal': month.signal_date.iat[-1], 'signals': len(month),
        's02_price_keys': len(result), 'linked_rows': int(result.issuer_cik.notna().sum()),
        'published_linked_rows': int(month.published_linked_rows.sum()), 'observed_cfo_rows': len(observed),
        'published_cfo_rows': int(month.published_cfo_rows.sum()), 'monthly_aggregate_matches': int(month_matches.sum()),
        'cfo_rows_per_month_min_max': [int(month.replayed_cfo_rows.min()), int(month.replayed_cfo_rows.max())],
        'independent_decimal_ratio_checks': len(observed), 'future_filing_and_holding_mutations': sorted(MUTATION_DATES),
        'missing_sec_holdings_extracts': sorted(set(expected_filings) - {record['accession'] for record in holdings_receipts}),
        'sec_holdings_extracts': holdings_receipts, 'original_cfo_archive_byte_verified': False, 'outcomes_read': False,
        'missing_original_inputs': missing_original, 'expected_original_output': expected_original,
        'status_counts': result.status.value_counts().to_dict(),
        'january_published_row_fields_matched': check_keys,
        'source_receipts': [*source_receipts, published_receipt, january_csv_receipt, file_info(coverage.JANUARY_RECEIPT)],
        'code_receipts': [file_info(Path(module.__file__)) for module in (coverage, january, extension)],
        'holdings_bundle': {'name': source.name, 'bytes': source.stat().st_size, 'sha256': sha256(source.read_bytes()).hexdigest()},
        'monthly_csv_sha256': sha256(csv.encode()).hexdigest(), 'reconstructed_rows_csv_sha256': sha256(row_csv.encode()).hexdigest(),
    }
    return csv, row_csv, summary


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--sources', type=Path, default=SOURCES)
    parser.add_argument('--output', type=Path, default=OUT)
    parser.add_argument('--rows-output', type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    csv, row_csv, summary = run(args.sources)
    monthly = args.output / 'by_month.csv'
    receipt = args.output / 'summary.json'
    if args.check:
        assert monthly.read_bytes() == csv.encode()
        assert load_json(receipt) == summary
        if args.rows_output:
            assert args.rows_output.read_bytes() == row_csv.encode()
    else:
        args.output.mkdir(parents=True, exist_ok=True)
        monthly.write_text(csv, encoding='utf-8')
        save_json(receipt, summary)
        if args.rows_output:
            args.rows_output.write_text(row_csv, encoding='utf-8')
    print({key: summary[key] for key in ('signals', 's02_price_keys', 'linked_rows', 'observed_cfo_rows',
                                        'monthly_aggregate_matches', 'missing_sec_holdings_extracts')})


if __name__ == '__main__':
    main()
