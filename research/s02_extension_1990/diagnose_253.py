"""Read-only diagnostic of 253-session coverage; PRC is a scenario, not admission."""
import argparse
from pathlib import Path
import numpy as np
import pandas as pd
import exchange_calendars as xcals

from audit_dated_candles import daily_matrices, read_compressed_csv
from audit_daily_prices import BAR, START, END

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('inputs', type=Path)
parser.add_argument('audit_output', type=Path)
parser.add_argument('result_csv', type=Path)
args = parser.parse_args()
inputs, out = args.inputs, args.audit_output
links = pd.read_parquet(out / 'monthly_crosswalk.parquet').set_index(['date', 'ticker'])
assert len(links) == 120 * 500 and links.index.is_unique
calendar = xcals.get_calendar('XNYS', start='1988-12-01', end='2000-01-31')
dates = calendar.sessions_in_range(START, END).tz_localize(None)
labels = sorted(links.index.get_level_values('ticker').unique())
prices = pd.read_parquet(inputs / 'prices.parquet', columns=['date', 'ticker', *BAR],
                         filters=[('date', '>=', START), ('date', '<=', END)])
_, baseline = daily_matrices(prices.loc[prices.ticker.isin(labels)], dates, 'ticker')
baseline = baseline.reindex(columns=labels, fill_value=False).rolling(253).sum().eq(253)
di = dates.get_indexer(links.index.get_level_values('date'))
ti = baseline.columns.get_indexer(links.index.get_level_values('ticker'))
assert (di >= 0).all() and (ti >= 0).all()
base = pd.Series(baseline.to_numpy()[di, ti], index=links.index)
source = {}
for name in ('wiki', 'cmu'):
    pairs = pd.read_parquet(out / f'{name}_monthly_pairs.parquet')
    # A source is accepted only if exactly one alias passes the full window
    source[name] = pairs.groupby(['date', 'ticker']).valid_253.sum().eq(1).reindex(links.index, fill_value=False)
union = base | source['wiki'] | source['cmu']
permnos = set(links.permno.dropna().astype(int))
crsp = read_compressed_csv(inputs / 'crsp-kaggle-meliodaz.zip', dates, 'PERMNO', permnos, ['date', 'PERMNO', 'PRC'])
crsp = crsp.drop_duplicates(['date', 'PERMNO'], keep=False)
prc = crsp.pivot(index='date', columns='PERMNO', values='PRC').reindex(dates)
full = (prc.gt(0) & np.isfinite(prc)).rolling(253).sum().eq(253)
pi = full.columns.get_indexer(links.permno)
has_prc = pd.Series(False, index=links.index)
valid = pi >= 0
has_prc.iloc[np.flatnonzero(valid)] = full.to_numpy()[di[valid], pi[valid]]
missing_prc = ~has_prc
full_not_admitted = has_prc & ~union
no_full_not_admitted = missing_prc & ~union
# The residual pool and overlap identities explicitly allow baseline to lack full PRC
result = pd.DataFrame({
    'members': 1,
    'baseline': base.astype(int), 'wiki': source['wiki'].astype(int), 'cmu': source['cmu'].astype(int),
    'admitted_union': union.astype(int), 'full_positive_prc': has_prc.astype(int),
    'admitted_and_full_prc': (union & has_prc).astype(int),
    'admitted_without_full_prc': (union & missing_prc).astype(int),
    'not_admitted_full_prc': full_not_admitted.astype(int),
    'not_admitted_without_full_prc': no_full_not_admitted.astype(int),
    'unmapped': links.permno.isna().astype(int),
}).groupby(level='date').sum()
result['shortfall_200'] = (200 - result.admitted_union).clip(lower=0)
result['geometric_ceiling'] = result.admitted_union + result.not_admitted_full_prc
result['shortfall_after_geometric_ceiling'] = (200 - result.geometric_ceiling).clip(lower=0)
result['full_prc_covers_shortfall'] = (result.shortfall_200.gt(0) & result.shortfall_after_geometric_ceiling.eq(0))
old = pd.read_csv(out / 'monthly_dated_candles.csv', parse_dates=['date']).set_index('date')
for x, y in [('baseline','baseline_253'), ('wiki','wiki_253'), ('cmu','cmu_253'), ('admitted_union','union_253')]:
    pd.testing.assert_series_equal(result[x], old[y], check_names=False, check_dtype=False)
assert result.members.eq(500).all()
assert (result.admitted_union + result.not_admitted_full_prc + result.not_admitted_without_full_prc).eq(500).all()
assert (result.admitted_and_full_prc + result.admitted_without_full_prc).eq(result.admitted_union).all()
assert (result.admitted_and_full_prc + result.not_admitted_full_prc).eq(result.full_positive_prc).all()
assert result.admitted_union.ge(200).sum() == 46 and result.shortfall_200.gt(0).sum() == 74
result.to_csv(args.result_csv, lineterminator='\n')
failed = result[result.shortfall_200.gt(0)]
print('months',len(result),'admitted',result.admitted_union.ge(200).sum(),'not admitted',len(failed))
print('failed PRC could cover shortage', failed.full_prc_covers_shortfall.sum(), 'of',len(failed))
print('total issue-months admitted/deficit_pool_full_prc/deficit_pool_no_full_prc', failed[['admitted_union','not_admitted_full_prc','not_admitted_without_full_prc']].sum().to_dict())
print('sum shortfall',failed.shortfall_200.sum(),'shortfall after ceiling',failed.shortfall_after_geometric_ceiling.sum())
print('failed ranges',failed[['admitted_union','full_positive_prc','not_admitted_full_prc','not_admitted_without_full_prc','shortfall_200','geometric_ceiling','admitted_without_full_prc']].agg(['min','median','max']).to_string())
print('unmapped range',result.unmapped.min(), result.unmapped.max())
