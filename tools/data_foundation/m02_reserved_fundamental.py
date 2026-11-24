"""Audit dated CFO/Assets coverage and outstanding sources in the reserved M02 block."""

import argparse
import gzip
import hashlib
import json
from decimal import Decimal
from pathlib import Path

import pandas as pd

from tools import s03_extension as extension
from tools.data_foundation import jan2022_cfo_nport as january
from tools.stage_close.s03 import EXACT, ROOT, file_info, latest_exact, load_json, save_json


OUT = ROOT / 'research/completion'
START, END = pd.Timestamp('2022-01-01'), pd.Timestamp('2025-12-31')
MIN_MONTHS, WIDTH = 24, 200
ADMISSIONS = january.S02 / 'admissions.parquet'
PUBLISHED = january.S03 / 'reserved_fundamental_coverage.csv'
ARCHIVED = january.EXTENSION / 'coverage.csv'
JANUARY_ROWS = OUT / 'jan2022_cfo_nport.csv'
JANUARY_RECEIPT = OUT / 'jan2022_cfo_nport.json'
SESSIONS = ROOT / 'data/long_history/market/sessions.csv'


def admissions_and_counts():
    columns = ['signal_date', 'security_id', 'signal_at_utc', 'membership_accession', 'membership_available_at_utc',
               'source_release', 'ticker_known_at_utc', 'cusip_known_at_utc', 'warmup_sessions']
    roster = pd.read_parquet(ADMISSIONS, columns=columns, filters=[('signal_date', '>=', START), ('signal_date', '<=', END)])
    assert not roster.duplicated(['signal_date', 'security_id']).any()
    assert roster.security_id.str.fullmatch(r'CUSIP\.[A-Z0-9*@#]{9}').all() and roster.warmup_sessions.ge(253).all()
    for source_time in ('membership_available_at_utc', 'ticker_known_at_utc', 'cusip_known_at_utc'):
        assert roster[source_time].notna().all() and roster[source_time].le(roster.signal_at_utc).all()
    calendar = pd.read_csv(SESSIONS, usecols=['date', 'is_month_end', 'signal_at_utc'], parse_dates=['date'])
    calendar = calendar.loc[calendar.is_month_end & calendar.date.between(START, END)].set_index('date', verify_integrity=True)
    calendar['signal_at_utc'] = pd.to_datetime(calendar.signal_at_utc, utc=True, format='mixed')
    assert roster.signal_at_utc.eq(roster.signal_date.map(calendar.signal_at_utc)).all()

    published = pd.read_csv(PUBLISHED, parse_dates=['signal_date']).set_index('signal_date', verify_integrity=True)
    archived = pd.read_csv(ARCHIVED, parse_dates=['signal_date']).set_index('signal_date', verify_integrity=True)
    assert published.index.equals(archived.index) and published.index.equals(calendar.index)
    assert roster.groupby('signal_date').size().eq(published.s02_admitted).all()
    assert published.s02_admitted.eq(published.extension_keys).all() and published.extension_keys.eq(archived.price_rows).all()
    assert published.linked.eq(archived.linked_rows).all() and published.cfo_rows.eq(archived.cfo_rows).all()
    assert published.cfo_rows.le(published.linked).all() and published.linked.le(published.extension_keys).all()
    assert published.index.to_period('M').equals(pd.period_range(START, END, freq='M', name='signal_date'))
    return roster, published


def filing_plan():
    manifest = load_json(january.NPORT)
    by_accession = {row['accession']: row for row in manifest['nport']}
    assert len(by_accession) == len(manifest['nport']) and manifest['cik'] == '0000884394'
    bundle = json.loads(gzip.decompress(january.DEFAULT_SOURCES.read_bytes()))
    extracted = {row['accession']: row for row in bundle['filings']}
    receipt = load_json(JANUARY_RECEIPT)
    assert file_info(january.DEFAULT_SOURCES)['sha256'] == receipt['extracted_sec_bundle']['sha256']
    assert extracted.keys() == {row['accession'] for row in receipt['sec_holdings_reports']}
    lookup = {}
    for accession, row in by_accession.items():
        availability = january.asof_time(row)
        if availability.date() > END.date():
            continue
        status = 'holdings_extract_available' if accession in extracted else 'filing_held_positions_outstanding'
        if accession in extracted:
            assert extracted[accession]['source'] == row['url'].rsplit('/', 1)[0] + f'/{accession}.txt'
        primary_xml = ROOT / row['file']
        if primary_xml.exists():
            receipt = file_info(primary_xml)
            assert receipt['sha256'] == row['sha256'] and receipt['bytes'] == row['bytes']
            status = 'original_xml_verified'
        lookup[accession] = {
            'accession': accession, 'report_date': row['report_date'], 'filing_date': row['filing_date'],
            'available_at_utc': availability, 'status': status, 'original_path': row['file'],
            'primary_xml_url': row['url'], 'primary_xml_sha256': row['sha256'], 'primary_xml_bytes': row['bytes'],
            'complete_submission_url': row['url'].rsplit('/', 1)[0] + f'/{accession}.txt',
            'membership_months': [],
        }
    return lookup


def january_anchors():
    receipt = load_json(JANUARY_RECEIPT)
    assert file_info(JANUARY_ROWS)['sha256'] == receipt['csv_sha256']
    rows = pd.read_csv(JANUARY_ROWS, dtype=str, usecols=['signal_date', 'security_id', 'issuer_cik', 'anchor_signal_date',
                                                       'anchor_accession', 'membership_accession', EXACT])
    assert rows.signal_date.eq(january.SIGNAL).all() and rows.security_id.is_unique
    assert len(rows) == receipt['counts']['price_rows'] and int(rows[EXACT].notna().sum()) == receipt['counts']['cfo_rows']
    linked = rows.loc[rows.issuer_cik.notna()].copy()
    history = pd.read_parquet(january.PROVENANCE, columns=['security_id', 'signal_date', 'membership_accession', 'v1_cik',
                                                          'issuer_link_valid_from', 'known_wrong_successor'],
                              filters=[('signal_date', '<=', january.CUTOFF)])
    history = history.loc[history.v1_cik.notna() & ~history.known_wrong_successor].rename(
        columns={'signal_date': 'anchor_signal_date', 'membership_accession': 'anchor_accession', 'v1_cik': 'issuer_cik'},
    )
    keys = ['security_id', 'anchor_signal_date', 'anchor_accession', 'issuer_cik']
    matched = linked.merge(history[keys + ['issuer_link_valid_from']], on=keys, how='left', validate='one_to_one')
    assert matched.issuer_link_valid_from.notna().all() and len(matched) == receipt['counts']['linked_rows']
    return matched.set_index('security_id', verify_integrity=True)


def asof_facts(anchors):
    columns = ['cik', 'accession', 'period_start', 'period_end', 'filed', 'available_date', 'cfo_usd', 'assets_usd', 'cfo_to_assets']
    facts = pd.read_parquet(extension.FACTS, columns=columns, filters=[('available_date', '<=', END.date().isoformat())])
    facts = facts.loc[facts.cik.isin(anchors.issuer_cik)].rename(
        columns={'filed': 'source_filed', 'cfo_usd': 'numerator', 'assets_usd': 'denominator'},
    )
    facts['version_id'] = facts.accession
    assert facts.available_date.eq((pd.to_datetime(facts.source_filed) + pd.Timedelta(days=1)).dt.strftime('%Y-%m-%d')).all()
    return {cik: tuple(group.itertuples(index=False)) for cik, group in facts.groupby('cik')}


def diagnostic_count(signal, group, anchors, facts):
    repeated = anchors.loc[anchors.index.intersection(group.security_id)]
    date = signal.date()
    text = date.isoformat()
    observed = set()
    for security in repeated.itertuples():
        pool = [fact for fact in facts.get(security.issuer_cik, ()) if fact.available_date >= security.issuer_link_valid_from]
        _, fact = latest_exact(pool, text, date)
        if fact is not None:
            assert fact.source_filed < text and fact.available_date <= text
            assert float(Decimal(fact.numerator) / Decimal(fact.denominator)) == fact.cfo_to_assets
            observed.add(security.Index)
    if text == january.SIGNAL:
        assert observed == set(repeated.loc[repeated[EXACT].notna()].index)
    return len(repeated), len(observed)


def run():
    sources, absent_strict, strict_output = january.raw_files()
    published_file = file_info(PUBLISHED)
    assert published_file in load_json(january.S03 / 'verification.json')['outputs']
    january_archive = ROOT / strict_output['path']
    exact_original_available = january_archive.exists()
    if exact_original_available:
        assert file_info(january_archive) == strict_output
    roster, published = admissions_and_counts()
    filings = filing_plan()
    anchors = january_anchors()
    facts = asof_facts(anchors)
    rows = []
    for signal, group in roster.groupby('signal_date', sort=True):
        assert group.membership_accession.nunique() == group.signal_at_utc.nunique() == group.source_release.nunique() == 1
        stamp = group.signal_at_utc.iat[0]
        membership = group.membership_accession.iat[0]
        current = filings[membership]
        assert group.membership_available_at_utc.eq(current['available_at_utc']).all()
        available = [row for row in filings.values() if row['available_at_utc'] <= stamp]
        assert current['accession'] == max(available, key=lambda row: row['report_date'])['accession']
        day = signal.date().isoformat()
        current['membership_months'].append(day)
        missing = [row['accession'] for row in available if row['status'] == 'filing_held_positions_outstanding']
        overlap, if_lei = diagnostic_count(signal, group, anchors, facts)
        recorded = published.loc[signal]
        rows.append({'signal_date': day, 'signal_at_utc': stamp.isoformat(), 's02_release': group.source_release.iat[0],
                     's02_pit_price_keys': len(group), 'published_cfo_links': int(recorded.linked),
                     'published_cfo_rows': int(recorded.cfo_rows), 'membership_accession': membership,
                     'membership_available_at_utc': current['available_at_utc'].isoformat(),
                     'membership_holdings_status': current['status'], 'required_holdings_filings_through_signal': len(available),
                     'missing_holdings_accessions_through_signal': '|'.join(missing),
                     'january_anchor_cusip_overlap': overlap, 'asof_cfo_if_january_identity_persists': if_lei,
                     'row_cfo_evidence': 'january_independent_replay' if day == january.SIGNAL else 'published_aggregate_only'})
    months = pd.DataFrame(rows)
    output_csv = months.to_csv(index=False, lineterminator='\n')
    summary = {
        'scope': 'CFO/Assets sensitivity evidence only. M02 price-only base retains its separate market and execution gates.',
        'diagnostic': 'Exact CFO as-of selection for an intersecting January CUSIP and anchored CIK, conditional on the issuer identity persisting. Later LEI and nominal execution remain separate gates.',
        'outcomes_read': False, 'original_reserved_provenance_available_and_sha256_matched': exact_original_available,
        'months_with_independent_row_evidence': [january.SIGNAL], 'original_output_receipt': strict_output,
        'missing_original_replay_inputs': absent_strict,
        'minimum_candidate_is_fixed_chronological_prefix': True,
        'minimum_candidate': window_receipt(months.head(MIN_MONTHS), filings), 'full_reserved': window_receipt(months, filings),
        'filing_plan': [{**row, 'available_at_utc': row['available_at_utc'].isoformat()} for row in filings.values()],
        'inputs': [*sources, published_file, *[file_info(path) for path in (SESSIONS, JANUARY_ROWS, JANUARY_RECEIPT,
                                                                            january.DEFAULT_SOURCES)]],
        'code': [file_info(Path(january.__file__)), file_info(Path(extension.__file__))],
        'csv_sha256': hashlib.sha256(output_csv.encode()).hexdigest(),
    }
    return output_csv, summary


def window_receipt(months, filings):
    last = months.iloc[-1]
    required = [row for row in filings.values() if row['available_at_utc'] <= pd.Timestamp(last.signal_at_utc)]
    current = set(months.membership_accession)
    return {'start': months.signal_date.iat[0], 'end': last.signal_date, 'months': len(months),
            'price_keys': int(months.s02_pit_price_keys.sum()), 'published_linked_rows': int(months.published_cfo_links.sum()),
            'published_cfo_rows': int(months.published_cfo_rows.sum()),
            'conditional_january_identity_ratio_checks': int(months.asof_cfo_if_january_identity_persists.sum()),
            'published_cfo_rows_per_month_min_max': [int(months.published_cfo_rows.min()), int(months.published_cfo_rows.max())],
            'conditional_january_identity_cfo_rows_per_month_min_max': [int(months.asof_cfo_if_january_identity_persists.min()),
                                                                       int(months.asof_cfo_if_january_identity_persists.max())],
            'published_months_at_or_above_200': int(months.published_cfo_rows.ge(WIDTH).sum()),
            'membership_accessions': len(current),
            'membership_accessions_missing': sum(filings[key]['status'] == 'filing_held_positions_outstanding' for key in current),
            'history_and_membership_filings_required': len(required),
            'history_and_membership_filings_missing': [row['accession'] for row in required
                                                       if row['status'] == 'filing_held_positions_outstanding']}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=OUT)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    csv, summary = run()
    csv_path = args.output / 'm02_reserved_fundamental.csv'
    json_path = args.output / 'm02_reserved_fundamental.json'
    if args.check:
        assert csv_path.read_bytes() == csv.encode()
        assert load_json(json_path) == summary
    else:
        csv_path.write_text(csv, encoding='utf-8')
        save_json(json_path, summary)
    print(summary['minimum_candidate'])
    print(summary['full_reserved'])


if __name__ == '__main__':
    main()
