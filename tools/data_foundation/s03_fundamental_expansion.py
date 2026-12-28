"""Build a dated annual US GAAP feature overlay on the S03 development roster."""

import argparse
from collections import Counter, defaultdict
from datetime import date, timedelta
from decimal import Decimal
import hashlib
import json
import re
import sys

import numpy as np
import pandas as pd

from tools.data_foundation.s03_panel_inputs import CUTOFF, KEY, LOCAL, OUT, ROOT, file_info, normalize_name
from tools.data_foundation.s03_early_fundamental_rows import INPUT as ORIGINAL_INPUT, recover_early
from tools.data_release.fundamentals.build import SOURCES
from tools.stage_close.s03 import EXACT


DEST = ROOT / 'research/stages/s03/fundamental_expansion'
BASE = OUT / 'provenance_development.parquet'
INDEX = LOCAL / 'edgar_annual_index.parquet'
REGISTER = ROOT / 'research/data_release_v1/fundamentals/issuer_layer_v5/source_register.json'
EXTRA = ROOT / 'data/long_history/fundamentals/raw/companyfacts'
SEC = 'https://www.sec.gov/Archives/edgar/data'
API = 'https://data.sec.gov/api/xbrl/companyfacts'
FORMS = {'10-K', '10-K/A', '10-K405', '10-K405/A'}
ASSETS = 'Assets'
CFO = 'NetCashProvidedByUsedInOperatingActivities'
NI = 'NetIncomeLoss'
REVENUE = 'RevenueFromContractWithCustomerExcludingAssessedTax'
SALES = 'SalesRevenueNet'
CAPEX = 'PaymentsToAcquirePropertyPlantAndEquipment'
FLOWS = {CFO, NI, 'ProfitLoss', REVENUE, SALES, CAPEX}
ANNUAL_ANCHORS = FLOWS - {CAPEX}
DEFINITIONS = {
    'net_income_parent_to_assets': (NI,),
    'cash_to_assets': ('CashAndCashEquivalentsAtCarryingValue',),
    'liabilities_to_assets': ('Liabilities',),
    'equity_parent_to_assets': ('StockholdersEquity',),
    'revenue_contracts_ex_tax_to_assets': (REVENUE,),
    'sales_revenue_net_to_assets': (SALES,),
    'capex_to_assets': (CAPEX,),
    'free_cash_flow_to_assets': (CFO, CAPEX),
    'asset_growth_same_filing': (ASSETS, ASSETS),
}
TAGS = FLOWS | {ASSETS} | {tag for terms in DEFINITIONS.values() for tag in terms}
NONNEGATIVE = {CAPEX, 'CashAndCashEquivalentsAtCarryingValue', 'Liabilities'}
IDENTITY = [
    *KEY, 'issuer_cik', 'v1_cik', 'edgar_cik', 'name_key', 'identity_filing_date',
    'issuer_link_valid_from', 'issuer_link_valid_to_exclusive', 'fundamental_status', EXACT,
]


def load_reports(ciks):
    index = pd.read_parquet(INDEX)
    index = index.loc[index.cik.isin(ciks) & index.form.isin(FORMS) & index.filed.le(CUTOFF)].copy()
    index['accession'] = index.archive.str.extract(r'/(\d{10}-\d{2}-\d{6})\.txt$')[0]
    index['name_key'] = index.edgar_name.map(normalize_name)
    keys = ['cik', 'accession', 'form', 'filed']
    clean = index[keys + ['name_key', 'index_sha256']].dropna().drop_duplicates()
    clean = clean.loc[~clean.duplicated(keys, keep=False)]
    return {(row.cik, row.accession, row.form, row.filed): (row.name_key, row.index_sha256)
            for row in clean.itertuples(index=False)}


def catalog(ciks):
    frozen = {row['cik']: row for row in json.loads(REGISTER.read_bytes())}
    snapshots = {}
    for folder in [*SOURCES, EXTRA]:
        for path in sorted(folder.glob('CIK*.json')):
            if re.fullmatch(r'CIK\d{10}', path.stem) and path.stem[3:] in ciks:
                snapshots.setdefault(path.stem[3:], path)
    for cik, row in frozen.items():
        if cik in ciks and (ROOT / row['path']).is_file():
            snapshots[cik] = ROOT / row['path']
    return snapshots, frozen


def facts_by_filing(cik, tax, reports, counts):
    filings = defaultdict(lambda: defaultdict(lambda: defaultdict(set)))
    for tag in sorted(TAGS):
        for cell in tax.get(tag, {}).get('units', {}).get('USD', []):
            accession, filing, form = (cell.get(field, '') for field in ('accn', 'filed', 'form'))
            end, start = cell.get('end', ''), cell.get('start', '')
            key = cik, accession, form, filing
            if not ('1998-01-01' <= end <= filing < CUTOFF and form in FORMS):
                continue
            if key not in reports:
                counts['metadata_mismatch_facts'] += 1
                continue
            if bool(start) != (tag in FLOWS):
                continue
            if start and not 330 <= (date.fromisoformat(end) - date.fromisoformat(start)).days + 1 <= 400:
                continue
            raw = cell.get('val')
            if not isinstance(raw, (int, Decimal)) or not Decimal(raw).is_finite():
                continue
            filings[key][end][tag].add((start, Decimal(raw)))
    return filings


def unique(items):
    return next(iter(items)) if len(items) == 1 else None


def component(tag, end, term):
    start, value = term
    return {'tag': tag, 'start': start, 'end': end, 'usd': str(value)}


def annual_versions(cik, tax, reports, counts):
    for key, periods in facts_by_filing(cik, tax, reports, counts).items():
        _, accession, form, filing = key
        name_key, index_hash = reports[key]
        for end, raw in periods.items():
            cells = {tag: term for tag, items in raw.items() if (term := unique(items)) is not None}
            asset = cells.get(ASSETS)
            if not asset or asset[1] <= 0 or ANNUAL_ANCHORS.isdisjoint(cells):
                continue
            denominator = component(ASSETS, end, asset)
            for feature, tags in DEFINITIONS.items():
                if feature == 'asset_growth_same_filing':
                    prior = [(prior_end, prior_asset) for prior_end, prior_cells in periods.items()
                             if prior_end < end and 330 <= (date.fromisoformat(end) - date.fromisoformat(prior_end)).days <= 400
                             and (prior_asset := unique(prior_cells.get(ASSETS, set()))) and prior_asset[1] > 0
                             and any(unique(prior_cells.get(anchor, set())) for anchor in ANNUAL_ANCHORS)]
                    if len(prior) != 1:
                        continue
                    parts = [denominator, component(ASSETS, *prior[0])]
                else:
                    if any(tag not in cells or (tag in NONNEGATIVE and cells[tag][1] < 0) for tag in tags):
                        continue
                    if len({cells[tag][0] for tag in tags}) != 1:
                        continue
                    parts = [*[component(tag, end, cells[tag]) for tag in tags], denominator]
                packed = json.dumps(parts, separators=(',', ':'))
                yield {'issuer_cik': cik, 'feature': feature, 'accession': accession, 'filing_form': form,
                       'period_end': end, 'source_filed': filing, 'annual_period_start': parts[0]['start'],
                       'available_date': (date.fromisoformat(filing) + timedelta(days=1)).isoformat(),
                       'name_key': name_key, 'index_sha256': index_hash, 'components_json': packed,
                       'value': compute(feature, parts),
                       'version_id': hashlib.sha256(f'{cik}|{feature}|{accession}|{end}|{filing}|{packed}'.encode()).hexdigest()}


def compute(feature, parts):
    values = [Decimal(item['usd']) for item in parts]
    if feature == 'free_cash_flow_to_assets':
        return float((values[0] - values[1]) / values[2])
    if feature == 'asset_growth_same_filing':
        return float(values[0] / values[1] - 1)
    return float(values[0] / values[1])


def extract(ciks, reports):
    snapshots, frozen = catalog(ciks)
    versions, sources = [], []
    counts = Counter()
    for cik, path in sorted(snapshots.items()):
        payload = path.read_bytes()
        source_hash = hashlib.sha256(payload).hexdigest()
        relative = path.relative_to(ROOT).as_posix()
        if cik in frozen and relative == frozen[cik]['path'] and source_hash != frozen[cik]['sha256']:
            raise ValueError(f'Changed frozen Companyfacts input: {relative}')
        facts = json.loads(payload, parse_float=Decimal)
        assert int(cik) == int(facts['cik'])
        source = {'issuer_cik': cik, 'path': relative, 'url': f'{API}/CIK{cik}.json',
                  'sha256': source_hash, 'bytes': len(payload)}
        selected = list(annual_versions(cik, facts.get('facts', {}).get('us-gaap', {}), reports, counts))
        sources.append({**source, 'annual_versions': len(selected)})
        versions.extend({**row, 'source_sha256': source_hash} for row in selected)
    return pd.DataFrame(versions), sources, counts


def original_versions(ciks):
    versions, primary_sources = [], []
    recovered = recover_early(ciks)
    for report, cash, liabilities, capex in recovered:
        cik, accession, end = (report[field] for field in ('cik', 'accession', 'period_end'))
        lineage = {'issuer_cik': cik, 'accession': accession, 'period_end': end,
                   **{field: report[field] for field in ('filing_form', 'source_filed', 'available_date', 'name_key',
                                                         'index_sha256', 'source_sha256', 'source_url')}}
        lineage['source_path'] = (OUT / report['source_path']).relative_to(ROOT).as_posix()
        asset = {'usd': report['denominator'], 'printed_row': report['assets_row'], 'locator': report['assets_locator'],
                 'printed_unit_multiplier': report['assets_unit_multiplier']}
        cfo = {'usd': report['numerator'], 'printed_row': report['cfo_row'], 'locator': report['cfo_locator'],
               'printed_unit_multiplier': report['cfo_unit_multiplier']}
        for feature, raw in [('cash_to_assets', [cash]), ('liabilities_to_assets', [liabilities]),
                             ('capex_to_assets', [capex]), ('free_cash_flow_to_assets', [cfo, capex])]:
            if any(item is None for item in raw):
                continue
            parts = [{**item, 'tag': tag, 'start': '', 'end': end}
                     for item, tag in zip([*raw, asset], [*DEFINITIONS[feature], ASSETS])]
            serialized = json.dumps(parts, separators=(',', ':'))
            versions.append({**lineage, 'feature': feature, 'annual_period_start': '',
                             'source_kind': 'original_printed_consolidated_statement', 'components_json': serialized,
                             'value': compute(feature, parts), 'version_id': hashlib.sha256(
                                 f'{cik}|{feature}|{accession}|{end}|{serialized}'.encode()).hexdigest()})
        if any(item is not None for item in (cash, liabilities, capex)):
            primary_sources.append(lineage)
    return pd.DataFrame(versions), primary_sources, len(recovered)


def reconcile_structured_original(structured, originals):
    keys = ['issuer_cik', 'feature', 'accession', 'period_end', 'source_filed']
    common = originals.merge(structured, on=keys, validate='one_to_one', suffixes=('_printed', '_structured'))
    checks = []
    for row in common.itertuples(index=False):
        observed = json.loads(row.components_json_printed)
        xbrl = json.loads(row.components_json_structured)
        within = all(abs(Decimal(a['usd']) - Decimal(b['usd'])) <= Decimal(a['printed_unit_multiplier']) / 2
                     for a, b in zip(observed, xbrl))
        checks.append({**{field: getattr(row, field) for field in keys}, 'within_printed_rounding': within,
                       'printed_version': row.version_id_printed, 'structured_version': row.version_id_structured})
    checked = pd.DataFrame(checks, columns=[*keys, 'within_printed_rounding', 'printed_version', 'structured_version'])
    conflict = checked.loc[checked.within_printed_rounding.eq(False), 'structured_version']
    remaining = originals.loc[~originals.version_id.isin(checked.printed_version)]
    return pd.concat([structured.loc[~structured.version_id.isin(conflict)], remaining], ignore_index=True), checked


def eligible(row, fact):
    if fact.available_date > row.signal_date:
        return False
    if row.v1_cik == fact.issuer_cik and row.issuer_link_valid_from <= fact.available_date < row.issuer_link_valid_to_exclusive:
        return True
    return (row.edgar_cik == fact.issuer_cik and row.identity_filing_date < row.signal_date
            and fact.name_key == row.name_key)


def select(row, candidates, minimum_end, known_sources):
    if pd.isna(row.issuer_cik):
        return row.fundamental_status, None
    if row.issuer_cik not in known_sources:
        return 'no_saved_financial_source', None
    visible = [fact for fact in candidates if eligible(row, fact)]
    if not visible:
        return 'no_eligible_annual_fact_asof', None
    period, filed = max((fact.period_end, fact.source_filed) for fact in visible)
    if period < minimum_end:
        return 'latest_annual_fact_older_than_550_days', None
    tied = [fact for fact in visible if (fact.period_end, fact.source_filed) == (period, filed)]
    if len({fact.components_json for fact in tied}) > 1:
        return 'conflicting_annual_facts_in_latest_day', None
    return 'observed', max(tied, key=lambda fact: fact.accession)


def make_panel(identity, versions, known_sources):
    grouped = {key: tuple(group.itertuples(index=False)) for key, group in versions.groupby(['issuer_cik', 'feature'])}
    earliest = {signal: (date.fromisoformat(signal) - timedelta(days=550)).isoformat() for signal in identity.signal_date.unique()}
    wide = []
    lineage = []
    for row in identity.itertuples(index=False):
        fields = {'signal_date': row.signal_date, 'security_id': row.security_id}
        for feature in DEFINITIONS:
            candidates = grouped.get((row.issuer_cik, feature), ())
            status, fact = select(row, candidates, earliest[row.signal_date], known_sources)
            fields[feature] = None if fact is None else fact.value
            lineage.append((row.signal_date, row.security_id, row.issuer_cik, feature, status,
                            None if fact is None else fact.version_id))
        wide.append(fields)
    panel = pd.DataFrame(wide, columns=[*KEY, *DEFINITIONS]).astype({feature: 'float64' for feature in DEFINITIONS})
    provenance = pd.DataFrame(lineage, columns=[*KEY, 'issuer_cik', 'feature', 'status', 'version_id'])
    return panel, provenance


def verify(identity, versions, known_sources, panel, provenance):
    pd.testing.assert_frame_equal(identity[KEY], panel[KEY])
    assert not panel.duplicated(KEY).any() and panel.signal_date.max() <= CUTOFF
    assert versions.available_date.le(CUTOFF).all() and versions.version_id.is_unique
    assert versions.period_end.le(versions.source_filed).all()
    assert (pd.to_datetime(versions.available_date) - pd.to_datetime(versions.source_filed)).dt.days.eq(1).all()
    assert versions.value.notna().all() and np.isfinite(versions.value).all()
    for row in versions.itertuples(index=False):
        parts = json.loads(row.components_json)
        assert compute(row.feature, parts) == row.value
        assert parts[-1]['tag'] == ASSETS and Decimal(parts[-1]['usd']) > 0
        assert [part['tag'] for part in parts] == (list(DEFINITIONS[row.feature]) + ([ASSETS] if row.feature != 'asset_growth_same_filing' else []))
        assert all(part['end'] == row.period_end for part in parts[:-1])
        if row.feature != 'asset_growth_same_filing':
            assert parts[-1]['end'] == row.period_end
        else:
            assert 330 <= (date.fromisoformat(row.period_end) - date.fromisoformat(parts[-1]['end'])).days <= 400
        for part in parts:
            if part['tag'] in FLOWS and row.source_kind == 'sec_companyfacts':
                assert 330 <= (date.fromisoformat(part['end']) - date.fromisoformat(part['start'])).days + 1 <= 400
            else:
                assert not part['start']
    selected = provenance.loc[provenance.status.eq('observed')].merge(
        versions, on=['issuer_cik', 'feature', 'version_id'], validate='many_to_one')
    assert len(selected) == int(panel[list(DEFINITIONS)].notna().sum().sum())
    assert provenance.status.eq('observed').equals(provenance.version_id.notna())
    assert selected.source_filed.lt(selected.signal_date).all() and selected.available_date.le(selected.signal_date).all()
    age = (pd.to_datetime(selected.signal_date) - pd.to_datetime(selected.period_end)).dt.days
    assert age.between(0, 550).all()
    linked = selected.merge(identity[IDENTITY[:-2]], on=[*KEY, 'issuer_cik'], validate='many_to_one', suffixes=('', '_identity'))
    v1 = (linked.v1_cik.eq(linked.issuer_cik) & linked.issuer_link_valid_from.fillna('9999-12-31').le(linked.available_date)
          & linked.issuer_link_valid_to_exclusive.fillna('').gt(linked.available_date))
    same_name = (linked.edgar_cik.eq(linked.issuer_cik) & linked.identity_filing_date.fillna('9999-12-31').lt(linked.signal_date)
                 & linked.name_key_identity.eq(linked.name_key))
    assert (v1 | same_name).all()
    observed = panel.set_index(KEY)[list(DEFINITIONS)].stack().sort_index()
    pd.testing.assert_series_equal(observed, selected.set_index([*KEY, 'feature']).value.sort_index(), check_names=False)
    checks = ['2001-06-29', '2008-12-31', '2009-12-31', '2011-03-31', '2016-09-30', '2020-03-31', '2021-06-30']
    for signal in checks:
        rows = identity.loc[identity.signal_date.eq(signal)].reset_index(drop=True)
        assert not rows.empty
        past, future = versions.loc[versions.available_date.le(signal)], versions.loc[versions.available_date.gt(signal)]
        altered = pd.concat([past, future.assign(value=9e9)], ignore_index=True)
        expected = panel.loc[panel.signal_date.eq(signal)].reset_index(drop=True)
        for version_subset in (past, altered):
            comparison, _ = make_panel(rows, version_subset, known_sources)
            pd.testing.assert_frame_equal(expected, comparison)
    return checks


def write_coverage(identity, panel, provenance):
    keys = panel[['signal_date']].assign(s02_rows=1, cfo_rows=identity[EXACT].notna().astype(int))
    observed = panel[list(DEFINITIONS)].notna()
    counts = pd.concat([keys, observed.astype(int),
                        (observed & identity[EXACT].notna().to_numpy()[:, None]).astype(int).add_suffix('_and_cfo')], axis=1)
    counts['one_or_more_new'] = observed.any(axis=1)
    counts['all_new'] = observed.all(axis=1)
    counts['core_4_and_cfo'] = observed[list(DEFINITIONS)[:4]].all(axis=1) & identity[EXACT].notna()
    counts.groupby('signal_date').sum().to_csv(DEST / 'coverage_by_month.csv')
    counts.assign(year=counts.signal_date.str[:4]).drop(columns='signal_date').groupby('year').sum().to_csv(DEST / 'coverage_by_year.csv')
    provenance.groupby(['feature', 'status']).size().rename('rows').reset_index().to_csv(DEST / 'absence_counts.csv', index=False)
    return counts.drop(columns='signal_date').sum().astype(int).to_dict()


def primary_check(versions):
    accession = '0000320193-20-000096'
    url = f'{SEC}/320193/{accession.replace("-", "")}/aapl-20200926.htm'
    apple = versions.loc[versions.accession.eq(accession) & versions.period_end.eq('2020-09-26')]
    printed = {
        'net_income_parent_to_assets': [57411, 323888], 'cash_to_assets': [38016, 323888],
        'liabilities_to_assets': [258549, 323888], 'equity_parent_to_assets': [65339, 323888],
        'revenue_contracts_ex_tax_to_assets': [274515, 323888], 'capex_to_assets': [7309, 323888],
        'free_cash_flow_to_assets': [80674, 7309, 323888], 'asset_growth_same_filing': [323888, 338516],
    }
    result = []
    for feature, amounts in printed.items():
        row = apple.loc[apple.feature.eq(feature)].squeeze()
        assert row.source_filed == '2020-10-30'
        parts = json.loads(row.components_json)
        assert [Decimal(part['usd']) for part in parts] == [amount * 1_000_000 for amount in amounts], feature
        result.append({'issuer': 'Apple Inc.', 'accession': accession, 'source_filed': row.source_filed,
                       'period_end': row.period_end, 'url': url, 'feature': feature, 'printed_usd_millions': ' / '.join(map(str, amounts)),
                       'version_id': row.version_id})
    pd.DataFrame(result).to_csv(DEST / 'primary_checks.csv', index=False)


def verify_early(versions):
    apple = versions.loc[versions.accession.eq('0000912057-00-053623')]
    expected = {'cash_to_assets': [1191, 6803], 'liabilities_to_assets': [2696, 6803],
                'capex_to_assets': [107, 6803], 'free_cash_flow_to_assets': [826, 107, 6803]}
    for feature, amounts in expected.items():
        row = apple.loc[apple.feature.eq(feature)].squeeze()
        assert row.source_filed == '2000-12-14' and row.period_end == '2000-09-30'
        parts = json.loads(row.components_json)
        assert [Decimal(part['usd']) for part in parts] == [amount * 1_000_000 for amount in amounts], feature
    expected_rows = apple.loc[apple.feature.isin(expected), ['issuer_cik', 'feature', 'accession', 'source_filed',
                                                              'period_end', 'source_url', 'components_json', 'version_id']]
    expected_rows.to_csv(DEST / 'primary_checks_early.csv', index=False)


def main():
    global DEST
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--with-originals', action='store_true')
    args = cli.parse_args()
    if args.with_originals:
        DEST = ROOT / 'research/stages/s03/fundamental_expansion_early'
    DEST.mkdir(parents=True, exist_ok=True)
    identity = pd.read_parquet(BASE, columns=IDENTITY)
    assert identity.signal_date.max() <= CUTOFF
    ciks = set(identity.issuer_cik.dropna())
    versions, sources, counts = extract(ciks, load_reports(ciks))
    versions['source_kind'] = 'sec_companyfacts'
    known_sources = {row['issuer_cik'] for row in sources}
    inputs = [BASE, INDEX, REGISTER]
    extra_outputs = []
    if args.with_originals:
        print(f'Verified annual Companyfacts versions: {len(versions)}', flush=True)
        early, early_sources, counts['early_reports_reread'] = original_versions(ciks)
        verify_early(early)
        versions, reconciliation = reconcile_structured_original(versions, early)
        counts['early_parsed_feature_versions'] = len(early)
        counts['early_structured_agreements'] = int(reconciliation.within_printed_rounding.sum())
        counts['early_structured_conflicts'] = int(reconciliation.within_printed_rounding.eq(False).sum())
        known_sources.update(row['issuer_cik'] for row in early_sources)
        reconciliation.to_csv(DEST / 'original_structured_comparisons.csv', index=False)
        (DEST / 'early_sources.json').write_text(json.dumps(early_sources, indent=2) + '\n', encoding='utf8')
        extra_outputs = ['primary_checks_early.csv', 'original_structured_comparisons.csv', 'early_sources.json']
        inputs.append(ORIGINAL_INPUT)
    panel, provenance = make_panel(identity, versions, known_sources)
    checked = verify(identity, versions, known_sources, panel, provenance)
    primary_check(versions)
    coverage = write_coverage(identity, panel, provenance)
    panel.to_parquet(DEST / 'features_development.parquet', index=False, compression='zstd')
    versions.to_parquet(DEST / 'annual_versions.parquet', index=False, compression='zstd')
    provenance.to_parquet(DEST / 'provenance_development.parquet', index=False, compression='zstd')
    (DEST / 'sources.json').write_text(json.dumps(sources, indent=2) + '\n', encoding='utf8')
    outputs = ['features_development.parquet', 'annual_versions.parquet', 'provenance_development.parquet',
               'sources.json', 'absence_counts.csv', 'coverage_by_month.csv', 'coverage_by_year.csv', 'primary_checks.csv', *extra_outputs]
    command = 'python -m tools.data_foundation.s03_fundamental_expansion' + (' --with-originals' if args.with_originals else '')
    dependencies = [ROOT / 'tools/data_foundation/s03_panel_inputs.py', ROOT / 'tools/data_release/fundamentals/build.py']
    if args.with_originals:
        dependencies.extend(ROOT / f'tools/data_foundation/{name}.py' for name in ('s03_early_fundamental_rows', 's03_parse_annual', 's03_edgar'))
    run = {'feature_schema': DEFINITIONS, 'last_signal': CUTOFF, 'max_fact_age_days': 550, 'availability_lag_calendar_days': 1,
           'process': 'Deterministic offline data overlay; no models, outcome data, or random choices',
           'command': command, 'python': sys.version.split()[0], 'pandas': pd.__version__, 'numpy': np.__version__,
           'versions': len(versions), 'ciks_on_roster': len(ciks), 'ciks_with_snapshots': len(sources),
           'ciks_with_versions': versions.issuer_cik.nunique(), 'monthly_dates': panel.signal_date.nunique(),
           'primary_apple_2020_features_checked': 8, 'future_mutation_checked_signals': checked,
           'fact_diagnostics': dict(counts), 'coverage': coverage,
           'inputs': [file_info(path) for path in inputs],
           'code': file_info(ROOT / 'tools/data_foundation/s03_fundamental_expansion.py'),
           'code_dependencies': [file_info(path) for path in dependencies],
           'outputs': [file_info(DEST / name) for name in outputs]}
    (DEST / 'run.json').write_text(json.dumps(run, indent=2) + '\n', encoding='utf8')
    print(json.dumps(coverage, indent=2))


if __name__ == '__main__':
    main()
