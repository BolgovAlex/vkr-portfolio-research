"""Descriptive study of a pinned public characteristics panel; no return labels."""
from pathlib import Path
from datetime import datetime, timezone
import csv
import hashlib
import json
import platform
import time

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parents[3]
RAW = ROOT / 'data/first_research_us/openap_raw/Predictors.parquet'
OUT = ROOT / 'research/first_research_results/openap_coverage'
DATA = ROOT / 'data/first_research_us/openap_audit'
FEATURES = ['BM', 'EP', 'CF', 'OperProf', 'Accruals', 'AssetGrowth', 'Cash',
            'Leverage', 'Investment', 'DebtIssuance', 'ChAssetTurnover', 'CashProd']
EXPECTED_HASH = '8ed1aae86e820bfe0233dcc49d8bee057e087c64afabd3a15dbe016d96171edd'
SOURCE_URL = ('https://huggingface.co/datasets/OpenSourceAP/CrossSection/resolve/'
              'ad1dfba5a6d80c4ce53ce6b8127f5a949dda1e40/'
              'Firm%20Level%20Characteristics/Predictors.parquet')


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def dump(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf8')


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    DATA.mkdir(parents=True, exist_ok=True)
    start = datetime.now(timezone.utc).isoformat()
    begin = time.perf_counter()
    cfg = {'study_id': 'openap-coverage-20261117-01', 'purpose': 'Feature coverage and dependence; no outcomes or model selection',
           'revision': 'ad1dfba5a6d80c4ce53ce6b8127f5a949dda1e40', 'source_url': SOURCE_URL,
           'first_month': 200701, 'last_month': 202112, 'features': FEATURES,
           'features_chosen_by': 'Economic groups and author dictionary, before inspecting correlations; not by published returns/significance',
           'minimum_pair_count': 200, 'correlation': 'within-month Spearman, pairwise complete; median over defined months',
           'seed': None, 'fitted_models': 0, 'source_sha256': EXPECTED_HASH}
    dump(OUT / 'study_config.json', cfg)
    assert RAW.stat().st_size == 1934347395, 'Download size differs from pinned file metadata'
    actual = digest(RAW)
    assert actual == EXPECTED_HASH, 'Pinned source hash mismatch'
    source = pq.ParquetFile(RAW)
    assert set(['permno', 'yyyymm'] + FEATURES).issubset(source.schema_arrow.names)
    chunks = []
    for batch in source.iter_batches(batch_size=65536, columns=['permno', 'yyyymm'] + FEATURES):
        frame = batch.to_pandas()
        keep = frame['yyyymm'].between(cfg['first_month'], cfg['last_month'])
        if keep.any():
            chunks.append(frame.loc[keep].copy())
    panel = pd.concat(chunks, ignore_index=True)
    assert not panel.empty
    assert panel['yyyymm'].between(200701, 202112).all()
    duplicates = int(panel.duplicated(['permno', 'yyyymm']).sum())
    assert duplicates == 0, 'Duplicate security-months need explicit handling before coverage study'
    panel = panel.sort_values(['yyyymm', 'permno'], kind='stable').reset_index(drop=True)
    pq.write_table(pa.Table.from_pandas(panel, preserve_index=False), DATA / 'selected_characteristics_2007_2021.parquet', compression='zstd')
    coverage = []
    yearly = []
    pairs = []
    for month, frame in panel.groupby('yyyymm', sort=True):
        for field in FEATURES:
            values = frame[field].to_numpy(dtype=float, na_value=np.nan)
            finite = np.isfinite(values)
            coverage.append({'yyyymm': int(month), 'feature': field, 'eligible_source_rows': len(frame),
                             'finite_rows': int(finite.sum()), 'finite_fraction': float(finite.mean()),
                             'nonfinite_present': int((~finite & ~pd.isna(values)).sum())})
        ranks = frame[FEATURES].replace([np.inf, -np.inf], np.nan).rank(method='average')
        matrix = frame[FEATURES].replace([np.inf, -np.inf], np.nan).corr(method='spearman', min_periods=200)
        for i, left in enumerate(FEATURES):
            for right in FEATURES[i+1:]:
                count = int((ranks[left].notna() & ranks[right].notna()).sum())
                value = matrix.loc[left, right]
                pairs.append({'yyyymm': int(month), 'feature_left': left, 'feature_right': right,
                              'pair_count': count, 'spearman': None if pd.isna(value) else float(value)})
    for year, frame in panel.groupby(panel['yyyymm'] // 100, sort=True):
        item = {'year': int(year), 'source_security_months': len(frame), 'distinct_permno': int(frame['permno'].nunique())}
        for field in FEATURES:
            item[field + '_finite_fraction'] = float(np.isfinite(frame[field].to_numpy(dtype=float, na_value=np.nan)).mean())
        yearly.append(item)
    pd.DataFrame(coverage).to_csv(OUT / 'coverage_by_month.csv', index=False)
    pd.DataFrame(yearly).to_csv(OUT / 'coverage_by_year.csv', index=False)
    pair_frame = pd.DataFrame(pairs)
    pair_frame.to_csv(OUT / 'correlations_by_month.csv', index=False)
    corr_summary = pair_frame.groupby(['feature_left', 'feature_right'], sort=False).agg(
        median_spearman=('spearman', 'median'), defined_months=('spearman', 'count'),
        minimum_pair_count=('pair_count', 'min'), median_pair_count=('pair_count', 'median')).reset_index()
    corr_summary.to_csv(OUT / 'correlation_summary.csv', index=False)
    supports = panel.groupby('yyyymm')['permno'].nunique()
    report = {
        'study_id': cfg['study_id'], 'status': 'completed_descriptive_study', 'started_at': start,
        'ended_at': datetime.now(timezone.utc).isoformat(), 'seconds': time.perf_counter() - begin,
        'source': {'url': SOURCE_URL, 'sha256': actual, 'bytes': RAW.stat().st_size,
                   'file_rows_all_periods_from_footer': source.metadata.num_rows, 'file_fields': len(source.schema_arrow)},
        'analyzed_months': [int(panel.yyyymm.min()), int(panel.yyyymm.max())],
        'analyzed_rows': len(panel), 'distinct_permno': int(panel.permno.nunique()), 'duplicates': duplicates,
        'monthly_distinct_permno': {'minimum': int(supports.min()), 'median': float(supports.median()), 'maximum': int(supports.max())},
        'feature_coverage': {field: float(np.isfinite(panel[field].to_numpy(dtype=float, na_value=np.nan)).mean()) for field in FEATURES},
        'environment': {'python': platform.python_version(), 'numpy': np.__version__, 'pandas': pd.__version__, 'pyarrow': pa.__version__},
        'code_sha256': digest(Path(__file__)), 'fitted_models': 0, 'return_labels_read': False,
        'limits': ['PERMNO is a source security identifier; issuer/price/event linkage for the thesis is not established.',
                   'Author definitions contain different sample filters and accounting lags. Nonmissing does not prove historical vintage correctness.',
                   'Pairwise correlations use varying supports; high correlation is not predictive power or portfolio benefit.',
                   'No 2022-2025 feature rows are in the analyzed panel; the source full historical snapshot remains locally available.',
                   'No price labels, portfolios, strategy ranking or final test was evaluated.'],
    }
    dump(OUT / 'summary.json', report)
    manifest = {'study_id': cfg['study_id'], 'config_sha256': digest(OUT / 'study_config.json'),
                'source_sha256': actual, 'files': [{'file': p.relative_to(ROOT).as_posix(), 'bytes': p.stat().st_size, 'sha256': digest(p)}
                for p in [DATA / 'selected_characteristics_2007_2021.parquet', *sorted(OUT.glob('*.csv')), OUT / 'summary.json']]}
    dump(OUT / 'manifest.json', manifest)
    print(json.dumps({k: report[k] for k in ['status', 'analyzed_rows', 'distinct_permno', 'monthly_distinct_permno', 'feature_coverage', 'seconds']}, ensure_ascii=True), flush=True)


if __name__ == '__main__':
    main()
