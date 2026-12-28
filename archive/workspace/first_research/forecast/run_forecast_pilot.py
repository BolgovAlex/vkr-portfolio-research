"""Exploratory forecast research. This program never constructs a portfolio.

Modes prepare/self-check do not fit an estimator. Mode run requires an accepted
configuration and an externally supplied exact config hash. Only the bounded
data/first_research_us input tree is allowed.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import gzip
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[3]
if ROOT.name == '.research_work':
    ROOT = ROOT.parent


def sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def dump(path: Path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf8')


def now():
    return datetime.now(timezone.utc).isoformat()


class SampleAdmissionError(ValueError):
    """Registered sample is insufficient; never turn it into a scored success."""


def data_path(name: str) -> Path:
    path = (ROOT / name).resolve()
    if not path.is_relative_to((ROOT / 'data/first_research_us').resolve()):
        raise ValueError('Input is outside the permitted first-research tree')
    return path


def imports():
    global np, pd
    import numpy as np
    import pandas as pd


def model_imports():
    global StandardScaler, Ridge, HistGradientBoostingRegressor, SimpleImputer
    from sklearn.preprocessing import StandardScaler
    from sklearn.linear_model import Ridge
    from sklearn.ensemble import HistGradientBoostingRegressor
    from sklearn.impute import SimpleImputer


def iso_series(dates, suffix):
    return pd.to_datetime(dates.dt.strftime('%Y-%m-%d') + suffix, utc=True)


def build_panel(prices, cfg):
    """Features consume own-price prefixes; future endpoints are labels only."""
    prices = prices.copy()
    prices['date'] = pd.to_datetime(prices['date'])
    if (prices['date'] > cfg['inputs']['source_date_max']).any():
        raise ValueError('Forbidden post-2021 input row')
    if (prices['date'] < cfg['inputs']['source_date_min']).any():
        raise ValueError('Input precedes the registered source window')
    if prices.duplicated(['instrument_id', 'date']).any():
        raise ValueError('Duplicate instrument/date input; reconcile before fitting')
    prices['adjclose'] = pd.to_numeric(prices['adjclose'], errors='coerce')
    prices['volume'] = pd.to_numeric(prices['volume'], errors='coerce')
    good = np.isfinite(prices['adjclose']) & (prices['adjclose'] > 0)
    coverage = {'input_rows': len(prices), 'invalid_price_rows': int((~good).sum()),
                'source_instruments': int(prices['instrument_id'].nunique()),
                'price_basis': 'provider adjusted close analytical proxy; execution not established'}
    prices = prices.loc[good].sort_values(['instrument_id', 'date'])
    ends = prices.groupby(prices['date'].dt.to_period('M'))['date'].max().sort_values()
    calendar = pd.DatetimeIndex(ends.to_numpy())
    all_months = pd.period_range(calendar.min().to_period('M'), calendar.max().to_period('M'), freq='M')
    # Preserve holes if an entire month is absent; never bridge a missing month.
    end_by_month = pd.Series(calendar, index=calendar.to_period('M')).reindex(all_months)
    frames = []
    missing_end = 0
    for key, group in prices.groupby('instrument_id', sort=True):
        group = group.set_index('date').sort_index()
        p = group['adjclose']
        ret = p / p.shift(1) - 1
        vol = group['volume'].where(group['volume'] > 0)
        daily = pd.DataFrame(index=group.index)
        daily['daily_volatility_21'] = ret.rolling(21, min_periods=21).std(ddof=1)
        daily['daily_volatility_63'] = ret.rolling(63, min_periods=63).std(ddof=1)
        daily['drawdown_252'] = p / p.rolling(252, min_periods=252).max() - 1
        daily['log_volume_ratio_21_252'] = np.log(vol.rolling(21, min_periods=15).mean() / vol.rolling(252, min_periods=180).mean())
        daily.loc[np.arange(len(daily)) < 252, :] = np.nan
        monthly_p = pd.Series(np.nan, index=all_months)
        observed = end_by_month.notna()
        monthly_p.loc[observed] = p.reindex(pd.DatetimeIndex(end_by_month[observed])).to_numpy()
        monthly = pd.DataFrame(index=all_months)
        for lag in [1, 3, 6, 12]:
            monthly[f'return_{lag}m'] = monthly_p / monthly_p.shift(lag) - 1
        monthly['momentum_12m_skip_1m'] = monthly_p.shift(1) / monthly_p.shift(12) - 1
        d_values = daily.reindex(pd.DatetimeIndex(end_by_month[observed]))
        for col in daily.columns:
            monthly[col] = np.nan
            monthly.loc[observed, col] = d_values[col].to_numpy()
        monthly['target'] = monthly_p.shift(-1) / monthly_p - 1
        monthly['signal_date'] = end_by_month.to_numpy()
        monthly['label_date'] = end_by_month.shift(-1).to_numpy()
        monthly['instrument_id'] = key
        monthly['ticker'] = str(group['ticker'].iloc[0])
        missing_end += int(monthly_p.isna().sum())
        monthly = monthly[monthly_p.notna() & monthly['signal_date'].notna()].copy()
        monthly['signal_month'] = monthly.index.astype(str)
        frames.append(monthly.reset_index(drop=True))
    panel = pd.concat(frames, ignore_index=True)
    panel['panel_mean_return_1m'] = panel.groupby('signal_date')['return_1m'].transform('mean')
    panel['panel_mean_daily_volatility_63'] = panel.groupby('signal_date')['daily_volatility_63'].transform('mean')
    panel['feature_available_at'] = iso_series(panel['signal_date'], 'T22:00:00+00:00')
    panel['signal_at'] = iso_series(panel['signal_date'], 'T23:00:00+00:00')
    panel['label_end'] = iso_series(panel['label_date'], 'T21:00:00+00:00')
    panel['label_available_at'] = iso_series(panel['label_date'], 'T22:00:00+00:00')
    panel['label_status'] = np.where(np.isfinite(panel['target']), 'known_in_saved_bounded_snapshot', 'missing_endpoint')
    panel['label_version'] = 'bounded_snapshot_adjusted_proxy'
    panel['market_features_complete'] = np.isfinite(panel[cfg['market_features']]).all(axis=1)
    coverage.update({'prepared_asset_months': len(panel), 'complete_market_feature_rows': int(panel['market_features_complete'].sum()),
                     'missing_month_end_cells': missing_end, 'missing_label_rows': int((~np.isfinite(panel['target'])).sum()),
                     'signal_months': int(panel['signal_date'].nunique()), 'per_signal_feature_assets':
                     {str(k.date()): int(v) for k, v in panel[panel['market_features_complete']].groupby('signal_date').size().items()}})
    return panel.sort_values(['signal_date', 'instrument_id']).reset_index(drop=True), coverage


def causal_training_mask(panel, fit_at):
    return ((panel['signal_at'] < fit_at) & (panel['label_end'] < fit_at)
            & (panel['label_available_at'] < fit_at) & np.isfinite(panel['target'])
            & (panel['feature_available_at'] <= panel['signal_at']))


def read_fundamental_csv(path, declared_sha256, reader=None):
    """Require exact admitted bytes both before and after CSV parsing."""
    if (not isinstance(declared_sha256, str) or len(declared_sha256) != 64
            or any(c not in '0123456789abcdef' for c in declared_sha256)):
        raise ValueError('Fundamental admission must declare a valid monthly_features_sha256')
    before = sha(path)
    if before != declared_sha256:
        raise ValueError('Fundamental CSV does not match its admitted SHA256 before reading')
    result = (reader or pd.read_csv)(path, parse_dates=['signal_date'])
    after = sha(path)
    if after != declared_sha256:
        raise ValueError('Fundamental CSV changed during reading')
    return result, {'declared_sha256': declared_sha256, 'before_read_sha256': before,
                    'after_read_sha256': after}


def fundamental_row_mask(merged, cfg):
    cols = cfg['fundamental_track']['fundamental_columns']
    finite = np.isfinite(merged[cols].apply(pd.to_numeric, errors='coerce')).sum(axis=1)
    allowed = ((merged['fundamental_available_at'] <= merged['signal_at'])
               & (finite >= cfg['fundamental_track']['minimum_nonmissing_fundamental_fields']))
    if 'source_filed' in merged:
        allowed &= pd.to_datetime(merged['source_filed']).dt.date < merged['signal_date'].dt.date
    cap = cfg['fundamental_track'].get('maximum_reporting_age_days')
    if cap is not None:
        age = pd.to_numeric(merged['f_reporting_age_days'], errors='coerce')
        allowed &= age.between(0, cap, inclusive='both')
    return allowed


def fundamental_join(panel, cfg):
    path = data_path(cfg['inputs']['fundamentals'])
    admission_path = data_path(cfg['inputs']['fundamental_admission'])
    if not path.is_file() or not admission_path.is_file():
        return None, {'status': 'skipped', 'reason': 'fundamental_file_or_admission_missing'}
    admission = json.loads(admission_path.read_text(encoding='utf-8-sig'))
    if admission.get('status') != 'accepted_for_exploratory_ablation':
        return None, {'status': 'skipped', 'reason': 'fundamental_admission_not_accepted'}
    fund, hash_checks = read_fundamental_csv(path, admission.get('monthly_features_sha256'))
    cap = cfg['fundamental_track'].get('maximum_reporting_age_days')
    if cap is not None and admission.get('freshness_rule', {}).get('max_days') != cap:
        raise ValueError('Fundamental admission and config have different reporting-age caps')
    cols = cfg['fundamental_track']['fundamental_columns']
    required = ['instrument_id', 'signal_date', 'feature_available_at'] + cols
    if any(col not in fund for col in required):
        raise ValueError('Fundamental contract columns missing')
    if fund.duplicated(['instrument_id', 'signal_date']).any():
        raise ValueError('Ambiguous fundamental instrument/date rows')
    fund['fundamental_available_at'] = pd.to_datetime(fund['feature_available_at'], utc=True)
    fund = fund.drop(columns='feature_available_at')
    merged = panel.merge(fund, on=['instrument_id', 'signal_date'], how='left', validate='one_to_one', suffixes=('', '_fund'))
    allowed = fundamental_row_mask(merged, cfg)
    merged['fundamentals_admitted_here'] = allowed
    merged = merged[allowed].copy()
    return merged, {'status': 'input_admitted', 'source_rows': len(fund), 'common_rows': len(merged),
                    'rows_not_admitted': int((~allowed).sum()), 'admission_sha256': sha(admission_path),
                    'fundamental_input_sha256': hash_checks['after_read_sha256'],
                    'fundamental_sha256_checks': hash_checks, 'maximum_reporting_age_days': cap,
                    'scope': admission}


def scores(predictions, baseline='historical', minimum_scored_assets=200):
    from scipy.stats import spearmanr
    rows = []
    model_cols = [x for x in predictions.columns if x.startswith('pred_')]
    if not np.isfinite(predictions[model_cols].to_numpy(dtype=float)).all():
        raise ValueError('Nonfinite forecast: method-specific scoring masks are forbidden')
    for day, group in predictions.groupby('signal_date', sort=True):
        for name in model_cols:
            valid = np.isfinite(group['target'])
            g = group[valid]
            if len(g) < minimum_scored_assets:
                raise SampleAdmissionError(f'{day}: fewer than {minimum_scored_assets} known common labels; no silent date deletion')
            y, pred, control = g['target'].to_numpy(), g[name].to_numpy(), g['pred_' + baseline].to_numpy()
            rank = None
            if len(g) >= 3 and np.ptp(pred) > 0 and np.ptp(y) > 0:
                value = float(spearmanr(pred, y).statistic)
                rank = value if np.isfinite(value) else None
            rows.append({'signal_date': str(pd.Timestamp(day).date()), 'model': name[5:], 'n': len(g),
                         'MSE': float(np.mean((pred-y)**2)), 'MAE': float(np.mean(abs(pred-y))),
                         'bias': float(np.mean(pred-y)), 'benchmark_MSE': float(np.mean((control-y)**2)),
                         'rank_IC': rank, 'unscored_rows': int(len(group)-len(g))})
    frame = pd.DataFrame(rows)
    result = {}
    for name, group in frame.groupby('model'):
        denominator = float(group['benchmark_MSE'].sum())
        ic = group['rank_IC'].dropna()
        result[name] = {'OOS_R2': float(1-group['MSE'].sum()/denominator) if denominator > 0 else None,
                        'MSE': float(group['MSE'].mean()), 'MAE': float(group['MAE'].mean()),
                        'bias': float(group['bias'].mean()), 'mean_rank_IC': float(ic.mean()) if len(ic) else None,
                        'median_rank_IC': float(ic.median()) if len(ic) else None,
                        'rank_IC_IQR': float(ic.quantile(.75)-ic.quantile(.25)) if len(ic) else None,
                        'rank_IC_dates': len(ic), 'dates': len(group), 'asset_months_scored': int(group['n'].sum())}
    return frame, result


class Study:
    def __init__(self, cfg, folder):
        self.cfg, self.folder = cfg, folder
        self.begin = time.perf_counter()
        self.fits = 0
        self.attempts = []

    def budget_check(self):
        if time.perf_counter()-self.begin > self.cfg['budget']['max_wall_seconds']:
            raise RuntimeError('Registered wall-time budget exceeded')
        if self.fits >= self.cfg['budget']['max_total_estimator_fits']:
            raise RuntimeError('Registered estimator-fit budget exceeded')

    def fit_predict(self, train, test, columns, family, parameter, attempt_id):
        self.budget_check()
        self.fits += 1
        start = time.perf_counter()
        X = train[columns].to_numpy(dtype=float)
        Xt = test[columns].to_numpy(dtype=float)
        y = train['target'].to_numpy()
        # Equal aggregate weight per unique training date, normalized to mean 1.
        n_by_day = train.groupby('signal_date')['instrument_id'].transform('size').to_numpy()
        weights = 1/n_by_day
        weights /= weights.mean()
        record = {'attempt_id': attempt_id, 'family': family, 'parameter': parameter,
                  'train_rows': len(train), 'train_dates': int(train['signal_date'].nunique()),
                  'train_max_label_available_at': train['label_available_at'].max().isoformat(),
                  'predict_rows': len(test), 'status': 'running'}
        try:
            # Only train learns medians and which fields had missing values.
            # keep_empty_features preserves all-empty columns as a technical
            # zero placeholder plus their missing flag, never a financial fact.
            imputer = SimpleImputer(strategy='median', add_indicator=True, keep_empty_features=True)
            imputer.fit(X)
            record['all_empty_training_columns'] = [columns[i] for i in np.flatnonzero(np.isnan(X).all(axis=0))]
            X = imputer.transform(X)
            Xt = imputer.transform(Xt)
            if family == 'ridge':
                scaler = StandardScaler().fit(X, sample_weight=weights)
                model = Ridge(alpha=parameter, fit_intercept=True)
                model.fit(scaler.transform(X), y, sample_weight=weights)
                output = model.predict(scaler.transform(Xt))
            else:
                params = self.cfg['market_track']['hist_gradient_boosting']
                model = HistGradientBoostingRegressor(max_leaf_nodes=parameter,
                    max_iter=params['max_iter'], learning_rate=params['learning_rate'],
                    min_samples_leaf=params['min_samples_leaf'], l2_regularization=params['l2_regularization'],
                    early_stopping=False, random_state=self.cfg['budget']['seed'])
                model.fit(X, y, sample_weight=weights)
                output = model.predict(Xt)
            if np.shape(output) != (len(test),) or not np.isfinite(output).all():
                raise ValueError('Estimator produced nonfinite or incorrectly shaped forecasts')
            record['status'] = 'completed'
            return output
        except Exception as exc:
            record.update({'status': 'failed', 'error': f'{type(exc).__name__}: {exc}'})
            raise
        finally:
            record['seconds'] = time.perf_counter()-start
            self.attempts.append(record)
            with (self.folder/'attempts.jsonl').open('a', encoding='utf8') as stream:
                stream.write(json.dumps(record, ensure_ascii=False) + '\n')

    def annual(self, panel, years, variants, last_month, feature_columns, track):
        outputs, eligibility = [], []
        min_count = self.cfg['split']['minimum_training_labels_per_asset']
        for year in range(years[0], years[1]+1):
            selection = panel[(panel['signal_date'].dt.year == year) & (panel['signal_month'] <= last_month)]
            if not len(selection):
                raise SampleAdmissionError(f'{track}-{year}: no registered prediction dates')
            first_day = selection['signal_date'].min()
            fit_at = pd.Timestamp(str(first_day.date())+'T22:30:00+00:00')
            train = panel[causal_training_mask(panel, fit_at) & panel['market_features_complete']].copy()
            counts = train.groupby('instrument_id').size()
            eligible = counts[counts >= min_count].index
            train = train[train['instrument_id'].isin(eligible)]
            test = selection[selection['instrument_id'].isin(eligible) & selection['market_features_complete']].copy()
            threshold = self.cfg['universe']['minimum_scored_assets_per_date'] if track.startswith('market') else self.cfg['fundamental_track']['minimum_scored_assets_per_date']
            # Forecast eligibility is based only on known features/history.
            # Missing future endpoints are handled by scoring, not used to
            # decide whether the forecast would have been emitted.
            date_counts = test.groupby('signal_date').size()
            eligibility.append({'year': year, 'fit_at': fit_at.isoformat(), 'training_rows': len(train),
                                'eligible_assets': len(eligible), 'prediction_rows': len(test),
                                'low_coverage_dates': [str(x.date()) for x in date_counts[date_counts < threshold].index],
                                'missing_target_rows': int((~np.isfinite(test['target'])).sum())})
            expected_dates = selection['signal_date'].unique()
            if (len(train) < self.cfg['split']['minimum_train_rows'] or not len(test)
                    or len(date_counts) != len(expected_dates) or (date_counts < threshold).any()):
                raise SampleAdmissionError(f'{track}-{year}: insufficient registered feature/history sample; no silent fold deletion')
            hist = train.sort_values('signal_date').groupby('instrument_id')['target'].apply(lambda x: x.tail(60).mean())
            out = test[['instrument_id', 'ticker', 'signal_date', 'signal_month', 'signal_at', 'label_end',
                        'label_available_at', 'label_version', 'target']].copy()
            out['fit_at'] = fit_at
            out['pred_historical'] = out['instrument_id'].map(hist)
            out['pred_zero'] = 0.0
            if not np.isfinite(out[['pred_historical', 'pred_zero']].to_numpy(dtype=float)).all():
                raise ValueError('Control forecasts must be finite for every common row')
            for name, family, parameter, cols in variants:
                out['pred_'+name] = self.fit_predict(train, test, cols, family, parameter, f'{track}-{year}-{name}')
            outputs.append(out)
        return pd.concat(outputs, ignore_index=True), eligibility


def self_checks(cfg):
    """Pure synthetic feature/mask checks; no model fitting."""
    imports()
    days = pd.bdate_range('2007-01-01', '2012-12-31')
    data = []
    for key, shift in [('research_symbol:A', 0), ('research_symbol:B', 1)]:
        for j, day in enumerate(days):
            data.append((key, key[-1], day, 50 + shift + .02*j + np.sin(j/15), 1000+j))
    raw = pd.DataFrame(data, columns=['instrument_id', 'ticker', 'date', 'adjclose', 'volume'])
    base, _ = build_panel(raw, cfg)
    changed = raw.copy()
    cutoff = pd.Timestamp('2010-12-31')
    changed.loc[changed['date'] > cutoff, 'adjclose'] *= 10
    altered, _ = build_panel(changed, cfg)
    before = base[base['signal_date'] <= cutoff].set_index(['instrument_id', 'signal_date'])
    after = altered[altered['signal_date'] <= cutoff].set_index(['instrument_id', 'signal_date'])
    np.testing.assert_allclose(before[cfg['market_features']], after[cfg['market_features']], equal_nan=True)
    fit_at = pd.Timestamp('2011-01-31T22:30:00Z')
    mask = causal_training_mask(base, fit_at)
    assert (base.loc[mask, 'label_end'] < fit_at).all()
    assert (base.loc[mask, 'label_available_at'] < fit_at).all()
    test = base.copy()
    index = test.index[mask][0]
    test.loc[index, 'label_available_at'] = fit_at + pd.Timedelta(days=1)
    assert not causal_training_mask(test, fit_at).loc[index]
    forbidden = raw.iloc[:1].copy()
    forbidden['date'] = pd.Timestamp('2022-01-01')
    rejected = False
    try:
        build_panel(forbidden, cfg)
    except ValueError:
        rejected = True
    assert rejected
    # The last tuning signal must have a label available before the 2017 boundary.
    assert cfg['split']['last_selection_signal_month'] <= '2016-11'
    from sklearn.impute import SimpleImputer
    synthetic_train = np.array([[1., np.nan, np.nan], [3., 4., np.nan], [5., 8., np.nan]])
    synthetic_future = np.array([[np.nan, 1000000., np.nan]])
    imputer = SimpleImputer(strategy='median', add_indicator=True, keep_empty_features=True)
    imputer.fit(synthetic_train)
    saved = imputer.statistics_.copy()
    transformed = imputer.transform(synthetic_future)
    np.testing.assert_array_equal(imputer.statistics_, saved)
    assert transformed[0, 0] == 3.0 and transformed[0, 2] == 0.0
    assert np.isfinite(transformed).all()
    assert 2 in imputer.indicator_.features_
    # The freshness boundary is a pre-fit data gate, not an outcome-tuned filter.
    cap = cfg['fundamental_track'].get('maximum_reporting_age_days')
    if cap is not None:
        synthetic = pd.DataFrame({c: [1., 1., 1., 1.] for c in cfg['fundamental_track']['fundamental_columns']})
        synthetic['f_reporting_age_days'] = [cap-1, cap, cap+1, cap]
        synthetic['signal_date'] = pd.Timestamp('2018-01-31')
        synthetic['signal_at'] = pd.Timestamp('2018-01-31T23:00:00Z')
        synthetic['fundamental_available_at'] = pd.to_datetime(['2018-01-30T00:00:00Z']*3+['2018-02-01T00:00:00Z'])
        synthetic['source_filed'] = '2018-01-29'
        assert fundamental_row_mask(synthetic, cfg).tolist() == [True, True, False, False]
    with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as temporary:
        path = Path(temporary)/'synthetic_fundamental.csv'
        path.write_text('signal_date,value\n2017-01-31,1\n', encoding='utf8')
        declared = sha(path)
        read_fundamental_csv(path, declared)
        try:
            read_fundamental_csv(path, '0'*64)
        except ValueError:
            pass
        else:
            raise AssertionError('Declared fundamental SHA mismatch was not rejected')
        def mutate_after_read(p, **kwargs):
            frame = pd.read_csv(p, **kwargs)
            p.write_text(p.read_text(encoding='utf8')+'2017-02-28,2\n', encoding='utf8')
            return frame
        try:
            read_fundamental_csv(path, declared, reader=mutate_after_read)
        except ValueError:
            pass
        else:
            raise AssertionError('Fundamental file mutation during reading was not rejected')
    return {'status': 'passed', 'checks': ['future-price invariance of historical features', 'both label timing filters',
            'unpublished completed target rejected', 'post2021 input rejected', 'selection-month cutoff',
            'training-only median invariant to future transform; test NaN and all-empty training column handled',
            'fundamental reporting-age boundary and future filing availability',
            'fundamental declared SHA before/after reading; mismatch and in-read mutation rejected'],
            'model_fit_performed': False, 'synthetic_preprocessor_fit_performed': True, 'synthetic_only': True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', default='research/first_research/forecast_pilot_protocol.json')
    parser.add_argument('--mode', choices=['self-check', 'prepare', 'run'], default='self-check')
    parser.add_argument('--expected-config-sha256')
    parser.add_argument('--run-id')
    parser.add_argument('--with-fundamentals', action='store_true')
    parser.add_argument('--self-check-output', default='research/first_research/forecast_causal_self_checks.json')
    args = parser.parse_args()
    config_path = (ROOT/args.config).resolve()
    cfg = json.loads(config_path.read_text(encoding='utf-8-sig'))
    for name in ['OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS']:
        os.environ[name] = str(cfg['budget']['threads'])
    if args.mode == 'self-check':
        result = self_checks(cfg)
        result['configuration_sha256'] = sha(config_path)
        result['code_sha256'] = sha(Path(__file__))
        output = (ROOT/args.self_check_output).resolve()
        if not output.is_relative_to((ROOT/'research/first_research').resolve()):
            raise ValueError('Self-check evidence must remain in research/first_research')
        dump(output, result)
        print(json.dumps(result));return
    if not args.run_id or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-' for c in args.run_id):
        raise ValueError('An explicit safe unique run-id is required')
    if args.mode == 'run':
        if cfg['run_authorization']['status'] != 'accepted_for_exploratory_run':
            raise PermissionError('Configuration has not been accepted; no fit performed')
        if not args.expected_config_sha256 or sha(config_path) != args.expected_config_sha256:
            raise PermissionError('Exact accepted configuration hash is required; no fit performed')
    imports()
    path = data_path(cfg['inputs']['prices'])
    if not path.is_file():
        raise FileNotFoundError(path)
    folder = ROOT/'research/first_research/runs'/args.run_id
    if folder.exists():
        raise FileExistsError('Never overwrite an earlier research attempt')
    folder.mkdir(parents=True)
    started = now()
    manifest = {'run_id': args.run_id, 'status': 'running', 'question_id': cfg['question'], 'reason_for_run': cfg['study_type'],
                'stage': 'development_exploratory', 'protocol_id': cfg['id'], 'code_version_or_hash': sha(Path(__file__)),
                'input_hashes': {str(path.relative_to(ROOT)): sha(path)}, 'configuration_sha256': sha(config_path),
                'data_period': [cfg['inputs']['source_date_min'], cfg['inputs']['source_date_max']],
                'fit_label_cutoff': 'per annual fit, label_end and label_available_at strictly earlier',
                'configuration': cfg, 'seed': cfg['budget']['seed'], 'started_at': started, 'ended_at': None,
                'outputs': [], 'metrics': {}, 'errors': [], 'review': {'scope': 'exploratory forecasts only'},
                'student_decision': 'research authorized; specific config accepted by parent before fit', 'supersedes': None}
    shutil.copy2(config_path, folder/'frozen_config.json')
    dump(folder/'run_manifest.json', manifest)
    try:
        required = ['instrument_id', 'ticker', 'date', 'adjclose', 'volume']
        price_manifest_path = data_path(cfg['inputs']['price_manifest'])
        price_manifest = json.loads(price_manifest_path.read_text(encoding='utf-8-sig'))
        manifest['input_hashes'][str(price_manifest_path.relative_to(ROOT))] = sha(price_manifest_path)
        if price_manifest.get('panel_sha256') != manifest['input_hashes'][str(path.relative_to(ROOT))]:
            raise ValueError('Price panel does not match its source manifest')
        admission_path = data_path(cfg['inputs']['price_admission'])
        if not admission_path.is_file():
            raise PermissionError('Authoritative named identity/price admission must exist before preparation or fitting')
        price_admission = None
        if admission_path.is_file():
            price_admission = json.loads(admission_path.read_text(encoding='utf-8-sig'))
            manifest['input_hashes'][str(admission_path.relative_to(ROOT))] = sha(admission_path)
            if args.mode == 'run' and not price_admission.get('fit_allowed', False):
                raise PermissionError('Price admission does not permit exploratory fitting')
            if price_admission.get('panel_sha256') != manifest['input_hashes'][str(path.relative_to(ROOT))]:
                raise ValueError('Price admission references a different panel')
            if price_admission.get('manifest_sha256') != manifest['input_hashes'][str(price_manifest_path.relative_to(ROOT))]:
                raise ValueError('Price admission references a different source manifest')
        named = [x for x in price_manifest['instruments'] if x.get('needs_named_identity_review')]
        # Manual review flags are not equivalent to hard identity conflicts.
        # Only the pre-fit admission list can exclude complete series.
        excluded_tickers = set(price_admission.get('excluded_tickers', []))
        excluded_ids = {x['instrument_id'] for x in price_manifest['instruments'] if x.get('ticker') in excluded_tickers}
        prices = pd.read_csv(path, usecols=required, parse_dates=['date'])
        if sha(path) != manifest['input_hashes'][str(path.relative_to(ROOT))]:
            raise ValueError('Price source changed during preparation')
        loaded_symbols_before = int(prices['instrument_id'].nunique())
        excluded_rows = int(prices['instrument_id'].isin(excluded_ids).sum())
        prices = prices[~prices['instrument_id'].isin(excluded_ids)].copy()
        panel, coverage = build_panel(prices, cfg)
        coverage.update({'loaded_instruments_before_named_exclusions': loaded_symbols_before,
                         'named_identity_exclusion_instruments': sorted(excluded_ids),
                         'soft_identity_review_instruments': sorted(x['instrument_id'] for x in named if x['instrument_id'] not in excluded_ids),
                         'named_identity_excluded_rows': excluded_rows,
                         'source_manifest_status': price_manifest.get('status'),
                         'price_admission': price_admission})
        if coverage['source_instruments'] < cfg['universe']['minimum_successfully_loaded_symbols']:
            raise ValueError('Not enough loaded symbols for the registered scale')
        panel.to_csv(folder/'prepared_panel.csv.gz', index=False, compression='gzip')
        dump(folder/'coverage.json', coverage)
        dump(folder/'input_hashes.json', manifest['input_hashes'])
        dump(folder/'environment.json', {'python': sys.version, 'platform': platform.platform(), 'numpy': np.__version__, 'pandas': pd.__version__})
        if args.mode == 'prepare':
            manifest['status'] = 'prepared_no_fit'
            manifest['metrics'] = {'coverage': coverage}
        else:
            model_imports()
            import sklearn
            env = json.loads((folder/'environment.json').read_text(encoding='utf8'));env['sklearn'] = sklearn.__version__;dump(folder/'environment.json', env)
            checks = self_checks(cfg);dump(folder/'causal_self_checks.json', checks)
            study = Study(cfg, folder)
            columns = cfg['market_features']
            ridge_grid = cfg['market_track']['ridge']['alpha_grid']
            hgb_grid = cfg['market_track']['hist_gradient_boosting']['max_leaf_nodes_grid']
            variants = [(f'ridge_{i}', 'ridge', value, columns) for i, value in enumerate(ridge_grid)]
            variants += [(f'hgb_{i}', 'hgb', value, columns) for i, value in enumerate(hgb_grid)]
            selection, selection_admission = study.annual(panel, cfg['split']['parameter_selection_signal_years'], variants,
                                                          cfg['split']['last_selection_signal_month'], columns, 'market_selection')
            if not (selection['label_available_at'] < pd.Timestamp(cfg['split']['selection_freeze_before'])).all():
                raise ValueError('Selection outcome violates the registered 2017 information boundary')
            selection.to_csv(folder/'selection_predictions.csv.gz', index=False, compression='gzip')
            selection_scores, selection_summary = scores(selection, minimum_scored_assets=cfg['universe']['minimum_scored_assets_per_date'])
            ridge_i = min(range(len(ridge_grid)), key=lambda i: (selection_summary[f'ridge_{i}']['MSE'], i))
            hgb_i = min(range(len(hgb_grid)), key=lambda i: (selection_summary[f'hgb_{i}']['MSE'], i))
            selection_scores.to_csv(folder/'selection_metrics_by_date.csv', index=False)
            choices = {'ridge_alpha': ridge_grid[ridge_i], 'hgb_max_leaf_nodes': hgb_grid[hgb_i], 'information_cutoff': cfg['split']['selection_freeze_before']}
            dump(folder/'selected_parameters.json', choices)
            chosen = [('ridge', 'ridge', ridge_grid[ridge_i], columns), ('hgb', 'hgb', hgb_grid[hgb_i], columns)]
            evaluation, evaluation_admission = study.annual(panel, cfg['split']['pilot_evaluation_signal_years'], chosen,
                                                             cfg['split']['last_scored_signal_month'], columns, 'market_evaluation')
            evaluation['pred_equal_mean'] = (evaluation['pred_ridge']+evaluation['pred_hgb'])/2
            evaluation.to_csv(folder/'evaluation_predictions.csv.gz', index=False, compression='gzip')
            by_date, evaluation_summary = scores(evaluation, minimum_scored_assets=cfg['universe']['minimum_scored_assets_per_date'])
            by_date.to_csv(folder/'metrics_by_date.csv', index=False)
            error_frame = evaluation[[x for x in evaluation if x.startswith('pred_')]].sub(evaluation['target'], axis=0)
            error_frame.corr().to_csv(folder/'error_correlations.csv')
            fundamental_result = {'status': 'not_requested'}
            if args.with_fundamentals:
                matched, fundamental_result = fundamental_join(panel, cfg)
                if matched is not None:
                    fund_columns = columns+cfg['fundamental_track']['fundamental_columns']
                    paired = [('fixed_market', 'ridge', 100.0, columns), ('fixed_fundamental', 'ridge', 100.0, fund_columns)]
                    try:
                        expected = panel[(panel['signal_date'].dt.year.between(*cfg['split']['pilot_evaluation_signal_years']))
                                         & (panel['signal_month'] <= cfg['split']['last_scored_signal_month'])]['signal_date'].unique()
                        if not set(expected).issubset(set(matched['signal_date'].unique())):
                            raise SampleAdmissionError('Fundamental common support omits a whole registered evaluation date')
                        # Admission first, without fitting any fundamental model.
                        probe, fund_admission = study.annual(matched, cfg['split']['pilot_evaluation_signal_years'], [],
                                                             cfg['split']['last_scored_signal_month'], fund_columns, 'fundamental_admission')
                        scores(probe, minimum_scored_assets=cfg['fundamental_track']['minimum_scored_assets_per_date'])
                    except SampleAdmissionError as exc:
                        fundamental_result.update({'status': 'skipped_registered_sample_insufficient', 'reason': str(exc), 'fits': 0})
                    else:
                        fund_predictions, fund_admission = study.annual(matched, cfg['split']['pilot_evaluation_signal_years'], paired,
                                                                          cfg['split']['last_scored_signal_month'], fund_columns, 'fundamental')
                        fund_predictions.to_csv(folder/'fundamental_predictions.csv.gz', index=False, compression='gzip')
                        fund_by_date, fund_summary = scores(fund_predictions, minimum_scored_assets=cfg['fundamental_track']['minimum_scored_assets_per_date'])
                        fund_by_date.to_csv(folder/'fundamental_metrics_by_date.csv', index=False)
                        fundamental_result.update({'metrics': fund_summary, 'annual_admission': fund_admission})
            summary = {'status': 'completed_forecast_research', 'selected_parameters': choices, 'selection_metrics': selection_summary,
                       'evaluation_metrics': evaluation_summary, 'fundamental_track': fundamental_result,
                       'fits': study.fits, 'elapsed_seconds': time.perf_counter()-study.begin,
                       'annual_selection_admission': selection_admission, 'annual_evaluation_admission': evaluation_admission,
                       'limits': cfg['not_claimed']}
            dump(folder/'summary.json', summary)
            manifest['status'] = 'completed_forecast_research'
            manifest['metrics'] = summary
    except Exception as exc:
        manifest['status'] = 'failed'
        manifest['errors'].append({'type': type(exc).__name__, 'message': str(exc)})
        raise
    finally:
        manifest['ended_at'] = now()
        manifest['outputs'] = [p.name for p in folder.iterdir() if p.is_file()]
        dump(folder/'run_manifest.json', manifest)
        print(json.dumps({'run_id': args.run_id, 'status': manifest['status'], 'folder': str(folder)}))


if __name__ == '__main__':
    main()
