"""Build and independently check the label-free development-era S03 panel."""

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from decimal import Decimal
import json
import os
from pathlib import Path
import re

import numpy as np
import pandas as pd

from tools.data_foundation.s03_edgar import RAW, index_items, report_items
from tools.data_foundation.s03_panel_inputs import (
    ADJUDICATIONS, CUTOFF, FACTS, KEY, LOCAL, OUT, PRICE_FIELDS, ROOT, ROSTER, SCAFFOLD,
    asof_edgar_names, bridge, dataset_receipts, file_info, normalize_name, roster,
)
from tools.data_foundation.s03_parse_annual import parse_report
from tools.stage_close.s03 import EXACT


BASELINE = ROOT / 'research/stages/s03/bridge/features_development.parquet'
RESERVED = ROOT / 'research/stages/s03/extension/reserved_provenance.parquet'
SOURCE_FIELDS = ['cik', 'accession', 'period_start', 'period_end', 'source_filed', 'available_date',
                 'numerator', 'denominator', 'cfo_to_assets', 'source_sha256', 'source_path',
                 'source_kind', 'name_key', 'source_url', 'version_id']
STANDALONE_START = '2000-01-01'


def parse_item(task):
    path, candidate = task
    return path.relative_to(OUT).as_posix(), *parse_report(path, candidate)


def parse_originals(index, workers, frozen_manifest):
    from types import SimpleNamespace

    if frozen_manifest:
        files = (OUT / entry['path'] for entry in frozen_manifest['original_reports'] if entry['sha256'])
    else:
        files = (path.with_suffix('') if path.suffix == '.gz' else path
                 for path in (RAW / 'filings').glob('*/*.txt*') if path.suffix in ('.txt', '.gz'))
    archive_files = {f'edgar/data/{path.parent.name}/{path.name}' for path in files}
    present = index.loc[index.archive.isin(archive_files) & index.form.isin(['10-K', '10-K405'])]
    tasks = [(path, SimpleNamespace(**row)) for (_, path), row in
             zip(report_items(present.archive), present.to_dict('records'))]
    with ProcessPoolExecutor(max_workers=workers) as pool:
        parsed = list(pool.map(parse_item, tasks, chunksize=8))
    receipt_col = ['path', 'extraction_status', 'version']
    receipts = pd.DataFrame(parsed, columns=receipt_col)
    accepted = pd.DataFrame(receipts.loc[receipts.version.notna(), 'version'].tolist())
    if accepted.empty:
        raise ValueError('No annual reports passed; check parsing and source retrieval')
    accepted['name_key'] = accepted.edgar_name.map(normalize_name)
    assert accepted.source_filed.le(CUTOFF).all() and accepted.available_date.le(CUTOFF).all()
    receipts = receipts.drop(columns='version').merge(
        present.assign(path=[path.relative_to(OUT).as_posix() for _, path in report_items(present.archive)]),
        on='path', validate='one_to_one')
    assert len(receipts) == len(present)
    extraction = receipts.assign(filing_year=receipts.filed.str[:4]).groupby(['filing_year', 'extraction_status']).size()
    extraction.rename('filings').reset_index().to_csv(OUT / 'extraction_by_year.csv', index=False)
    receipts.to_parquet(OUT / 'original_report_status.parquet', index=False)
    accepted.to_parquet(OUT / 'original_report_versions.parquet', index=False)
    return accepted


def load_structured(index):
    annual = pd.read_parquet(FACTS, filters=[('available_date', '<=', CUTOFF)]).rename(
        columns={'filed': 'source_filed', 'cfo_usd': 'numerator', 'assets_usd': 'denominator'})
    indexed = index.assign(accession=index.archive.str.extract(r'/(\d{10}-\d{2}-\d{6})\.txt$')[0],
                           name_key=index.edgar_name.map(normalize_name))
    indexed = indexed.rename(columns={'filed': 'source_filed'})
    index_keys = ['cik', 'accession', 'source_filed']
    indexed = indexed[index_keys + ['name_key']].drop_duplicates()
    indexed = indexed.loc[~indexed.duplicated(index_keys, keep=False)]
    annual = annual.merge(indexed, on=index_keys, how='left', validate='many_to_one')
    return annual.assign(source_kind='sec_companyfacts_exact_pair', source_url=None, version_id=annual.accession)


def reconcile_versions(annual, originals):
    keys = ['cik', 'accession', 'period_end', 'source_filed']
    comparable = originals.merge(annual, on=keys, validate='one_to_one', suffixes=('_original', '_structured'))
    conflicts = set()
    for row in comparable.itertuples(index=False):
        acceptable = all(abs(Decimal(getattr(row, f'{amount}_original')) - Decimal(getattr(row, f'{amount}_structured')))
                         <= Decimal(getattr(row, f'{field}_unit_multiplier')) / 2
                         for amount, field in [('numerator', 'cfo'), ('denominator', 'assets')])
        if not acceptable:
            conflicts.add(tuple(getattr(row, key) for key in keys))
    checked = comparable[keys + ['numerator_original', 'denominator_original', 'numerator_structured', 'denominator_structured']].copy()
    checked['within_printed_rounding'] = [tuple(key) not in conflicts for key in checked[keys].itertuples(index=False, name=None)]
    checked.to_csv(OUT / 'structured_original_comparisons.csv', index=False)
    overlap = set(comparable[keys].itertuples(index=False, name=None))
    admitted = originals.loc[~originals.set_index(keys).index.isin(overlap)]
    return pd.concat([annual[SOURCE_FIELDS], admitted[SOURCE_FIELDS]], ignore_index=True), len(overlap), len(conflicts)


def verify_primary_examples(originals):
    # Transcribed directly from the consolidated statements in the named original submissions.
    examples = {
        '0000912057-00-053623': ('2000-09-30', '2000-12-14', 826_000_000, 6_803_000_000),
        '0000898430-01-501801': ('2001-06-01', '2001-08-13', -164_383_000, 1_297_251_000),
        '0001193125-08-224958': ('2008-09-27', '2008-11-05', 9_596_000_000, 39_572_000_000),
    }
    examples_output = []
    for accession, expected in examples.items():
        selected = originals.loc[originals.accession.eq(accession)]
        assert len(selected) == 1, accession
        row = next(selected.itertuples(index=False))
        actual = (row.period_end, row.source_filed, Decimal(row.numerator), Decimal(row.denominator))
        assert actual == expected, accession
        examples_output.append({'accession': accession, 'cik': row.cik, 'edgar_name': row.edgar_name,
                                'period_end': row.period_end, 'filed': row.source_filed,
                                'cfo_usd': row.numerator, 'assets_usd': row.denominator,
                                'source_url': row.source_url})
    pd.DataFrame(examples_output).to_csv(OUT / 'primary_examples.csv', index=False)
    return sorted(examples)


def build_identity(prices, annual_index, v1):
    contemporary = asof_edgar_names(prices, annual_index)
    number = contemporary.groupby(KEY).cik.nunique().rename('filed_name_cik_count')
    contemporary = contemporary.loc[contemporary.set_index(KEY).index.isin(number.index[number.eq(1)])]
    contemporary = contemporary.sort_values(['filed', 'archive']).drop_duplicates(KEY, keep='last')
    contemporary = contemporary.rename(columns={'cik': 'edgar_cik', 'filed': 'identity_filing_date', 'archive': 'identity_archive'})
    evidence = ['edgar_cik', 'identity_filing_date', 'identity_archive', 'index_sha256']
    connected = prices.merge(contemporary[KEY + evidence], on=KEY, how='left', validate='one_to_one')
    connected = connected.merge(number, on=KEY, how='left', validate='one_to_one')
    connected = connected.merge(v1.rename(columns={'issuer_cik': 'v1_cik'}), on=KEY, how='left', validate='one_to_one')
    connected['edgar_cik_conflict'] = connected.v1_cik.notna() & connected.edgar_cik.notna() & connected.v1_cik.ne(connected.edgar_cik)
    connected['known_wrong_successor'] = False
    for rule in pd.read_csv(ADJUDICATIONS, dtype=str).itertuples(index=False):
        old_issue = connected.security_id.eq(rule.security_id) & connected.signal_date.lt(rule.end_date_exclusive)
        wrong_issuer = old_issue & connected.edgar_cik.notna() & connected.edgar_cik.ne(rule.historical_issuer_cik)
        connected.loc[wrong_issuer, evidence] = None
        connected.loc[wrong_issuer, 'known_wrong_successor'] = True
    return connected


def select_report(pool, signal):
    if not pool:
        return 'no_eligible_exact_report_in_saved_inputs_asof', None
    most_recent = max((item.period_end, item.source_filed) for item in pool)
    if (pd.Timestamp(signal) - pd.Timestamp(most_recent[0])).days > 550:
        return 'latest_report_older_than_550_days', None
    tied = [item for item in pool if (item.period_end, item.source_filed) == most_recent]
    contexts = {item.period_start for item in tied if isinstance(item.period_start, str)}
    if len(contexts) > 1 or len({(Decimal(item.numerator), Decimal(item.denominator)) for item in tied}) != 1:
        return 'conflicting_latest_exact_annual_facts', None
    return 'observed', max(tied, key=lambda item: (item.source_kind == 'sec_companyfacts_exact_pair', item.accession))


def select_rows(connected, annual):
    by_cik = {key: tuple(rows.itertuples(index=False)) for key, rows in annual.groupby('cik')}
    results = []
    for row in connected.itertuples(index=False):
        signal = row.signal_date
        chosen_cik, link_kind = None, None
        if row.edgar_cik_conflict or row.known_wrong_successor:
            status, selected = 'quarantined_inconsistent_issuer_link', None
        elif pd.notna(row.v1_cik) or pd.notna(row.edgar_cik):
            chosen_cik = row.v1_cik if pd.notna(row.v1_cik) else row.edgar_cik
            link_kind = 'frozen_conditional_v1_issue_link' if pd.notna(row.v1_cik) else 'conditional_same_dated_edgar_issuer_name'
            available = [fact for fact in by_cik.get(chosen_cik, ()) if fact.available_date <= signal]
            proven_v1 = [fact for fact in available if pd.notna(row.v1_cik) and
                         row.issuer_link_valid_from <= fact.available_date < row.issuer_link_valid_to_exclusive]
            named = [fact for fact in available if row.edgar_cik == chosen_cik and fact.name_key == row.name_key]
            status, selected = select_report([*proven_v1, *named], signal)
            if selected is not None and selected not in proven_v1:
                link_kind = 'conditional_same_dated_edgar_issuer_name'
        else:
            status, selected = ('ambiguous_dated_edgar_name' if row.filed_name_cik_count > 1 else 'no_dated_issuer_evidence'), None
        fields = {} if selected is None else selected._asdict()
        fields.update(signal_date=signal, security_id=row.security_id, issuer_cik=chosen_cik,
                      fundamental_status=status, fundamental_link_kind=link_kind,
                      **{EXACT: fields.pop('cfo_to_assets', None)})
        results.append(fields)
    return pd.DataFrame(results).drop(columns=['cik', 'name_key', 'version_id'], errors='ignore')


def coverage_tables(panel):
    scaffold = pd.read_csv(SCAFFOLD, usecols=['date'], dtype=str).date
    scaffold = scaffold.loc[scaffold.between(STANDALONE_START, CUTOFF)]
    assert len(scaffold) == 264 and scaffold.is_unique
    coverage = pd.DataFrame({'signal_date': scaffold}).set_index('signal_date')
    summary = panel.assign(linked=panel.issuer_cik.notna(), exact=panel[EXACT].notna(),
                           original=panel.source_kind.eq('sec_original_annual_statement'),
                           historical_name=panel.fundamental_link_kind.eq('conditional_same_dated_edgar_issuer_name') & panel[EXACT].notna())
    coverage = coverage.join(summary.groupby('signal_date').agg(
        price_rows=('security_id', 'size'), linked_rows=('linked', 'sum'), exact_cfo_rows=('exact', 'sum'),
        original_cfo_rows=('original', 'sum'), historical_name_cfo_rows=('historical_name', 'sum'))).fillna(0).astype(int)
    coverage['exact_cfo_coverage'] = coverage.exact_cfo_rows / coverage.price_rows.replace(0, np.nan)
    coverage['baseline_exact_cfo_rows'] = panel.loc[panel.baseline_observed].groupby('signal_date').size().reindex(coverage.index, fill_value=0)
    coverage.to_csv(OUT / 'coverage_by_month.csv')
    count_fields = [column for column in coverage.columns if column.endswith('_rows')]
    by_year = coverage[count_fields].groupby(coverage.index.str[:4]).sum()
    by_year['months_with_prices'] = coverage.price_rows.gt(0).groupby(coverage.index.str[:4]).sum()
    by_year['months_with_exact_cfo'] = coverage.exact_cfo_rows.gt(0).groupby(coverage.index.str[:4]).sum()
    by_year['exact_cfo_coverage'] = by_year.exact_cfo_rows / by_year.price_rows.replace(0, np.nan)
    by_year.index.name = 'signal_year'
    by_year.to_csv(OUT / 'coverage_by_year.csv')
    blocks = []
    for threshold in (1, 25, 50, 100, 150, 200, 250, 300):
        accepted = coverage.exact_cfo_rows.ge(threshold)
        for _, dates in coverage.loc[accepted].groupby((accepted != accepted.shift()).cumsum()):
            blocks.append({'threshold': threshold, 'first_month': dates.index[0], 'last_month': dates.index[-1],
                           'months': len(dates), 'minimum_exact': int(dates.exact_cfo_rows.min()),
                           'maximum_exact': int(dates.exact_cfo_rows.max()), 'exact_rows': int(dates.exact_cfo_rows.sum())})
    blocks = pd.DataFrame(blocks).sort_values(['threshold', 'months', 'first_month'], ascending=[True, False, True])
    blocks.to_csv(OUT / 'continuous_blocks.csv', index=False)
    return coverage, by_year, blocks


def reserved_coverage():
    roster_keys = pd.read_parquet(ROSTER, columns=KEY, filters=[('signal_date', '>', pd.Timestamp(CUTOFF))])
    roster_keys['signal_date'] = roster_keys.signal_date.dt.strftime('%Y-%m-%d')
    fields = KEY + ['issuer_cik', 'available_date', 'status', EXACT]
    saved = pd.read_parquet(RESERVED, columns=fields)
    assert saved.signal_date.min() > CUTOFF and saved.signal_date.nunique() == 48
    both = roster_keys.merge(saved, on=KEY, how='left', validate='one_to_one', indicator=True)
    known = both[EXACT].notna()
    assert both.loc[known, 'available_date'].le(both.loc[known, 'signal_date']).all()
    assert known.equals(both.status.eq('observed_asof_in_saved_snapshot'))
    coverage = both.assign(covered_by_extension=both._merge.eq('both'), linked=both.issuer_cik.notna(), cfo=known).groupby('signal_date').agg(
        s02_admitted=('security_id', 'size'), extension_keys=('covered_by_extension', 'sum'),
        linked=('linked', 'sum'), cfo_rows=('cfo', 'sum'))
    coverage.to_csv(OUT / 'reserved_fundamental_coverage.csv')
    return {'months': len(coverage), 's02_admitted': int(coverage.s02_admitted.sum()),
            'extension_keys': int(coverage.extension_keys.sum()), 'observed_cfo_rows': int(known.sum()),
            'per_month_min_max': [int(coverage.cfo_rows.min()), int(coverage.cfo_rows.max())]}


def verify(panel, prices, versions, index, v1):
    observed = panel[EXACT].notna()
    assert len(panel) == len(prices) and not panel.duplicated(KEY).any()
    assert observed.equals(panel.fundamental_status.eq('observed'))
    pd.testing.assert_frame_equal(panel[KEY + PRICE_FIELDS], prices[KEY + PRICE_FIELDS])
    exact = panel.loc[observed]
    assert exact.source_filed.lt(exact.signal_date).all() and exact.available_date.le(exact.signal_date).all()
    assert ((pd.to_datetime(exact.available_date) - pd.to_datetime(exact.source_filed)).dt.days == 1).all()
    age = (pd.to_datetime(exact.signal_date) - pd.to_datetime(exact.period_end)).dt.days
    assert age.between(0, 550).all()
    historical = exact.fundamental_link_kind.eq('conditional_same_dated_edgar_issuer_name')
    assert exact.loc[historical, 'identity_filing_date'].lt(exact.loc[historical, 'signal_date']).all()
    assert exact.loc[historical, 'issuer_cik'].eq(exact.loc[historical, 'edgar_cik']).all()
    for row in pd.read_csv(ADJUDICATIONS, dtype=str).itertuples(index=False):
        invalid = exact.security_id.eq(row.security_id) & exact.signal_date.lt(row.end_date_exclusive)
        assert exact.loc[invalid, 'issuer_cik'].eq(row.historical_issuer_cik).all()
    recalculated = [float(Decimal(numerator) / Decimal(denominator)) for numerator, denominator in
                    exact[['numerator', 'denominator']].itertuples(index=False, name=None)]
    np.testing.assert_array_equal(recalculated, exact[EXACT].to_numpy())
    checks = []
    check_columns = KEY + ['issuer_cik', 'fundamental_status', 'fundamental_link_kind', 'accession', EXACT]
    for signal in ['2002-06-28', '2003-12-31', '2005-06-30', '2008-09-30', '2009-03-31', '2010-12-31',
                   '2013-06-28', '2017-12-29', '2020-03-31', CUTOFF]:
        rows = prices.loc[prices.signal_date.eq(signal)]
        if rows.empty:
            continue
        dated_identity = index.loc[index.filed.lt(signal)]
        past = versions.loc[versions.available_date.le(signal)]
        future = versions.loc[versions.available_date.gt(signal)].assign(cfo_to_assets=9e9, numerator='9999999999')
        expected = panel.loc[panel.signal_date.eq(signal), check_columns].reset_index(drop=True)
        connected = build_identity(rows, dated_identity, v1.loc[v1.signal_date.eq(signal)])
        for visible in (past, pd.concat([past, future], ignore_index=True)):
            actual = select_rows(connected, visible).reindex(columns=check_columns)
            pd.testing.assert_frame_equal(actual, expected, check_dtype=False)
        checks.append(signal)
    return checks


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--reuse-originals', action='store_true')
    cli.add_argument('--frozen-sources', action='store_true')
    cli.add_argument('--workers', type=int, default=min(8, os.cpu_count() or 1))
    args = cli.parse_args()
    inputs = dataset_receipts()
    prices = roster()
    index = pd.read_parquet(LOCAL / 'edgar_annual_index.parquet')
    assert index.filed.max() <= CUTOFF
    canonical = bridge()
    source_manifest = OUT / 'sources.json'
    frozen = json.loads(source_manifest.read_bytes()) if args.frozen_sources else None
    originals = pd.read_parquet(OUT / 'original_report_versions.parquet') if args.reuse_originals else parse_originals(index, args.workers, frozen)
    example_accessions = verify_primary_examples(originals)
    annual = load_structured(index)
    versions, overlap, conflicting = reconcile_versions(annual, originals)
    identity = build_identity(prices, index, canonical)
    joined = select_rows(identity, versions)
    panel = identity.merge(joined, on=KEY, validate='one_to_one')
    previous = pd.read_parquet(BASELINE, columns=KEY + [EXACT]).rename(columns={EXACT: 'old_exact_cfo'})
    assert previous.signal_date.max() <= CUTOFF
    panel = panel.merge(previous, on=KEY, how='left', validate='one_to_one')
    panel['baseline_observed'] = panel.old_exact_cfo.notna()
    panel['baseline_value_changed'] = panel.baseline_observed & panel[EXACT].notna() & panel.old_exact_cfo.ne(panel[EXACT])
    checks = verify(panel, prices, versions, index, canonical)
    observed = panel[EXACT].notna()
    panel[KEY + PRICE_FIELDS + [EXACT]].to_parquet(OUT / 'features_development.parquet', index=False)
    panel.drop(columns=PRICE_FIELDS).to_parquet(OUT / 'provenance_development.parquet', index=False)
    _, years, blocks = coverage_tables(panel)
    reserved = reserved_coverage()
    index_receipts = [json.loads(path.with_suffix('.gz.json').read_bytes()) for _, path in index_items(range(1998, 2022))]
    if frozen is None:
        parsed_paths = sorted(pd.read_parquet(OUT / 'original_report_status.parquet', columns=['path']).path)
        receipts = ((OUT / row).with_suffix('.txt.json') for row in parsed_paths)
        report_receipts = [json.loads(path.read_bytes()) for path in receipts]
        current = [json.loads(path.read_bytes()) for path in sorted((RAW / 'filings').glob('*/*.txt.json'))]
        failures = [receipt for receipt in current if receipt['sha256'] is None]
        attempt_file = LOCAL / 'report_attempt_history.jsonl'
        retried = [json.loads(row) for row in attempt_file.read_text(encoding='utf-8').splitlines()] if attempt_file.is_file() else []
        frozen = {'indexes': index_receipts, 'original_reports': report_receipts,
                  'unavailable_reports': failures, 'earlier_failed_attempts': retried}
        source_manifest.write_text(json.dumps(frozen, indent=2) + '\n', encoding='utf-8')
    outputs = [OUT / path for path in ('features_development.parquet', 'coverage_by_month.csv', 'coverage_by_year.csv',
               'continuous_blocks.csv', 'extraction_by_year.csv', 'structured_original_comparisons.csv',
               'reserved_fundamental_coverage.csv', 'primary_examples.csv', 'sources.json', 'provenance_development.parquet',
               'original_report_status.parquet', 'original_report_versions.parquet')]
    verification = {'status': 'checks_passed_development_coverage', 'seed': None, 'max_signal': CUTOFF,
                    'targets_read': False, 'models_fitted': 0, 'price_rows': len(panel), 'price_months': int(panel.signal_date.nunique()),
                    'observed_cfo_rows': int(observed.sum()), 'observed_cfo_months': int(panel.loc[observed, 'signal_date'].nunique()),
                    'observed_cfo_issues': int(panel.loc[observed, 'security_id'].nunique()),
                    'independent_decimal_checks': int(observed.sum()), 'frozen_structured_original_overlaps': overlap,
                    'manual_primary_examples': example_accessions, 'original_report_versions_accepted': len(originals),
                    'original_reports_read': len(frozen['original_reports']),
                    'original_reports_unavailable_after_retry': len(frozen.get('unavailable_reports', [])),
                    'original_vs_structured_conflicts_excluded_from_original_input': conflicting,
                    'observed_cfo_from_original': int(panel.source_kind.eq('sec_original_annual_statement').sum()),
                    'baseline_observed': int(panel.baseline_observed.sum()),
                    'baseline_gains': int((~panel.baseline_observed & observed).sum()),
                    'baseline_observations_quarantined_or_lost': int((panel.baseline_observed & ~observed).sum()),
                    'baseline_values_changed': int(panel.baseline_value_changed.sum()),
                    'reserved_fundamental_availability': reserved,
                    'cfo_source_kind': dict(Counter(panel.loc[observed, 'source_kind'])),
                    'cfo_link_kind': dict(Counter(panel.loc[observed, 'fundamental_link_kind'])),
                    'status_counts': dict(Counter(panel.fundamental_status)), 'prefix_spots': checks,
                    'continuous_max': blocks.drop_duplicates('threshold').to_dict('records'),
                    'inputs': [*inputs, *[file_info(path) for path in (BASELINE, RESERVED, OUT / 'protocol.json', LOCAL / 'edgar_annual_index.parquet')]],
                    'code': [file_info(path) for path in sorted(Path(__file__).parent.glob('s03*.py'))],
                    'outputs': [file_info(path) for path in outputs]}
    (OUT / 'verification.json').write_text(json.dumps(verification, indent=2) + '\n', encoding='utf-8')
    print(years.to_string())
    print({key: value for key, value in verification.items() if key not in ('inputs', 'code', 'outputs', 'continuous_max')})


if __name__ == '__main__':
    main()
