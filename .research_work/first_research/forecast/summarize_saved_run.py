"""Display registered metrics from the completed pilot; no fitting/reselection."""
from pathlib import Path
from datetime import datetime, timezone
import hashlib
import json

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
RUN = ROOT / 'research/first_research/runs/forecast_pilot_20261117_r2_01'
OUT = ROOT / 'research/first_research_results/forecast_diagnostics'


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def dump(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf8')


def main():
    if OUT.exists():
        raise FileExistsError('Preserve previous descriptive output')
    OUT.mkdir(parents=True)
    summary = json.loads((RUN / 'summary.json').read_text(encoding='utf8'))
    assert summary['status'] == 'completed_forecast_research' and summary['fits'] == 35
    dump(OUT / 'display_config.json', {
        'parent_run': RUN.name, 'parent_summary_sha256': digest(RUN / 'summary.json'),
        'purpose': 'Readable display of registered saved metrics, plus descriptive calendar-year breakdown. No fit, reselection or significance testing.',
        'created_at': datetime.now(timezone.utc).isoformat(), 'code_sha256': digest(Path(__file__))})
    tables = []
    for track, field in [('market', summary['evaluation_metrics']), ('fundamental_pair', summary['fundamental_track']['metrics'])]:
        for model, metrics in field.items():
            tables.append({'track': track, 'model': model, **metrics})
    pd.DataFrame(tables).to_csv(OUT / 'scores_2017_2021.csv', index=False)
    years = []
    for track, filename in [('market', 'metrics_by_date.csv'), ('fundamental_pair', 'fundamental_metrics_by_date.csv')]:
        dates = pd.read_csv(RUN / filename, parse_dates=['signal_date'])
        dates['year'] = dates['signal_date'].dt.year
        for (year, model), group in dates.groupby(['year', 'model']):
            years.append({'track': track, 'year': int(year), 'model': model,
                          'dates': len(group), 'MSE': float(group.MSE.mean()),
                          'MAE': float(group.MAE.mean()), 'OOS_R2': float(1-group.MSE.sum()/group.benchmark_MSE.sum()),
                          'mean_rank_IC': None if group.rank_IC.isna().all() else float(group.rank_IC.mean()),
                          'asset_months_scored': int(group.n.sum())})
    pd.DataFrame(years).to_csv(OUT / 'scores_by_year.csv', index=False)
    names = ['historical', 'ridge', 'zero', 'equal_mean', 'hgb']
    labels = ['Историческое среднее', 'Ridge', 'Нулевой прогноз', 'Среднее двух моделей', 'Бустинг']
    values = [100 * summary['evaluation_metrics'][name]['OOS_R2'] for name in names]
    fig, ax = plt.subplots(figsize=(10.5, 5.5), layout='constrained')
    ax.barh(labels, values, color=['#64748b' if value == 0 else '#b45349' for value in values])
    for i, value in enumerate(values):
        ax.text(value-0.08 if value < 0 else 0.08, i, f'{value:.2f}%', ha='right' if value < 0 else 'left', va='center')
    ax.axvline(0, color='#475569', linewidth=.8)
    ax.set_xlim(-8, 1)
    ax.invert_yaxis()
    ax.set_xlabel('OOS R² относительно исторического среднего; ниже нуля - больше ошибка')
    ax.set_title('Первый прогнозный пилот, 2017-2021\n59 месяцев, общая оценка по 27 799 меткам')
    ax.spines[['top', 'right']].set_visible(False)
    fig.savefig(OUT / 'forecast_comparison.png', dpi=150)
    plt.close(fig)
    market = summary['fundamental_track']['metrics']['fixed_market']
    fundamental = summary['fundamental_track']['metrics']['fixed_fundamental']
    dump(OUT / 'fundamental_difference.json', {
        'scope': 'Paired fixed Ridge100, identical SEC-fresh support only',
        'market_MSE': market['MSE'], 'market_plus_fundamental_MSE': fundamental['MSE'],
        'relative_MSE_reduction_fraction': 1-fundamental['MSE']/market['MSE'],
        'OOS_R2_difference_percentage_points': 100*(fundamental['OOS_R2']-market['OOS_R2']),
        'MAE_change': fundamental['MAE']-market['MAE'],
        'mean_rank_IC_change': fundamental['mean_rank_IC']-market['mean_rank_IC'],
        'interpretation': 'Tiny MSE change with worse MAE and mean Rank IC. No uncertainty intervals or established robust benefit; not comparable to the broad market-track sample.'})
    files = [p for p in OUT.iterdir() if p.is_file()]
    dump(OUT / 'manifest.json', {'files': [{'path': p.relative_to(ROOT).as_posix(), 'bytes': p.stat().st_size, 'sha256': digest(p)} for p in sorted(files)]})
    print(json.dumps({'status': 'completed_saved_result_display', 'out': str(OUT), 'models_fitted': 0}))


if __name__ == '__main__':
    main()
