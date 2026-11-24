"""Audit valuation anchors and CFO/Assets on the 24 reserved 2024–2025 signals."""

import argparse
from decimal import Decimal
import gzip
from hashlib import sha256
import json
from pathlib import Path
import re
from types import SimpleNamespace
import xml.etree.ElementTree as ET

import pandas as pd

from tools import s03_extension as extension
from tools.data_foundation import jan2022_cfo_nport as january
from tools.data_foundation import m02_reserved_anchor_supplement as anchor
from tools.data_foundation import m02_reserved_cfo_crosscheck as cfo
from tools.data_foundation import m02_reserved_fundamental as fundamental
from tools.stage_close.s03 import EXACT, ROOT, file_info, load_json


START, END = '2024-01-01', '2025-12-31'
OUT = ROOT / 'research/completion/m02_reserved_late_supplement'
SEC = OUT / 'sec_submissions.json.gz'
PREFIX_CHECKS = ('2024-01-31', '2024-10-31', '2025-12-31')
NS = '{http://www.sec.gov/edgar/nport}'
CUSIP_PATTERN = re.compile(r'[A-Z0-9*@#]{8}[0-9]')


def source_header(header, pattern):
    match = re.search(pattern, header, re.MULTILINE)
    assert match, pattern
    return match.group(1)


def read_sec(calendar):
    manifest = load_json(anchor.base.REPORTS)
    expected = {row['accession']: row for row in manifest['nport']
                if START <= row['report_date'] and january.asof_time(row).date().isoformat() <= END}
    bundle = json.loads(gzip.decompress(SEC.read_bytes()))
    assert [entry['accession'] for entry in bundle['reports']] == list(expected)
    assert len(expected) == 7
    reports, valuations, positions, details, receipts = [], {}, [], [], []
    for entry in bundle['reports']:
        accession = entry['accession']
        original = expected[accession]
        header, text = entry['header'], entry['embedded_primary_xml']
        assert source_header(header, r'^ACCESSION NUMBER:\s*([0-9-]+)') == accession
        assert source_header(header, r'^CONFORMED SUBMISSION TYPE:\s*(\S+)') == original['form']
        assert source_header(header, r'^CONFORMED PERIOD OF REPORT:\s*(\d{8})') == original['report_date'].replace('-', '')
        assert source_header(header, r'^FILED AS OF DATE:\s*(\d{8})') == original['filing_date'].replace('-', '')
        time = source_header(header, r'^<ACCEPTANCE-DATETIME>(\d{14})')
        time = pd.to_datetime(time, format='%Y%m%d%H%M%S').tz_localize('America/New_York').tz_convert('UTC')
        assert time == pd.Timestamp(original['accepted_at_utc'])
        url = original['url'].rsplit('/', 1)[0] + f'/{accession}.txt'
        assert entry['complete_submission_url'] == url
        assert 49 == entry['primary_xml_first_numbered_line']
        assert 49 + text.count('\n') == entry['primary_xml_last_numbered_line']
        assert text.endswith('</edgarSubmission>')
        assert sha256(text.encode()).hexdigest() == entry['reconstructed_primary_xml_sha256']
        xml = ET.fromstring(text)
        assert xml.findtext(f'.//{NS}regCik') == manifest['cik'] == '0000884394'
        assert xml.findtext(f'.//{NS}repPdDate') == original['report_date']
        assert xml.findtext(f'.//{NS}submissionType') == original['form']
        all_positions = list(xml.iter(NS + 'invstOrSec'))
        assert len(all_positions) >= 500
        rows = []
        for item in all_positions:
            category = tuple(item.findtext(NS + tag) for tag in ('assetCat', 'curCd', 'units', 'payoffProfile'))
            cusip = item.findtext(NS + 'cusip', '')
            if category == ('EC', 'USD', 'NS', 'Long') and CUSIP_PATTERN.fullmatch(cusip) and cusip != '000000000':
                values = tuple(item.findtext(NS + tag) for tag in ('balance', 'valUSD', 'lei'))
                rows.append((cusip, *values))
        assert len(rows) == len({row[0] for row in rows}) and len(rows) >= 450
        stamp = january.asof_time(original)
        report_day = original['report_date']
        quote_day = calendar[calendar.get_indexer([report_day], method='pad')[0]]
        prices = anchor.exact_valuations((cusip, shares, value) for cusip, shares, value, _ in rows)
        reports.append(SimpleNamespace(accession=accession, form=original['form'], report_date=pd.Timestamp(report_day),
                                       quote_date=quote_day, available_at_utc=stamp))
        valuations[accession] = {cusip: (quote_day, value) for cusip, value in prices.items()}
        for cusip, shares, value, lei in rows:
            valid_lei = extension.valid_lei(lei)
            positions.append((f'CUSIP.{cusip}', lei if valid_lei else None, accession, stamp))
            details.append({
                'accession': accession, 'cusip': cusip, 'report_date': report_day,
                'accepted_at_utc': time, 'available_at_utc': stamp, 'reference_session': quote_day,
                'shares_decimal': Decimal(shares), 'position_value_usd_decimal': Decimal(value),
                'reported_lei': lei, 'valid_lei': valid_lei, 'complete_submission_url': url,
            })
        receipts.append({
            'accession': accession, 'report_date': report_day, 'filing_date': original['filing_date'],
            'accepted_at_utc': time.isoformat(), 'available_at_utc': stamp.isoformat(),
            'reference_session': quote_day, 'primary_xml_url': original['url'], 'complete_submission_url': url,
            'original_primary_xml_bytes': original['bytes'], 'original_primary_xml_sha256': original['sha256'],
            'reconstructed_primary_xml_bytes': len(text.encode()),
            'reconstructed_primary_xml_sha256': entry['reconstructed_primary_xml_sha256'],
            'original_primary_xml_byte_verified': entry['reconstructed_primary_xml_sha256'] == original['sha256'],
            'primary_xml_lines': [49, entry['primary_xml_last_numbered_line']],
            'submission_holdings': len(all_positions), 'exact_long_us_stock_cusips': len(rows),
            'positive_share_value_pairs': len(prices),
            'valid_leis': sum(extension.valid_lei(row[-1]) for row in rows),
            'typed_fields_sha256': sha256(json.dumps(rows, separators=(',', ':')).encode()).hexdigest(),
        })
    columns = ['security_id', 'lei', 'membership_accession', 'holding_available_at']
    return reports, valuations, pd.DataFrame(positions, columns=columns), pd.DataFrame(details), receipts


def build_valuation(calendar, report_rows, vals):
    released = load_json(anchor.base.OUT / 'verification.json')
    signal_path = anchor.base.OUT / 'signal_coverage.parquet'
    execution_path = anchor.base.OUT / 'execution_coverage.parquet'
    assert all(file_info(p) in released['artifacts'] for p in (signal_path, execution_path))
    keep = [('signal_date', '>=', START), ('signal_date', '<=', END)]
    signal = pd.read_parquet(signal_path, filters=keep, columns=[
        'signal_date', 'signal_at_utc', 'security_id', 'ticker', 'provider_ticker',
        'provider_symbol_matches', 'exact_positive_close_window', 'signal_nominal_candidate',
    ])
    execution = pd.read_parquet(execution_path, filters=keep, columns=[
        'signal_date', 'security_id', 'next_valid_ohlcv', 'next_basis_event', 'raw_holder_path_complete',
        'holder_provider_or_known_event_days', 'holder_ticker_cusip_change_observed_in_s02',
    ])
    assert signal.signal_date.nunique() == 24 and len(signal) == len(execution)
    assert not signal.duplicated(['signal_date', 'security_id']).any()
    admissions = pd.read_parquet(anchor.jan.ADMISSIONS, columns=[
        'signal_date', 'ticker', 'provider_ticker', 'security_id', 'ticker_known_at_utc', 'cusip_known_at_utc', 'signal_at_utc',
    ], filters=[('signal_date', '>=', pd.Timestamp('2021-03-01')), ('signal_date', '<=', pd.Timestamp(END))])
    assert admissions.ticker_known_at_utc.le(admissions.signal_at_utc).all()
    assert admissions.cusip_known_at_utc.le(admissions.signal_at_utc).all()
    assert not admissions.duplicated(['signal_date', 'ticker']).any()
    identity = {(row.signal_date.date().isoformat(), row.ticker): (row.security_id, row.provider_ticker)
                for row in admissions.itertuples(index=False)}
    old, prior_vals, receipts = anchor.sec_reports(calendar, anchor.SEC, anchor.OUT / 'legacy_sec')
    reports = sorted([*old, *report_rows], key=lambda item: item.report_date, reverse=True)
    valuations = {**prior_vals, **vals}
    needed = set(signal.signal_date) | {report.quote_date for report in reports}
    quotes, bases = anchor.quotes_for_days(released['archive_receipts'], needed)
    actions = pd.read_csv(anchor.jan.ACTIONS, dtype=str)
    known_actions = {key: list(rows.itertuples(index=False))
                     for key, rows in actions.loc[actions.kind.ne('cash')].groupby('security_id')}
    marks = anchor.build_signals(signal, reports, valuations, quotes, bases, identity, known_actions)
    for day in PREFIX_CHECKS:
        sample = signal.loc[signal.signal_date.eq(day)]
        cutoff = pd.Timestamp(sample.signal_at_utc.iat[0])
        prefix_reports = [report for report in reports if report.available_at_utc <= cutoff]
        prefix_quotes = {key: {date: bar for date, bar in grid.items() if date <= day}
                         for key, grid in quotes.items()}
        prefix_bases = {key: {date for date in dates if date <= day} for key, dates in bases.items()}
        prefix = anchor.build_signals(sample, prefix_reports, valuations, prefix_quotes, prefix_bases,
                                      identity, known_actions)
        pd.testing.assert_frame_equal(marks.loc[marks.signal_date.eq(day)].reset_index(drop=True),
                                      prefix, check_dtype=False)
    keys = ['signal_date', 'security_id']
    result = marks.merge(signal[[*keys, 'signal_nominal_candidate']], on=keys, validate='one_to_one').merge(
        execution, on=keys, validate='one_to_one')
    assert len(result) == len(signal)
    result['nominal_and_253_closes'] = result.conditional_signal_nominal_usd.notna() & result.exact_positive_close_window
    result['next_mark_candidates'] = result.nominal_and_253_closes & result.next_valid_ohlcv & ~result.next_basis_event
    result['path_without_flagged_events'] = (result.next_mark_candidates & result.raw_holder_path_complete
        & result.holder_provider_or_known_event_days.eq(0) & ~result.holder_ticker_cusip_change_observed_in_s02)
    return result, receipts


def build_cfo(new_positions):
    sources, missing_original, original_ref = january.raw_files()
    roster, published = fundamental.admissions_and_counts()
    roster = roster.loc[roster.signal_date.between(START, END)].copy()
    last_at = roster.signal_at_utc.max()
    old, old_receipts, all_reports = january.holding_rows(cfo.SOURCES, last_at)
    old_manifest = load_json(anchor.SEC / 'receipt.json')
    december_2023 = next(entry for entry in old_manifest['reports'] if entry['accession'] == '0001752724-24-043296')
    archive_path = anchor.SEC / december_2023['file']
    assert file_info(archive_path)['sha256'] == december_2023['sha256']
    archive = load_json(archive_path)
    manifest = {item['accession']: item for item in load_json(january.NPORT)['nport']}
    assert archive['id'] == december_2023['accession']
    report = manifest[archive['id']]
    stamp = january.asof_time(report)
    december = pd.DataFrame(
        ((f'CUSIP.{cusip}', lei if extension.valid_lei(lei) else None, archive['id'], stamp)
         for cusip, _, _, lei in archive['holdings']), columns=new_positions.columns)
    holdings = pd.concat([old, december, new_positions], ignore_index=True)
    assert set(holdings.membership_accession) == set(all_reports)
    assert not holdings.duplicated(['membership_accession', 'security_id']).any()
    historical = cfo.historical_anchors(holdings)
    joined = roster.merge(holdings, on=['membership_accession', 'security_id'], how='left', validate='many_to_one')
    assert joined.holding_available_at.eq(joined.membership_available_at_utc).all()
    assert joined.holding_available_at.le(joined.signal_at_utc).all()
    annual = cfo.annual_facts()
    annual = annual.loc[annual.cik.isin(historical.issuer_cik.unique())]
    tables = []
    for signal, group in joined.groupby('signal_date', sort=True):
        day = signal.date().isoformat()
        rowset = group.assign(signal_date=day).sort_values('security_id')
        cutoff = group.signal_at_utc.iat[0]
        seen = holdings.loc[holdings.holding_available_at.le(cutoff)]
        known = annual.loc[annual.available_date.le(day)]
        values = extension.select_rows(historical, rowset, seen, known)
        if day in PREFIX_CHECKS:
            future_holdings = holdings.loc[holdings.holding_available_at.gt(cutoff)].assign(lei='FUTURE_MUTATION')
            future_annual = annual.loc[annual.available_date.gt(day)].assign(cfo_to_assets=-999., numerator='-999999')
            pd.testing.assert_frame_equal(values, extension.select_rows(
                historical, rowset, pd.concat([seen, future_holdings]), pd.concat([known, future_annual])))
        tables.append(values)
    results = pd.concat(tables, ignore_index=True)
    assert len(results) == len(roster) and not results.duplicated(['signal_date', 'security_id']).any()
    assert results[EXACT].notna().eq(results.status.eq('observed_asof_in_saved_snapshot')).all()
    keys = ['issuer_cik', 'report_accession', 'period_end', 'available_date']
    detail = annual.rename(columns={'cik': 'issuer_cik', 'accession': 'report_accession'})
    detail = detail[keys + ['source_filed', 'numerator', 'denominator', 'source_sha256']].drop_duplicates()
    results = results.merge(detail, on=keys, how='left', validate='many_to_one')
    valid = results.loc[results[EXACT].notna()]
    assert valid.source_filed.lt(valid.signal_date).all() and valid.available_date.le(valid.signal_date).all()
    assert all(float(Decimal(a) / Decimal(b)) == value for a, b, value
               in valid[['numerator', 'denominator', EXACT]].itertuples(index=False, name=None))
    published_file = file_info(fundamental.PUBLISHED)
    assert published_file in load_json(january.S03 / 'verification.json')['outputs']
    receipts = {'previous_extracts': old_receipts, 'december_2023': file_info(archive_path),
                'original_replay_inputs': sources, 'missing_original_replay_inputs': missing_original,
                'expected_original_output': original_ref, 'published_aggregate': published_file}
    return results, published.loc[START:END], receipts


def build():
    calendar = pd.Index(pd.read_csv(anchor.jan.CALENDAR, usecols=['date']).date)
    assert calendar.is_unique and calendar.is_monotonic_increasing
    reports, valuations, positions, details, sources = read_sec(calendar)
    price, previous = build_valuation(calendar, reports, valuations)
    fundamentals, published, cfo_receipts = build_cfo(positions)
    keys = ['signal_date', 'security_id']
    joined = price.merge(fundamentals, on=keys, validate='one_to_one')
    assert len(price) == len(fundamentals) == len(joined)
    joined['linked_cfo_issuer'] = joined.issuer_cik.notna()
    joined['known_cfo'] = joined[EXACT].notna()
    joined['joint_cfo_and_nominal_253'] = joined.nominal_and_253_closes & joined.known_cfo
    joined['joint_cfo_and_next_mark'] = joined.next_mark_candidates & joined.known_cfo
    monthly = joined.groupby('signal_date').agg(
        s02_keys=('security_id', 'size'), baseline_carried_marks=('signal_nominal_candidate', 'sum'),
        cfo_issuer_links=('linked_cfo_issuer', 'sum'), observed_cfo=('known_cfo', 'sum'),
        nominal_and_253_closes=('nominal_and_253_closes', 'sum'),
        next_mark_candidates=('next_mark_candidates', 'sum'),
        path_without_flagged_events=('path_without_flagged_events', 'sum'),
        joint_cfo_and_nominal_253=('joint_cfo_and_nominal_253', 'sum'),
        joint_cfo_and_next_mark=('joint_cfo_and_next_mark', 'sum'),
    ).reset_index()
    assert len(monthly) == 24
    assert monthly.signal_date.tolist() == [value.date().isoformat() for value in published.index]
    monthly['published_cfo_issuer_links'] = published.linked.to_numpy()
    monthly['published_cfo_rows'] = published.cfo_rows.to_numpy()
    monthly['published_cfo_counts_match'] = (monthly.cfo_issuer_links.eq(monthly.published_cfo_issuer_links)
                                             & monthly.observed_cfo.eq(monthly.published_cfo_rows))
    monthly['strict_ledger_available'] = 0
    counts = {key: int(monthly[key].sum()) for key in monthly if key != 'signal_date'}
    inputs = [
        SEC, anchor.base.REPORTS, anchor.base.OUT / 'verification.json',
        anchor.base.OUT / 'signal_coverage.parquet', anchor.base.OUT / 'execution_coverage.parquet',
        anchor.jan.ADMISSIONS, anchor.jan.CALENDAR, anchor.jan.BARS, anchor.jan.ACTIONS,
        anchor.causal.FILES['events'], cfo.SOURCES, extension.FACTS, january.PROVENANCE,
        january.V1, anchor.SEC / 'receipt.json', cfo.OUT / 'summary.json',
    ]
    summary = {
        'scope': 'Conditional same-CUSIP nominal marks and timestamped CFO/Assets metadata for 2024–2025',
        'first_signal': monthly.signal_date.iat[0], 'last_signal': monthly.signal_date.iat[-1],
        'months': len(monthly), 'totals': counts,
        'nominal_253_min_max': [int(monthly.nominal_and_253_closes.min()), int(monthly.nominal_and_253_closes.max())],
        'cfo_min_max': [int(monthly.observed_cfo.min()), int(monthly.observed_cfo.max())],
        'strict_ledger_released': False, 'portfolio_pnl_computed': False, 'prefix_cutoffs_tested': list(PREFIX_CHECKS),
        'additional_sec_reports': sources, 'prior_valuation_evidence': previous, 'cfo_receipts': cfo_receipts,
        'inputs': [file_info(path) for path in inputs],
        'code': [file_info(Path(module.__file__)) for module in (anchor, cfo, extension, january, anchor.causal)]
                + [file_info(Path(__file__))],
    }
    return monthly, joined, details, summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    monthly, rows, details, summary = build()
    csv = OUT / 'by_month.csv'
    tables = {OUT / 'metadata_candidates.parquet': rows, OUT / 'nport_holdings.parquet': details}
    payload = monthly.to_csv(index=False, lineterminator='\n').encode()
    if args.check:
        assert csv.read_bytes() == payload
    else:
        csv.write_bytes(payload)
    for path, frame in tables.items():
        if args.check:
            pd.testing.assert_frame_equal(pd.read_parquet(path), frame)
        else:
            frame.to_parquet(path, index=False, compression='zstd')
    summary['outputs'] = [file_info(path) for path in (csv, *tables)]
    receipt = OUT / 'verification.json'
    encoded = (json.dumps(summary, ensure_ascii=False, indent=2) + '\n').encode()
    if args.check:
        assert receipt.read_bytes() == encoded
    else:
        receipt.write_bytes(encoded)
    print(summary['totals'])


if __name__ == '__main__':
    main()
