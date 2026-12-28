"""Descriptive diagnostics on the proposed INITIAL TRAIN period only; no strategy fitting."""
from pathlib import Path
import sys, json, hashlib
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / '.research_work' / 'plot_deps'))
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

OUT = ROOT / 'research' / 'time_series_diagnostics'
OUT.mkdir(exist_ok=True)
source = ROOT / 'data' / 'pilot_us_stocks' / 'prices_daily.csv'
chunks = pd.read_csv(source, usecols=['date', 'ticker', 'adjclose'], chunksize=10000)
data = pd.concat([c[c['date'] <= '2013-12-31'] for c in chunks], ignore_index=True)
assert not data.duplicated(['date', 'ticker']).any()
p = data.pivot(index='date', columns='ticker', values='adjclose').sort_index()
assert len(p.columns) == 12 and p.notna().all().all() and (p > 0).all().all()
r = np.log(p).diff().dropna()
assert r.index.max() <= '2013-12-31'
pairs = [('AAPL', 'MSFT'), ('JPM', 'BAC'), ('XOM', 'CVX')]
pair_records = []
for a,b in pairs:
    pair_records.append({'a':a,'b':b,'pearson_log_returns':r[a].corr(r[b]),
                         'spearman_log_returns':r[a].rank().corr(r[b].rank()),
                         'pearson_adjusted_levels':p[a].corr(p[b])})
acf = pd.DataFrame({'return_lag1':[r[t].autocorr(1) for t in r],
                    'absolute_return_lag1':[r[t].abs().autocorr(1) for t in r],
                    'squared_return_lag1':[(r[t]**2).autocorr(1) for t in r]}, index=r.columns)
annual = []
tri = np.triu_indices(len(r.columns), 1)
for year, part in r.groupby(r.index.str[:4]):
    annual.append({'year':year,'days':len(part),'average_pairwise_pearson':float(part.corr().to_numpy()[tri].mean())})
rolling_pairs = []
for i,a in enumerate(r.columns):
    for b in r.columns[i+1:]: rolling_pairs.append(r[a].rolling(63, min_periods=63).corr(r[b]))
average_corr = pd.concat(rolling_pairs, axis=1).mean(axis=1)
rolling_vol = r.rolling(21, min_periods=21).std().median(axis=1)*np.sqrt(252)*100
diagnostics = pd.DataFrame({'average_pair_correlation_63d':average_corr,'median_stock_volatility_21d_annualized_pct':rolling_vol})
summary = {'status':'descriptive training-period diagnostics, not forecasts or a portfolio backtest',
           'source':str(source.relative_to(ROOT)), 'source_sha256':hashlib.sha256(source.read_bytes()).hexdigest(),
           'price_dates':[p.index.min(),p.index.max()], 'return_dates':[r.index.min(),r.index.max()],
           'price_rows':len(data),'return_days':len(r),'tickers':list(r.columns),'pair_count':len(tri[0]),
           'definition':'log of successive provider adjusted-close ratios; corporate event cash-flow validation remains separate',
           'acf_lag1_medians':acf.median().to_dict(), 'annual_average_correlations':annual,
           'preselected_pair_correlations':pair_records,
           'rolling_window_note':'63 and 21 days selected for illustration, not tuned or adopted as strategy parameters',
           'limitations':['12 retrospectively selected surviving stocks', 'no significance or predictive-performance claim',
                         '2007-2013 proposed initial training period only; no 2014-2025 outcome diagnostics']}
(OUT/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf8')
acf.to_csv(OUT/'lag1_autocorrelations.csv',index_label='ticker')
diagnostics.to_csv(OUT/'rolling_diagnostics.csv',index_label='date')
plt.rcParams.update({'font.family':'DejaVu Sans','font.size':10})
fig, axes = plt.subplots(2,1,figsize=(11,7),sharex=True,layout='constrained')
dates=pd.to_datetime(diagnostics.index)
axes[0].plot(dates,average_corr,color='#146c77',lw=1.6)
axes[0].set_title('Связи между акциями меняются со временем',loc='left',fontweight='bold')
axes[0].set_ylabel('Средняя корреляция\n66 пар, окно 63 дня')
axes[0].set_ylim(-.05,1)
axes[1].plot(dates,rolling_vol,color='#b86429',lw=1.6)
axes[1].set_ylabel('Медианная волатильность\nакций, % годовых')
axes[1].set_title('Волатильность: окно 21 день, масштабирование на 252 дня',loc='left',fontsize=10)
for ax in axes: ax.grid(alpha=.18);ax.spines[['top','right']].set_visible(False)
fig.suptitle('12 акций США, только начальный обучающий период 2007-2013',fontsize=12)
fig.savefig(OUT/'correlation_and_volatility.png',dpi=150)
plt.close(fig)
print(json.dumps(summary,ensure_ascii=True,indent=2))
