"""Companion descriptive coverage/dependence figures; no model or return target."""
from pathlib import Path
import hashlib
import json
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT / 'research/first_research_results/openap_coverage'
PANEL = ROOT / 'data/first_research_us/openap_audit/selected_characteristics_2007_2021.parquet'


def main():
    cfg = json.loads((OUT / 'study_config.json').read_text(encoding='utf8'))
    source = json.loads((OUT / 'summary.json').read_text(encoding='utf8'))
    fields = cfg['features']
    data = pd.read_parquet(PANEL)
    finite = pd.DataFrame(np.isfinite(data[fields].to_numpy(dtype=float)), columns=fields)
    complete = finite.all(axis=1)
    counts = data.loc[complete].groupby('yyyymm').size().reindex(sorted(data.yyyymm.unique()), fill_value=0)
    months = data.groupby('yyyymm').size()
    report = {
        'study_id': 'openap-complete-case-20261117-01',
        'parent_study': cfg['study_id'],
        'feature_count': len(fields), 'source_security_months': len(data),
        'complete_case_rows': int(complete.sum()), 'complete_case_fraction': float(complete.mean()),
        'complete_case_distinct_permno': int(data.loc[complete, 'permno'].nunique()),
        'monthly_complete_rows': {'minimum': int(counts.min()), 'median': float(counts.median()), 'maximum': int(counts.max())},
        'pair_count_rule': cfg['minimum_pair_count'],
        'interpretation': 'Intersection of 12 author-defined signals; author-specific filters differ. Not a recommendation to use complete-case selection and not measured prediction quality.',
        'models_fitted': 0, 'outcomes_read': False,
        'code_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
    }
    (OUT / 'complete_case_analysis.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf8')
    pd.DataFrame({'source_rows': months, 'all12_complete_rows': counts, 'fraction': counts / months}).to_csv(OUT / 'complete_case_by_month.csv', index_label='yyyymm')
    plt.rcParams.update({'font.family': 'DejaVu Sans', 'font.size': 10, 'axes.spines.top': False, 'axes.spines.right': False})
    cov = pd.Series(source['feature_coverage']).sort_values()
    fig, ax = plt.subplots(figsize=(9.2, 5.9), layout='constrained')
    bars = ax.barh(cov.index, cov.values * 100, color='#287c79')
    ax.bar_label(bars, labels=[f'{v*100:.1f}%' for v in cov.values], padding=5)
    ax.set_xlim(0, 75)
    ax.set_xlabel('Доля конечных значений среди строк источника, %')
    ax.set_title('Покрытие фундаментальных сигналов OpenAP, 2007-2021', loc='left', fontsize=13, pad=14)
    ax.grid(axis='x', alpha=.17); ax.set_axisbelow(True)
    fig.suptitle('1 361 965 наблюдений; у сигналов разные правила отбора', x=.15, ha='left', y=.97, fontsize=9, color='#59666b')
    fig.savefig(OUT / 'feature_coverage.png', dpi=160)
    plt.close(fig)
    summary = pd.read_csv(OUT / 'correlation_summary.csv')
    matrix = pd.DataFrame(np.eye(len(fields)), index=fields, columns=fields)
    for row in summary.itertuples():
        matrix.loc[row.feature_left, row.feature_right] = row.median_spearman
        matrix.loc[row.feature_right, row.feature_left] = row.median_spearman
    fig, ax = plt.subplots(figsize=(10.2, 8.6), layout='constrained')
    im = ax.imshow(matrix, vmin=-1, vmax=1, cmap='RdBu_r')
    ax.set_xticks(range(len(fields)), fields, rotation=50, ha='right')
    ax.set_yticks(range(len(fields)), fields)
    for i in range(len(fields)):
        for j in range(len(fields)):
            value = matrix.iat[i, j]
            if not pd.isna(value):
                ax.text(j, i, f'{value:.2f}', ha='center', va='center', fontsize=8,
                        color='white' if abs(value) > .58 else '#1c3038')
    ax.set_title('Медиана месячных ранговых корреляций, 2007-2021\nРазные попарные покрытия; минимум 200 наблюдений в паре', loc='left', fontsize=12, pad=15)
    fig.colorbar(im, ax=ax, shrink=.75, label='Spearman')
    fig.savefig(OUT / 'feature_dependence.png', dpi=150)
    plt.close(fig)
    print(json.dumps(report, ensure_ascii=True))


if __name__ == '__main__':
    main()
