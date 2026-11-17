"""Descriptive data research only. No fitting, trading or portfolio simulation."""
from pathlib import Path
from collections import defaultdict, Counter
from decimal import Decimal, InvalidOperation
from datetime import date
import csv
import hashlib
import io
import json
import statistics
import zipfile

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'research/audits/2026-11-17_fundamentals'
OUT.mkdir(parents=True, exist_ok=True)
SELECTED = {'DFP': {2010, 2015, 2020}, 'ITR': {2011, 2015, 2020}}
FORMS = {'BPA': '1', 'BPP': '2.03', 'DRE': '3.01', 'DFC_MI': '6.01'}


def rows(archive, name):
    with archive.open(name) as source:
        yield from csv.DictReader(io.TextIOWrapper(source, encoding='latin1'), delimiter=';')


def summary(values):
    return {'min': min(values), 'median': statistics.median(values), 'max': max(values)} if values else None


def main():
    inventory, probes, source_hashes = [], [], []
    all_cnpj = set()
    for kind, filename in [('DFP', 'VKR_CVM_DFP_2010_2026.zip'), ('ITR', 'VKR_CVM_ITR_2011_2026.zip')]:
        path = ROOT / 'data/external_archives' / filename
        h = hashlib.sha256()
        with path.open('rb') as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b''):
                h.update(block)
        source_hashes.append({'file': filename, 'bytes': path.stat().st_size, 'sha256': h.hexdigest()})
        with zipfile.ZipFile(path) as outer:
            for entry in outer.infolist():
                if not entry.filename.endswith('.zip'):
                    continue
                year = int(Path(entry.filename).stem[-4:])
                with zipfile.ZipFile(io.BytesIO(outer.read(entry))) as inner:
                    metadata = list(rows(inner, f'{kind.lower()}_cia_aberta_{year}.csv'))
                    by_period = defaultdict(list)
                    for row in metadata:
                        all_cnpj.add(row['CNPJ_CIA'])
                        by_period[(row['CNPJ_CIA'], row['DT_REFER'])].append(row)
                    inventory.append({
                        'kind': kind, 'year': year, 'source_zip': entry.filename,
                        'csv_members': sum(x.filename.lower().endswith('.csv') for x in inner.infolist()),
                        'uncompressed_bytes': sum(x.file_size for x in inner.infolist()),
                        'metadata_rows': len(metadata), 'metadata_cnpj': len({x['CNPJ_CIA'] for x in metadata}),
                        'company_periods': len(by_period),
                        'company_periods_multiple_filing_versions': sum(len({x['VERSAO'] for x in rs}) > 1 for rs in by_period.values()),
                    })
                    if year not in SELECTED[kind]:
                        continue
                    coverage, tables = {}, []
                    for form, top_code in FORMS.items():
                        member = f'{kind.lower()}_cia_aberta_{form}_con_{year}.csv'
                        if member not in inner.namelist():
                            continue
                        versions, codes, labels = defaultdict(set), Counter(), Counter()
                        units, currencies, durations = Counter(), Counter(), Counter()
                        n_rows = n_latest = bad_numbers = 0
                        example = []
                        present = set()
                        for row in rows(inner, member):
                            n_rows += 1
                            if row['ORDEM_EXERC'] != 'ÚLTIMO':
                                continue
                            n_latest += 1
                            key = (row['CNPJ_CIA'], row['DT_REFER'])
                            versions[key].add(int(row['VERSAO']))
                            units[row['ESCALA_MOEDA']] += 1
                            currencies[row['MOEDA']] += 1
                            try:
                                if not Decimal(row['VL_CONTA']).is_finite():
                                    bad_numbers += 1
                            except InvalidOperation:
                                bad_numbers += 1
                            if row['CD_CONTA'] != top_code:
                                continue
                            present.add(key)
                            codes[row['CD_CONTA']] += 1
                            labels[row['DS_CONTA']] += 1
                            if row.get('DT_INI_EXERC') and row.get('DT_FIM_EXERC'):
                                durations[(date.fromisoformat(row['DT_FIM_EXERC']) - date.fromisoformat(row['DT_INI_EXERC'])).days + 1] += 1
                            if row['CNPJ_CIA'] == '00.000.000/0001-91':
                                example.append(row)
                        coverage[form] = present
                        matched = latest_only = missing_metadata = multi_numeric = 0
                        delays, delayed = [], []
                        for key, observed_versions in versions.items():
                            meta = by_period.get(key, [])
                            if not meta:
                                missing_metadata += 1
                                continue
                            matched += 1
                            meta_latest = max(int(x['VERSAO']) for x in meta)
                            latest_only += observed_versions == {meta_latest}
                            multi_numeric += len(observed_versions) > 1
                            for version in observed_versions:
                                exact = [x for x in meta if int(x['VERSAO']) == version]
                                if not exact:
                                    continue
                                first = min(x['DT_RECEB'] for x in meta)
                                version_date = min(x['DT_RECEB'] for x in exact)
                                delta = (date.fromisoformat(version_date) - date.fromisoformat(first)).days
                                if delta > 0:
                                    delays.append(delta)
                                    if len(delayed) < 3:
                                        delayed.append({'cnpj': key[0], 'period': key[1], 'numeric_version': version,
                                                        'first_filed': first, 'this_version_filed': version_date, 'delay_days': delta})
                        tables.append({
                            'member': member, 'financial_rows_read': n_rows, 'current_exercise_rows': n_latest,
                            'company_periods': len(versions), 'matched_metadata': matched,
                            'only_latest_numeric_version': latest_only, 'multiple_numeric_versions': multi_numeric,
                            'without_metadata': missing_metadata, 'delayed_numeric_versions': len(delays),
                            'revision_delay_days': summary(delays), 'delayed_examples': delayed,
                            'nonfinite_or_invalid_numeric_rows': bad_numbers,
                            'currency_counts': dict(currencies), 'scale_counts': dict(units),
                            'sample_account_code': top_code, 'sample_account_company_periods': len(present),
                            'sample_account_labels': dict(labels), 'sample_flow_duration_days': dict(durations),
                            'banco_brasil_current_exercise_example': example,
                        })
                    sets = list(coverage.values())
                    probe = {'kind': kind, 'year': year, 'consolidated_tables': tables,
                             'company_periods_in_all_four_sample_accounts': len(set.intersection(*sets)) if len(sets) == 4 else None}
                    probes.append(probe)
                    print(json.dumps({'completed': f'{kind}-{year}', 'tables': len(tables), 'rows_read': sum(x['financial_rows_read'] for x in tables)}), flush=True)
    report = {
        'checked_on': '2026-11-17', 'purpose': 'Descriptive suitability research for fundamental ML, not a portfolio implementation',
        'source_files': source_hashes,
        'archive_inventory': {'annual_archives': len(inventory), 'csv_members': sum(x['csv_members'] for x in inventory),
                              'uncompressed_bytes': sum(x['uncompressed_bytes'] for x in inventory),
                              'metadata_rows': sum(x['metadata_rows'] for x in inventory), 'distinct_metadata_cnpj': len(all_cnpj)},
        'inventory_by_archive': inventory, 'financial_probes': probes,
        'actual_financial_rows_read': sum(t['financial_rows_read'] for p in probes for t in p['consolidated_tables']),
        'financial_years_probed': {k: sorted(v) for k, v in SELECTED.items()},
        'limits': [
            'Full 67-million-row financial recount not performed; all metadata and six selected annual archives were inspected.',
            'CNPJ is a legal entity, not a mapped tradable share. No price linkage is established here.',
            'Sample account codes are coverage probes, not a universally approved cross-sector semantic mapping.',
            'Metadata publication dates may be day-only and numeric archives can contain later revisions.',
            'No model, feature selection or market backtest was run. Financial probes precede 2022.',
        ],
    }
    (OUT / 'cvm_fundamental_suitability.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf8')
    print(json.dumps({'inventory': report['archive_inventory'], 'actual_financial_rows_read': report['actual_financial_rows_read'], 'report': str(OUT / 'cvm_fundamental_suitability.json')}, ensure_ascii=True), flush=True)


if __name__ == '__main__':
    main()
