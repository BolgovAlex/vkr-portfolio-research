"""Run the annual development comparison on the expanded S03 release."""

from argparse import ArgumentParser
import json
import platform
import traceback
import warnings

import lightgbm as lgb
import numpy as np
import pandas as pd
import pyarrow
import scipy
from scipy.special import logit
import sklearn
from sklearn.exceptions import ConvergenceWarning
from sklearn.linear_model import LogisticRegression, Ridge

from tools.data_foundation.s02_aon_overlay import repair_relative_window
from tools.model_v1.common import ROOT, dump, read, sha, utc_now
from tools.model_v1.stacking import equal_date_weights
from tools.s05_final.run import ranks
from tools.s05_expanded.metrics import evaluate


REPORT = ROOT / 'research/stages/s05/expanded'
RUNS = ROOT / 'runs/s05_expanded'
RELEASE = 'research/stages/s03/feature_release'
DAILY = 'research/data_foundation/s02_daily'
PROVENANCE = 'research/data_foundation/s03/provenance_development.parquet'
FUND_RECEIPT = 'research/data_foundation/s03/verification.json'
AON_MANIFEST = 'research/stages/s02/aon_overlay/manifest.json'
SESSIONS = 'data/long_history/market/sessions.csv'
KEYS = ['signal_date', 'security_id']
INPUTS = [
    f'{RELEASE}/manifest.json', f'{RELEASE}/development_features.parquet',
    f'{RELEASE}/development_labels.parquet', PROVENANCE, FUND_RECEIPT,
    f'{DAILY}/manifest.json', f'{DAILY}/development_signal_windows.parquet',
    f'{DAILY}/development_warmup_closes.parquet', AON_MANIFEST, SESSIONS,
]
CODE = [
    'tools/s05_expanded/run.py', 'tools/s05_expanded/metrics.py',
    'tools/data_foundation/s02_aon_overlay.py', 'tools/model_v1/common.py',
    'tools/model_v1/stacking.py', 'tools/s05_final/run.py',
]


def environment():
    return {
        'python': platform.python_version(), 'numpy': np.__version__,
        'scipy': scipy.__version__, 'pandas': pd.__version__, 'pyarrow': pyarrow.__version__,
        'scikit_learn': sklearn.__version__, 'lightgbm': lgb.__version__,
    }


def receipts():
    hashes = {path: sha(ROOT / path) for path in INPUTS}
    for receipt in (f'{RELEASE}/manifest.json', f'{DAILY}/manifest.json', FUND_RECEIPT):
        manifest = read(ROOT / receipt)
        for entry in manifest['outputs']:
            if entry['path'] in hashes:
                assert hashes[entry['path']] == entry['sha256'], entry['path']
    assert hashes[SESSIONS] == read(ROOT / DAILY / 'manifest.json')['original_input_hashes'][SESSIONS]
    return {'inputs': hashes, 'code': {path: sha(ROOT / path) for path in CODE},
            'protocol': sha(REPORT / 'protocol.json'), 'versions': environment()}


def shifted_momentum(frame, cutoff):
    sessions = pd.read_csv(ROOT / SESSIONS, usecols=['date'], parse_dates=['date']).date
    sessions = pd.Index(sessions.loc[sessions.le(cutoff)])
    windows = pd.read_parquet(ROOT / DAILY / 'development_signal_windows.parquet')
    mapping = frame[KEYS].merge(windows, on=KEYS, validate='one_to_one')
    assert mapping[KEYS].equals(frame[KEYS])
    daily = pd.read_parquet(ROOT / DAILY / 'development_warmup_closes.parquet')
    assert daily.session_date.max() == cutoff
    quotes = daily.pivot(index='session_date', columns='provider_ticker', values='adjusted_close_archive')
    quotes = quotes.reindex(sessions)
    clocks = daily.groupby('session_date').assumed_available_at_utc.agg(['min', 'max']).reindex(sessions)
    position = sessions.get_indexer(frame.signal_date)
    ticker_index = quotes.columns.get_indexer(mapping.provider_ticker)
    assert (position >= 22).all() and (ticker_index >= 0).all()
    assert clocks['min'].equals(clocks['max'])
    assert (clocks['max'].iloc[position].array <= frame.signal_at_utc.array).all()
    assert (clocks['max'].iloc[position - 1].array < frame.signal_at_utc.array).all()
    values = quotes.to_numpy()
    contemporaneous = values[position, ticker_index] / values[position - 21, ticker_index] - 1
    shifted = values[position - 1, ticker_index] / values[position - 22, ticker_index] - 1
    repair = read(ROOT / AON_MANIFEST)['daily_relative_adjustment']
    aon = mapping.security_id.eq(repair['security_id']) & mapping.provider_ticker.eq(repair['provider_ticker'])
    archive_aon = daily.loc[daily.provider_ticker.eq(repair['provider_ticker'])].set_index('session_date')
    for i in mapping.index[aon]:
        for lag, result in [(0, contemporaneous), (1, shifted)]:
            left, right = position[i] - lag - 21, position[i] - lag
            days = sessions[left:right + 1]
            source = archive_aon.loc[days, 'source']
            if source.eq(repair['provider_source']).all():
                corrected = repair_relative_window(
                    quotes.loc[days, repair['provider_ticker']], repair,
                    security_id=repair['security_id'], provider_ticker=repair['provider_ticker'],
                    provider_source=repair['provider_source'], as_of_utc=frame.at[i, 'signal_at_utc'],
                )
                result[i] = corrected.iloc[-1] / corrected.iloc[0] - 1
    assert np.allclose(contemporaneous, frame.momentum_21, rtol=0, atol=1e-12)
    assert np.isfinite(shifted).all()
    return shifted


def load_panel(cfg):
    cutoff = pd.Timestamp(cfg['development_end'])
    cfo = cfg['cfo_field']
    features = pd.read_parquet(ROOT / RELEASE / 'development_features.parquet')
    provenance = pd.read_parquet(
        ROOT / PROVENANCE, columns=[*KEYS, cfo, 'signal_at_utc', 'available_date', 'period_end',
                                   'source_filed', 'source_kind', 'fundamental_link_kind'],
    )
    provenance.signal_date = pd.to_datetime(provenance.signal_date)
    frame = features.merge(provenance, on=KEYS, suffixes=('', '_source'), validate='one_to_one')
    assert frame[KEYS].equals(features[KEYS])
    assert frame.signal_date.max() == cutoff and frame.signal_at_utc.notna().all()
    assert frame[cfo].equals(frame.pop(f'{cfo}_source'))
    cfo_mask = frame[cfo].notna()
    report = frame.loc[cfo_mask]
    period_end = pd.to_datetime(report.period_end)
    available_date = pd.to_datetime(report.available_date)
    filed_date = pd.to_datetime(report.source_filed)
    assert (period_end <= filed_date).all()
    assert (filed_date < available_date).all()
    assert (available_date.dt.tz_localize('UTC') < report.signal_at_utc).all()
    assert report.source_kind.isin(['sec_companyfacts_exact_pair', 'sec_original_annual_statement']).all()
    age = (report.signal_date - period_end).dt.days
    assert age.between(0, 550).all()
    frame['cfo_age'] = (age / 550).reindex(frame.index, fill_value=0)
    frame['cfo_present'] = cfo_mask
    frame['cfo_rank'] = ranks(frame, cfo)
    for field in cfg['market_fields']:
        frame['rank_' + field] = ranks(frame, field)
    frame['momentum_21_shifted'] = shifted_momentum(frame, cutoff)
    frame['reversal'] = -frame.rank_momentum_21
    frame['reversal_shifted'] = -ranks(frame, 'momentum_21_shifted')
    frame['fixed_mix'] = 0.5 * (frame.reversal + frame.cfo_rank)
    frame['log_volatility'] = np.log(frame.volatility_63_annualized.clip(lower=1e-6))
    labels = pd.read_parquet(ROOT / RELEASE / 'development_labels.parquet')
    assert frame[KEYS].equals(labels[KEYS])
    frame = frame.merge(labels, on=KEYS, validate='one_to_one').rename(
        columns={'provider_adjusted_return_proxy': 'y'})
    known = frame.y.notna()
    assert frame.loc[known, 'label_end_date'].between(frame.loc[known, 'signal_date'], cutoff).all()
    assert frame.loc[known, 'available_at_utc'].le(cutoff.tz_localize('UTC') + pd.Timedelta(days=1)).all()
    assert frame.loc[known, 'available_at_utc'].ge(
        frame.loc[known, 'label_end_date'].dt.tz_localize('UTC')).all()
    assert np.isfinite(frame.loc[known, 'y']).all()
    frame['downside_observed'] = frame.y.le(cfg['downside_threshold']).where(known).astype(float)
    return frame


def mature_rows(frame, boundary):
    date_pass = frame.signal_at_utc.lt(boundary)
    end_pass = frame.label_end_date.lt(boundary.tz_localize(None))
    return frame.loc[date_pass & end_pass & frame.available_at_utc.lt(boundary) & frame.y.notna()]


def sample_window(frame, boundary, size):
    train = mature_rows(frame, boundary)
    dates = train.signal_date.drop_duplicates().sort_values().iloc[-size:]
    assert len(dates) == size and np.diff(pd.PeriodIndex(dates, freq='M').asi8).tolist() == [1] * (size - 1)
    return train.loc[train.signal_date.isin(dates)].copy()


def residual(frame):
    return frame.y - frame.groupby('signal_date').y.transform('mean')


def chronology(train):
    return {
        'training_rows': len(train),
        'training_date_count': int(train.signal_date.nunique()),
        'training_signal_min': train.signal_date.min().isoformat(),
        'training_signal_max': train.signal_date.max().isoformat(),
        'last_label_end': train.label_end_date.max().isoformat(),
        'last_label_available': train.available_at_utc.max().isoformat(),
    }


def fit_tree(train, forecast, fields, cfg, target, group=False):
    settings = {**cfg['tree_settings'], 'random_state': cfg['seed']}
    weights = equal_date_weights(train.signal_date)
    if group:
        model = lgb.LGBMRanker(**settings, objective='lambdarank',
                               lambdarank_truncation_level=cfg['rank_truncation_level'],
                               label_gain=list(range(cfg['rank_label_grades'])))
        sizes = train.groupby('signal_date', sort=False).size().to_numpy()
        model.fit(train[fields], target, group=sizes, sample_weight=weights, eval_at=cfg['rank_eval_at'])
    else:
        model = lgb.LGBMRegressor(**settings, objective='regression')
        model.fit(train[fields], target, sample_weight=weights)
    assert model.n_estimators_ <= cfg['tree_settings']['n_estimators']
    details = {'iterations': model.n_estimators_, 'feature_splits': model.feature_importances_.tolist()}
    return model.predict(forecast[fields]), details


def fit_logistic(train, test, target, weights, settings):
    with warnings.catch_warnings():
        warnings.simplefilter('error', ConvergenceWarning)
        model = LogisticRegression(**settings).fit(train, target, sample_weight=weights)
    return model.predict_proba(test)[:, 1], {
        'coefficient': model.coef_.tolist(), 'intercept': model.intercept_.tolist(),
        'iterations': model.n_iter_.tolist(),
    }


def fit_year(frame, oof, year, cfg, log_fit):
    boundary = pd.Timestamp(year=year, month=1, day=1, tz='UTC')
    train = sample_window(frame, boundary, cfg['window_signal_dates'])
    test = frame.loc[frame.signal_date.dt.year.eq(year)]
    assert len(test) > 0 and test.signal_at_utc.gt(boundary).all()
    cfo_train = train.loc[train.cfo_present]
    cfo_test = test.loc[test.cfo_present]
    forecast = test[[*KEYS, 'signal_at_utc', 'label_end_date', 'available_at_utc', 'status', 'y',
                     'downside_observed', 'cfo_present', 'reversal', 'reversal_shifted', 'fixed_mix']].copy()
    forecast['fit_at_utc'] = boundary
    forecast['base_train_label_available_max_at_utc'] = train.available_at_utc.max()
    train_residual = residual(train)
    full_weights = equal_date_weights(train.signal_date)
    forecast['level'] = np.average(train.y, weights=full_weights)
    historical = train.assign(residual=train_residual).groupby('security_id').residual.mean()
    forecast['historical'] = forecast.security_id.map(historical).fillna(0)
    forecast['history_shrunk'] = 0.25 * forecast.historical
    forecast['zero'] = 0.0
    forecast['prob_history'] = np.average(train.downside_observed, weights=full_weights)

    market = ['rank_' + name for name in cfg['market_fields']]
    age = [*market, 'cfo_present', 'cfo_age']
    full = [*age, 'cfo_rank']
    for name, fields, train_rows, forecast_rows in (
        ('ridge_market', market, train, test),
        ('ridge_presence', [*market, 'cfo_present'], train, test),
        ('ridge_age', age, train, test),
        ('ridge_cfo', full, train, test),
        ('ridge_age_common', age, cfo_train, cfo_test),
        ('ridge_cfo_common', full, cfo_train, cfo_test),
    ):
        # Date-level centering matches the residual target on both supports.
        x = train_rows[fields].astype(float)
        x = x - x.groupby(train_rows.signal_date).transform('mean')
        predicted = forecast_rows[fields].astype(float)
        predicted = predicted - predicted.groupby(forecast_rows.signal_date).transform('mean')
        weights = equal_date_weights(train_rows.signal_date)
        with log_fit(year, name, train_rows, fields) as state:
            alpha = cfg['ridge_alpha_mean_loss'] * weights.sum()
            model = Ridge(alpha=alpha, fit_intercept=False).fit(x, residual(train_rows), sample_weight=weights)
            forecast.loc[forecast_rows.index, name] = model.predict(predicted)
            state.update(alpha=alpha, coefficient=model.coef_.tolist())

    grades = np.floor((ranks(train, 'y') + 0.5) * cfg['rank_label_grades']).astype(int)
    for name, target, is_group in (
        ('tree_return', train_residual, False), ('tree_grade', grades, False), ('tree_group', grades, True),
    ):
        with log_fit(year, name, train, full) as state:
            forecast[name], details = fit_tree(train, test, full, cfg, target, is_group)
            state.update(details)

    for name, fields in cfg['downside_features'].items():
        with log_fit(year, name, train, fields) as state:
            x = train[fields].to_numpy(dtype=float)
            center = np.average(x, axis=0, weights=full_weights)
            scale = np.sqrt(np.average((x - center) ** 2, axis=0, weights=full_weights))
            scale = np.where(scale > 1e-12, scale, 1.0)
            z = (test[fields].to_numpy(dtype=float) - center) / scale
            forecast[name], detail = fit_logistic(
                (x - center) / scale, z, train.downside_observed, full_weights, cfg['logistic'])
            state.update(detail, center=center.tolist(), scale=scale.tolist())

    if year >= cfg['evaluation_first_year']:
        assert oof
        past = mature_rows(pd.concat(oof), boundary)
        assert past.signal_date.nunique() >= cfg['calibration_min_dates']
        assert past.fit_at_utc.lt(past.signal_at_utc).all()
        assert past.base_train_label_available_max_at_utc.lt(past.fit_at_utc).all()
        clip = cfg['probability_clip']
        past_x = logit(past.prob_signals.clip(clip, 1 - clip)).to_numpy().reshape(-1, 1)
        current_x = logit(forecast.prob_signals.clip(clip, 1 - clip)).to_numpy().reshape(-1, 1)
        with log_fit(year, 'prob_oof', past, ['logit(prob_signals)']) as state:
            forecast['prob_oof'], detail = fit_logistic(
                past_x, current_x, past.downside_observed, equal_date_weights(past.signal_date),
                cfg['calibrator'],
            )
            state.update(detail, base_fit_min=past.fit_at_utc.min().isoformat(),
                         base_fit_max=past.fit_at_utc.max().isoformat())
    return forecast


class FitLog:
    def __init__(self, path, year, model, train, fields):
        self.path = path
        self.receipt = {'year': year, 'model': model, 'fields': fields, **chronology(train)}

    def __enter__(self):
        self.write('started')
        return self.receipt

    def __exit__(self, exc_type, exc, tb):
        if exc is not None:
            self.receipt['error'] = repr(exc)
        self.write('complete' if exc is None else 'failed')

    def write(self, status):
        with self.path.open('a', encoding='utf8') as handle:
            handle.write(json.dumps(dict(self.receipt, status=status), ensure_ascii=False, default=str) + '\n')


def run(out, cfg, frozen):
    known_run = ROOT / 'research/contracts/experiment_template.json'
    metadata = {
        **read(known_run), 'run_id': out.name, 'status': 'started', 'question_id': 'S05-H01-H05-H08',
        'reason_for_run': cfg['reason'], 'stage': 'development', 'protocol_id': cfg['id'],
        'code_version_or_hash': frozen['code'], 'input_hashes': frozen['inputs'],
        'fit_label_cutoff': cfg['development_end'], 'configuration': cfg, 'seed': cfg['seed'],
        'started_at': utc_now(), 'versions': frozen['versions'],
    }
    out.mkdir(parents=True, exist_ok=False)
    dump(out / 'run.json', metadata)

    def logger(year, model, train, fields):
        return FitLog(out / 'attempts.jsonl', year, model, train, fields)

    try:
        frame = load_panel(cfg)
        forecasts = []
        for year in range(cfg['oof_first_year'], cfg['last_year'] + 1):
            forecasts.append(fit_year(frame, forecasts, year, cfg, logger))
            print(f'Completed {year}', flush=True)
        result = pd.concat(forecasts, ignore_index=True)
        assert not result.duplicated(KEYS).any()
        result.to_parquet(out / 'predictions.parquet', index=False)
        columns = [*KEYS, 'signal_at_utc', 'fit_at_utc', 'label_end_date', 'available_at_utc', 'status',
                   'y', 'downside_observed', 'prob_history', 'prob_vol', 'prob_signals', 'prob_oof']
        result[columns].to_parquet(out / 'downside_oof.parquet', index=False)
        coverage, decision = evaluate(result, cfg, out)
        dump(out / 'coverage.json', coverage)
        dump(out / 'decision.json', decision)
        metadata.update(
            status='complete', data_period=[frame.signal_date.min().isoformat(), frame.signal_date.max().isoformat()],
            metrics=decision, outputs={p.name: sha(p) for p in sorted(out.iterdir()) if p.name != 'run.json'},
            review={'checks': ['S03 and S02 daily release hashes', 'CFO values and filing clocks',
                               'reconstruction of canonical one-month momentum from prior daily closes',
                               'fit/OOF label clocks and same forecast keys'],
                    'unresolved': ['nominal next-close target and execution', 'actual first historical price vintage']},
        )
    except Exception:
        metadata.update(status='failed', errors=[traceback.format_exc()])
        raise
    finally:
        metadata['ended_at'] = utc_now()
        dump(out / 'run.json', metadata)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['freeze', 'run'])
    parser.add_argument('--run-id', default='run01')
    args = parser.parse_args()
    frozen = REPORT / 'prefit.json'
    cfg = read(REPORT / 'protocol.json')
    contract = receipts()
    if args.action == 'freeze':
        if frozen.exists():
            raise FileExistsError(frozen)
        assert len(cfg['fitted_specifications']) == cfg['fit_specification_budget']
        dump(frozen, {**contract, 'frozen_at': utc_now()})
        return
    saved = read(frozen)
    assert {key: saved[key] for key in contract} == contract, 'Changed frozen code, inputs or versions'
    if not args.run_id.isalnum():
        parser.error('Run ID must be alphanumeric.')
    run(RUNS / args.run_id, cfg, saved)


if __name__ == '__main__':
    main()
